"""Dispara o data source run do DataZone e espera terminar (estágio sync-datazone).

  DATAZONE_DOMAIN_ID        id do domínio (dzd_...)
  DATAZONE_DATA_SOURCE_ID   id do data source Glue da conta produtora

Idempotente: cada execução inicia um run novo; assets sem mudança ficam como "unchanged".
Se já houver um run em andamento, espera e inicia o próprio, porque o anterior pode ter lido
o catálogo antes do apply.

Sai com 0 somente se o run terminar com SUCCESS, sem asset com falha e com ao menos um asset. Enquanto
infra/producer não declarar nenhuma tabela, um run sem assets também vale.
"""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

import yaml

RUNNING = {"REQUESTED", "RUNNING"}
TABLE_MODULE = re.compile(r'^\s*source\s*=\s*"\.\./modules/glue_table"', re.MULTILINE)
PRODUCER = Path(__file__).resolve().parents[1] / "infra" / "producer"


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


def has_tables(folder: Path = PRODUCER) -> bool:
    return any(TABLE_MODULE.search(f.read_text(encoding="utf-8")) for f in folder.glob("*.tf"))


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


def main() -> int:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    domain = os.environ.get("DATAZONE_DOMAIN_ID", "").strip()
    data_source = os.environ.get("DATAZONE_DATA_SOURCE_ID", "").strip()
    if not domain or not data_source:
        print("::error::defina DATAZONE_DOMAIN_ID e DATAZONE_DATA_SOURCE_ID")
        return 1
    cfg = yamldecode_config()
    client = boto3.client("datazone", region_name=cfg["region"],
                          config=Config(retries={"max_attempts": 8, "mode": "adaptive"}))
    try:
        summary = sync(client, domain, data_source,
                       cfg["sync"]["timeout_seconds"], cfg["sync"]["poll_seconds"],
                       require_assets=has_tables())
    except (SyncError, BotoCoreError, ClientError) as exc:
        print(f"::error::sync com o DataZone falhou: {exc}")
        return 1
    print(f"publicado no DataZone ({summary})")
    return 0


def yamldecode_config(path: Path = Path(__file__).resolve().parents[1] / "config.yaml") -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    sys.exit(main())
