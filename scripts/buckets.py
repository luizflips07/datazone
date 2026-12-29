"""Nomes dos buckets (config.yaml > buckets) e criação dos que ainda não existem.

Uso: python scripts/buckets.py [state] [--apenas-nomes]

  sem argumentos   garante o bucket do state e o de artefatos do CodePipeline (chamado pelo deploy.yml)
  state            só o bucket do state (rodar antes de aplicar infra/github_oidc numa conta nova)
  --apenas-nomes   não acessa o S3 (modo plan)

Bucket que já existe é usado como está: nada nele é alterado. O de dados do DataZone é garantido por
provisionar_catalogo.py. Nome vazio no config.yaml = <project>-<uso>-<conta>-<região>.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")


class BucketError(Exception):
    pass


def names(cfg: dict, account: str, state_env: str = "") -> dict[str, str]:
    """state: config.yaml, senão STATE_BUCKET (secret TFSTATE_BUCKET), senão o padrão."""
    project, region = cfg["project"], cfg["region"]
    chosen = cfg.get("buckets") or {}
    result = {}
    for use in ("state", "artifacts", "data"):
        prefix = project if use == "data" else project[:20]  # mesmo cálculo de infra/pipeline e infra/github_oidc
        name = str(chosen.get(use) or "").strip() or (state_env.strip() if use == "state" else "")
        name = name or f"{prefix}-{use}-{account}-{region}"
        if not NAME.match(name):
            raise BucketError(f"buckets.{use}: '{name}' não é um nome de bucket válido (3 a 63: minúsculas, números, - e .)")
        result[use] = name
    return result


def ensure_bucket(s3, name: str, region: str, account: str, expire_days: int = 0) -> str:
    """Usa o bucket se ele já existe nesta conta; senão cria. Devolve "existente" ou "criado"."""
    from botocore.exceptions import ClientError

    try:
        # ExpectedBucketOwner: nunca usar um bucket de mesmo nome que seja de outra conta
        s3.head_bucket(Bucket=name, ExpectedBucketOwner=account)
        return "existente"
    except ClientError as exc:
        error = exc.response.get("Error", {}).get("Code", "")
        if error in ("403", "AccessDenied"):
            raise BucketError(f"bucket '{name}': é de outra conta ou a role não tem acesso a ele") from exc
        if error in ("301", "PermanentRedirect"):
            raise BucketError(f"bucket '{name}' existe em outra região; use um em {region}") from exc
        if error not in ("404", "NoSuchBucket", "NotFound"):
            raise
    args = {} if region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region}}
    s3.create_bucket(Bucket=name, **args)
    s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    s3.put_bucket_encryption(Bucket=name, ServerSideEncryptionConfiguration={"Rules": [
        {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
    s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
    if expire_days:
        s3.put_bucket_lifecycle_configuration(Bucket=name, LifecycleConfiguration={"Rules": [{
            "ID": "expirar", "Status": "Enabled", "Filter": {}, "Expiration": {"Days": expire_days},
            "NoncurrentVersionExpiration": {"NoncurrentDays": 7},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}]})
    return "criado"


def main(argv: list[str] | None = None) -> int:
    import boto3

    argv = sys.argv[1:] if argv is None else argv
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    region = cfg["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    try:
        chosen = names(cfg, account, os.environ.get("STATE_BUCKET", ""))
        if "--apenas-nomes" not in argv:
            s3 = boto3.client("s3", region_name=region)
            for use in ("state",) if "state" in argv else ("state", "artifacts"):
                status = ensure_bucket(s3, chosen[use], region, account, 30 if use == "artifacts" else 0)
                print(f"bucket {use}: {chosen[use]} ({status})")
    except BucketError as exc:
        print(f"ERRO: {exc}")
        return 1
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"state={chosen['state']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
