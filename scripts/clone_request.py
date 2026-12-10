"""Atende o pedido de clone (modelo de issue clonar-repositorio.yml).

Lê o corpo da issue, valida os campos obrigatórios e grava no config.yaml da CÓPIA:
  project, environment, region, glue.database, tags.owner e tags.cost-center.
Escreve `repo_name`/`project` em GITHUB_OUTPUT e mais três arquivos:
  SETTINGS_FILE  variável e secrets que o clone_configure.py cadastra no repositório novo
  REDACTED_FILE  corpo da issue sem os valores dos secrets
  REPLY_FILE     resposta da issue com os próximos passos
Os valores dos secrets nunca são impressos. Só biblioteca padrão: roda no runner sem instalar nada.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# devem ser iguais aos `label` do modelo de issue
NAME_FIELD = "Nome do novo repositório"
PROJECT_FIELD = "Nome do projeto"
ENVIRONMENT_FIELD = "Ambiente"
REGION_FIELD = "Região AWS"
DATABASE_FIELD = "Nome do database Glue"
OWNER_FIELD = "Equipe dona (tag owner)"
COST_FIELD = "Centro de custo (tag cost-center)"

BUCKET = (r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", "nome de bucket, sem s3://")
ROLE_ARN = (r"arn:aws[a-z-]*:iam::\d{12}:role/[A-Za-z0-9+=,.@_/-]+", "arn:aws:iam::<conta>:role/<nome>")

# secrets do deploy.yml: nome -> environment (None = do repositório). O label do formulário é o próprio nome
SECRETS = {
    "TFSTATE_BUCKET": None,
    "DATA_BUCKET": None,
    "PRODUCER_DEPLOY_ROLE_ARN": "producer-prod",
    "TFSTATE_KMS_KEY_ARN": "producer-prod",
    "PRODUCER_SYNC_ROLE_ARN": "datazone-sync",
    "DATAZONE_SYNC_ROLE_ARN": "datazone-sync",
    "DATAZONE_DOMAIN_ID": "datazone-sync",
    "DATAZONE_DATA_SOURCE_ID": "datazone-sync",
}
REDACTED = "(removido pela automação)"

RULES = {
    NAME_FIELD: (r"(?!\.+$)[A-Za-z0-9._-]{1,100}", "letras, números, ponto, hífen e sublinhado"),
    # vira nome de role IAM (limite de 64 caracteres) e pasta no bucket de state
    PROJECT_FIELD: (r"[a-z][a-z0-9-]{1,28}[a-z0-9]", "3 a 30: minúsculas, números e '-', começando por letra"),
    ENVIRONMENT_FIELD: (r"[a-z][a-z0-9-]{1,19}", "2 a 20: minúsculas, números e '-', começando por letra"),
    REGION_FIELD: (r"[a-z]{2}(-gov)?-[a-z]+-\d", "ex.: sa-east-1"),
    DATABASE_FIELD: (r"[a-z][a-z0-9_]{0,62}", "minúsculas, números e '_', começando por letra"),
    OWNER_FIELD: (r"[A-Za-z0-9._-]{2,50}", "2 a 50: letras, números, ponto, hífen e sublinhado"),
    COST_FIELD: (r"[A-Za-z0-9-]{1,30}", "letras, números e '-'"),
    "TFSTATE_BUCKET": BUCKET,
    "DATA_BUCKET": BUCKET,
    "PRODUCER_DEPLOY_ROLE_ARN": ROLE_ARN,
    "TFSTATE_KMS_KEY_ARN": (r"arn:aws[a-z-]*:kms:[a-z0-9-]+:\d{12}:key/[A-Za-z0-9-]+",
                            "arn:aws:kms:<região>:<conta>:key/<id>"),
    "PRODUCER_SYNC_ROLE_ARN": ROLE_ARN,
    "DATAZONE_SYNC_ROLE_ARN": ROLE_ARN,
    "DATAZONE_DOMAIN_ID": (r"dzd[-_][A-Za-z0-9]{4,40}", "ID do domínio, começa com dzd"),
    "DATAZONE_DATA_SOURCE_ID": (r"[A-Za-z0-9_-]{4,40}", "ID do data source, ou pendente"),
}

# campo -> chave no config.yaml (cada chave aparece uma única vez no arquivo)
CONFIG_KEYS = {
    PROJECT_FIELD: "project",
    ENVIRONMENT_FIELD: "environment",
    REGION_FIELD: "region",
    DATABASE_FIELD: "database",
    OWNER_FIELD: "owner",
    COST_FIELD: "cost-center",
}


def field(body: str, label: str) -> str:
    """O formulário gera '### <label>' seguido da resposta."""
    lines = [line.strip() for line in body.splitlines()]
    try:
        start = lines.index(f"### {label}") + 1
    except ValueError:
        raise ValueError(f"campo '{label}' não encontrado: abra a issue pelo modelo") from None
    answer = next((line for line in lines[start:] if line), "")
    return "" if answer.startswith("###") or answer == "_No response_" else answer


def parse(body: str) -> dict[str, str]:
    """Todos os campos são obrigatórios; informa de uma vez tudo o que está errado."""
    values, errors = {}, []
    for label, (pattern, hint) in RULES.items():
        try:
            values[label] = field(body, label)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if not values[label]:
            errors.append(f"'{label}' é obrigatório")
        elif not re.fullmatch(pattern, values[label]):
            errors.append(f"'{label}' inválido ({hint})")
    if errors:
        raise ValueError("; ".join(errors))
    return values


def set_value(text: str, key: str, value: str) -> str:
    """Troca o valor de `key:` preservando indentação, comentário e aspas.

    As aspas importam: o deploy.yml lê `project:` com sed, que não aceita o valor entre aspas.
    """
    pattern = re.compile(rf'^([ \t]*{re.escape(key)}:[ \t]*)("[^"]*"|[^\s#]+)', re.MULTILINE)

    def replace(match: re.Match) -> str:
        quote = '"' if match.group(2).startswith('"') else ""
        return f"{match.group(1)}{quote}{value}{quote}"

    out, count = pattern.subn(replace, text)
    if count != 1:
        raise ValueError(f"config.yaml deve ter exatamente uma linha `{key}:`")
    return out


def apply_config(config: str, values: dict[str, str]) -> str:
    current = re.search(r"^project:[ \t]*([^\s#]+)", config, re.MULTILINE)
    if current and current.group(1).strip("\"'") == values[PROJECT_FIELD]:
        raise ValueError(
            f"project '{values[PROJECT_FIELD]}' é o mesmo deste repositório: as roles e o state colidiriam")
    for label, key in CONFIG_KEYS.items():
        config = set_value(config, key, values[label])
    return config


def settings(values: dict[str, str]) -> dict:
    """O que será cadastrado no repositório novo."""
    return {
        "variables": {"AWS_REGION": values[REGION_FIELD]},
        "secrets": [{"name": name, "environment": environment, "value": values[name]}
                    for name, environment in SECRETS.items()],
    }


def redact(body: str) -> str:
    """Troca a resposta de cada secret no corpo da issue."""
    out, hide = [], False
    for line in body.splitlines():
        if line.strip().startswith("###"):
            hide = line.strip().removeprefix("###").strip() in SECRETS
        elif hide and line.strip():
            line = REDACTED
        out.append(line)
    return "\n".join(out) + "\n"


def reply(owner: str, values: dict[str, str]) -> str:
    """Resposta da issue: o que foi feito e o que ainda falta. Não contém valores de secrets."""
    name = values[NAME_FIELD]
    repo = f"{owner}/{name}"
    rows = "\n".join(f"| `{key}` | `{values[label]}` |" for label, key in CONFIG_KEYS.items())
    registered = "\n".join(f"| `{secret}` | {environment or 'repositório'} |"
                           for secret, environment in SECRETS.items())
    pending = ""
    if values["DATAZONE_DATA_SOURCE_ID"] == "pendente":
        pending = f"""
O `DATAZONE_DATA_SOURCE_ID` ficou como `pendente`: o primeiro deploy cria o database e falha no sync.
Depois crie o data source, cadastre o ID e rode o modo `sync`:

```powershell
gh secret set DATAZONE_DATA_SOURCE_ID --repo {repo} --env datazone-sync
```
"""
    return f"""Repositório criado: https://github.com/{repo} (privado, com o GitHub Actions desligado).

Valores gravados no `config.yaml` da cópia:

| Chave | Valor |
|---|---|
{rows}

Cadastrados no GitHub Actions da cópia: a variável `AWS_REGION` e os secrets abaixo.

| Secret | Onde |
|---|---|
{registered}

### Próximos passos

1. Conferir se a role do GitHub aceita o repositório novo (passo 4 do
   [COMO_EXECUTAR.md](https://github.com/{repo}/blob/main/docs/COMO_EXECUTAR.md)).
2. Ligar o Actions em https://github.com/{repo}/settings/actions e disparar o workflow `deploy`.
{pending}"""


def main() -> int:
    root = Path(os.environ.get("ROOT_PATH", "."))
    body = _issue_body()
    redacted_file = os.environ.get("REDACTED_FILE")
    if redacted_file:  # antes de validar: um pedido recusado também é apagado da issue
        Path(redacted_file).write_text(redact(body), encoding="utf-8")
    try:
        values = parse(body)
        config = root / "config.yaml"
        updated = apply_config(config.read_bytes().decode("utf-8"), values)
    except ValueError as exc:
        print(f"::error::{exc}")
        _append("GITHUB_OUTPUT", f"error={exc}\n")
        return 1
    config.write_bytes(updated.encode("utf-8"))
    name, project = values[NAME_FIELD], values[PROJECT_FIELD]
    _append("GITHUB_OUTPUT", f"repo_name={name}\nproject={project}\n")
    settings_file = os.environ.get("SETTINGS_FILE")
    if settings_file:
        Path(settings_file).write_text(json.dumps(settings(values)), encoding="utf-8")
    reply_file = os.environ.get("REPLY_FILE")
    if reply_file:
        Path(reply_file).write_text(reply(os.environ.get("OWNER", "<dono>"), values), encoding="utf-8")
    print(f"repositório={name} project={project}")
    return 0


def _issue_body() -> str:
    """No runner o corpo vem do arquivo do evento: em variável de ambiente o log o imprimiria."""
    if "ISSUE_BODY" in os.environ:
        return os.environ["ISSUE_BODY"]
    event = os.environ.get("GITHUB_EVENT_PATH")
    if not event:
        return ""
    return json.loads(Path(event).read_text(encoding="utf-8"))["issue"]["body"] or ""


def _append(variable: str, text: str) -> None:
    path = os.environ.get(variable)
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)


if __name__ == "__main__":
    sys.exit(main())
