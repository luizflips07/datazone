"""Confere os arquivos de cadastrados/ antes de criar os pipelines.

Uso: python scripts/validar_cadastrados.py [pasta]   (padrão: cadastrados/)

Cada cadastrados/<origem>.yaml descreve um database cujos metadados serão publicados no DataZone.
Sai com 0 se todos estão corretos; senão lista cada problema e sai com 1.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

REQUIRED = ("repositorio", "glue_database")
OPTIONAL = ("datazone_project", "datazone_project_id", "datazone_data_source_id", "branch", "glue_database_visao", "glue_regiao", "tabela_prefixo", "owner", "domain", "classification")
CLASSIFICATIONS = {"public", "internal", "confidential", "restricted"}
NAME = re.compile(r"^[a-z0-9-]{1,30}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REGION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
PLACEHOLDER = re.compile(r"^x+$|^dono/|^<")


def check_file(path: Path) -> list[str]:
    name = path.stem
    where = f"{path.name}"
    errors = []
    if not NAME.match(name):
        errors.append(f"{where}: o nome do arquivo (origem) deve ter até 30 caracteres: minúsculas, números e hífen")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return errors + [f"{where}: YAML inválido ({exc})"]
    if not isinstance(data, dict):
        return errors + [f"{where}: o arquivo deve ser um mapa de campos"]

    for key in data:
        if key not in REQUIRED + OPTIONAL:
            errors.append(f"{where}: campo desconhecido: {key}")
    for key in REQUIRED:
        value = data.get(key)
        if value is None or not str(value).strip():
            errors.append(f"{where}: campo obrigatório ausente: {key}")
        elif PLACEHOLDER.search(str(value)):
            errors.append(f"{where}: {key} ainda tem valor de exemplo: {value}")

    for key in ("datazone_project", "datazone_project_id", "datazone_data_source_id"):
        if data.get(key) is not None and PLACEHOLDER.search(str(data[key])):
            errors.append(f"{where}: {key} ainda tem valor de exemplo: {data[key]}")
    if data.get("datazone_data_source_id") and not (data.get("datazone_project_id") or data.get("datazone_project")):
        errors.append(f"{where}: datazone_data_source_id exige datazone_project ou datazone_project_id")

    repo = data.get("repositorio")
    if repo and not REPO.match(str(repo)):
        errors.append(f"{where}: repositorio deve estar no formato dono/repositorio")
    region = data.get("glue_regiao")
    if region and not REGION.match(str(region)):
        errors.append(f"{where}: glue_regiao inválida: {region}")
    classification = data.get("classification")
    if classification and classification not in CLASSIFICATIONS:
        errors.append(f"{where}: classification deve ser public, internal, confidential ou restricted")
    return errors


def check_folder(folder: Path) -> list[str]:
    errors = []
    seen: dict[tuple, str] = {}
    for path in sorted(folder.glob("*.yaml")):
        problems = check_file(path)
        errors += problems
        if problems:
            continue
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        key = (data["repositorio"], data.get("branch", "main"), data["glue_database"], data.get("glue_regiao"))
        if key in seen:
            errors.append(f"{path.name}: mesmo repositório, branch e database de {seen[key]}")
        seen.setdefault(key, path.name)
    return errors


def main(argv: list[str]) -> int:
    folder = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[1] / "cadastrados"
    if not folder.is_dir():
        print(f"::error::pasta não encontrada: {folder}")
        return 1
    errors = check_folder(folder)
    for error in errors:
        print(f"::error::{error}")
    files = len(list(folder.glob("*.yaml")))
    if not errors:
        print(f"{files} database(s) cadastrado(s), todos válidos")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
