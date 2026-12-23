"""Dispara o data source run do DataZone e espera terminar. Usado por publicar_metadados.py.

Idempotente: cada execução inicia um run novo; assets sem mudança ficam como "unchanged".
Se já houver um run em andamento, espera e inicia o próprio, porque o anterior pode ter lido
o catálogo antes da mudança.

O run só vale se terminar com SUCCESS, sem asset com falha e com ao menos um asset.
"""
from __future__ import annotations

import time
from pathlib import Path

import yaml

RUNNING = {"REQUESTED", "RUNNING"}


class SyncError(Exception):
    pass


def start_run(client, domain: str, data_source: str, deadline: float, poll: float,
              sleep=time.sleep, clock=time.monotonic) -> str:
    while True:
        try:
            run = client.start_data_source_run(domainIdentifier=domain, dataSourceIdentifier=data_source)
            return run["id"]
        except client.exceptions.ConflictException as exc:
            if clock() >= deadline:
                raise SyncError(f"não foi possível iniciar o run dentro do prazo: {exc}") from exc
            print("já existe um run em andamento; aguardando para iniciar o próprio", flush=True)
            sleep(poll)


def wait_run(client, domain: str, run_id: str, deadline: float, poll: float,
             sleep=time.sleep, clock=time.monotonic) -> dict:
    while True:
        run = client.get_data_source_run(domainIdentifier=domain, identifier=run_id)
        print(f"run {run_id}: {run['status']}", flush=True)
        if run["status"] not in RUNNING:
            return run
        if clock() >= deadline:
            raise SyncError(f"tempo esgotado; o run {run_id} continua {run['status']} no DataZone")
        sleep(poll)


def check(run: dict, require_assets: bool = True) -> str:
    """Retorna o resumo do run ou levanta SyncError se a publicação não está garantida."""
    stats = run.get("runStatisticsForAssets") or {}
    counts = {k: stats.get(k, 0) for k in ("added", "updated", "unchanged", "skipped", "failed")}
    summary = ", ".join(f"{k}={v}" for k, v in counts.items())
    if run["status"] != "SUCCESS":
        error = run.get("errorMessage") or {}
        detail = " ".join(filter(None, [error.get("errorType"), error.get("errorDetail")]))
        raise SyncError(f"run terminou com {run['status']} ({summary}) {detail}".strip())
    if counts["failed"]:
        raise SyncError(f"há assets com falha ({summary})")
    if require_assets and not (counts["added"] + counts["updated"] + counts["unchanged"]):
        raise SyncError(f"nenhum asset processado ({summary}); confira o filtro do data source")
    return summary


def sync(client, domain: str, data_source: str, timeout: float, poll: float,
         sleep=time.sleep, clock=time.monotonic, require_assets: bool = True) -> str:
    deadline = clock() + timeout
    run_id = start_run(client, domain, data_source, deadline, poll, sleep, clock)
    return check(wait_run(client, domain, run_id, deadline, poll, sleep, clock), require_assets)


def _pages(call, key: str, **kwargs):
    token = None
    while True:
        page = call(**kwargs, **({"nextToken": token} if token else {}))
        yield from page.get(key, [])
        token = page.get("nextToken")
        if not token:
            return


def resolve(client, domain: str, database: str, project_id: str = "", project_name: str = "",
            data_source_id: str = "") -> tuple[str, str]:
    """Descobre (projeto, data source) do database pelo nome, sem IDs no arquivo de cadastro.

    O data source é o do tipo GLUE cujo filtro inclui o database. Com project_id ou project_name a busca
    fica só nesse projeto; sem nenhum, olha todos os projetos que a role enxerga. Mais de um resultado é erro
    (diga qual projeto em datazone_project), porque publicar no data source errado grava no catálogo errado.
    """
    from botocore.exceptions import ClientError

    if project_id and data_source_id:
        return project_id, data_source_id
    if project_id:
        projects = [project_id]
    else:
        found = list(_pages(client.list_projects, "items", domainIdentifier=domain))
        if project_name:
            found = [p for p in found if p["name"] == project_name]
            if not found:
                raise SyncError(f"projeto '{project_name}' não existe no domínio")
        projects = [p["id"] for p in found]

    matches = []
    for project in projects:
        try:
            sources = list(_pages(client.list_data_sources, "items", domainIdentifier=domain, projectIdentifier=project))
        except ClientError:
            continue  # projeto em que a role não é membro
        for source in sources:
            if data_source_id and source["dataSourceId"] != data_source_id:
                continue
            if source.get("type") != "GLUE" or source.get("status") in ("FAILED_CREATION", "FAILED_DELETION", "DELETING"):
                continue
            detail = client.get_data_source(domainIdentifier=domain, identifier=source["dataSourceId"])
            filters = (detail.get("configuration") or {}).get("glueRunConfiguration", {}).get("relationalFilterConfigurations", [])
            if data_source_id or any(f.get("databaseName") == database for f in filters):
                matches.append((project, source["dataSourceId"], source.get("name", "")))
    if not matches:
        raise SyncError(f"nenhum data source Glue inclui o database '{database}'; crie um (docs/CRIACAO_MANUAL.md) "
                        "ou informe datazone_project quando ele estiver em outro projeto")
    if len(matches) > 1:
        names = ", ".join(f"{name} (projeto {project})" for project, _, name in matches)
        raise SyncError(f"mais de um data source inclui '{database}': {names}; informe datazone_project")
    return matches[0][0], matches[0][1]


def yamldecode_config(path: Path = Path(__file__).resolve().parents[1] / "config.yaml") -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))
