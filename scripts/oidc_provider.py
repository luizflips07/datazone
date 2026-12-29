"""Diz se o provedor OIDC do GitHub já existe na conta (usado por infra/github_oidc via data "external").

Entrada (JSON no stdin, do data source external): {"project": "<project>", "url": "token.actions.githubusercontent.com"}
Saída (JSON, só strings):
  exists   "true" se já existe um provedor com essa URL
  managed  "true" se ele foi criado por este projeto (tag project=<project> e managed-by=terraform)
  arn      ARN do provedor, vazio se não existe

Quem criou o provedor continua gerenciando-o: sem o "managed", a segunda execução acharia que ele é de outro
e o removeria do state.
"""
from __future__ import annotations

import json
import sys


# nomes anteriores do projeto: sem eles, renomear faria o Terraform remover o provedor que ele mesmo criou
PREVIOUS_PROJECTS = ("catalogo-dados",)


def find(iam, project: str, url: str) -> dict[str, str]:
    for item in iam.list_open_id_connect_providers()["OpenIDConnectProviderList"]:
        arn = item["Arn"]
        if not arn.endswith(f"/{url}"):
            continue
        tags = {t["Key"]: t["Value"] for t in iam.list_open_id_connect_provider_tags(OpenIDConnectProviderArn=arn).get("Tags", [])}
        managed = tags.get("project") in (project, *PREVIOUS_PROJECTS) and tags.get("managed-by") == "terraform"
        return {"exists": "true", "managed": str(managed).lower(), "arn": arn}
    return {"exists": "false", "managed": "false", "arn": ""}


def main() -> int:
    import boto3

    query = json.load(sys.stdin)
    project, url = query.get("project", ""), query.get("url", "")
    if not project or not url:
        print("project e url são obrigatórios", file=sys.stderr)
        return 1
    json.dump(find(boto3.client("iam"), project, url), sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
