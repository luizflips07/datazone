"""Cria (ou reaproveita) o catálogo no DataZone e grava os IDs no SSM, para o resto do pipeline ler.

Uso: python scripts/provisionar_catalogo.py            (chamado pelo deploy.yml, antes do Terraform do pipeline)

Cada etapa procura o recurso pelo nome e só cria se não existir, então rodar de novo não muda nada:
  roles (domínio, provisionamento, acesso ao Glue) -> domínio -> blueprint -> administradores do Lake Formation
  -> projeto -> ambiente -> membro (role de sincronização) -> um data source por arquivo de cadastrados/

Nomes (derivados de config.yaml): domínio = project; projeto = datazone.project; ambiente = lake-<projeto>;
data source = glue-<origem>. Parâmetros gravados (SSM, tipo String):
  /<project>/datazone/domain_id, /<project>/datazone/project_id, /<project>/datazone/data_source/<origem>
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOMAIN_POLICY = "arn:aws:iam::aws:policy/service-role/AmazonDataZoneDomainExecutionRolePolicy"
PROVISIONING_POLICY = "arn:aws:iam::aws:policy/AmazonDataZoneRedshiftGlueProvisioningPolicy"
ACCESS_POLICY = "arn:aws:iam::aws:policy/service-role/AmazonDataZoneGlueManageAccessRolePolicy"
FAILED = ("FAILED", "CREATE_FAILED", "FAILED_CREATION", "DELETE_FAILED")


class ProvisionError(Exception):
    pass


def trust(account: str, tag_session: bool) -> str:
    action = ["sts:AssumeRole", "sts:TagSession"] if tag_session else "sts:AssumeRole"
    return json.dumps({"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "datazone.amazonaws.com"}, "Action": action,
        "Condition": {"StringEquals": {"aws:SourceAccount": account}}}]})


def code(exc) -> str:
    return exc.response.get("Error", {}).get("Code", "")


def wait_for(read, done, what: str, timeout: float, poll: float, sleep=None, clock=time.monotonic) -> dict:
    sleep = sleep or time.sleep
    deadline = clock() + timeout
    while True:
        item = read()
        status = item.get("status", "")
        if done(status):
            return item
        if status in FAILED:
            raise ProvisionError(f"{what} terminou em {status}: {item.get('failureReasons') or item.get('lastDeployment') or ''}")
        if clock() > deadline:
            raise ProvisionError(f"{what} não ficou pronto em {timeout:.0f}s (status {status})")
        sleep(poll)


def ensure_role(iam, name: str, trust_policy: str, policy_arn: str, sleep=None) -> str:
    from botocore.exceptions import ClientError

    try:
        arn = iam.get_role(RoleName=name)["Role"]["Arn"]
    except ClientError as exc:
        if code(exc) != "NoSuchEntity":
            raise
        arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=trust_policy)["Role"]["Arn"]
        (sleep or time.sleep)(15)  # uma role nova demora a ficar visível para o DataZone
    attached = {p["PolicyArn"] for p in iam.list_attached_role_policies(RoleName=name).get("AttachedPolicies", [])}
    if policy_arn not in attached:
        iam.attach_role_policy(RoleName=name, PolicyArn=policy_arn)
    return arn


def ensure_domain(dz, name: str, execution_role: str, timeout: float = 900, poll: float = 10, sleep=None) -> str:
    found = [d for d in dz.list_domains().get("items", []) if d["name"] == name and d.get("status") != "DELETED"]
    domain = found[0]["id"] if found else dz.create_domain(name=name, domainExecutionRole=execution_role)["id"]
    wait_for(lambda: dz.get_domain(identifier=domain), lambda s: s == "AVAILABLE", f"domínio {name}", timeout, poll, sleep)
    return domain


def ensure_bucket(s3, name: str, region: str) -> None:
    from botocore.exceptions import ClientError

    try:
        s3.head_bucket(Bucket=name)
        return
    except ClientError as exc:
        if code(exc) not in ("404", "NoSuchBucket", "NotFound"):
            raise
    args = {} if region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region}}
    s3.create_bucket(Bucket=name, **args)
    s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    s3.put_bucket_encryption(Bucket=name, ServerSideEncryptionConfiguration={"Rules": [
        {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
    s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})


def ensure_blueprint(dz, domain: str, region: str, setup) -> tuple[str, str]:
    """Habilita o blueprint na região. Devolve (blueprint, role de acesso em uso).

    `setup()` cria a role de acesso e o bucket, e só roda se o blueprint ainda não estiver habilitado: um domínio
    criado à mão mantém a configuração dele.
    """
    from botocore.exceptions import ClientError

    items = dz.list_environment_blueprints(domainIdentifier=domain, managed=True).get("items", [])
    blueprint = next((b["id"] for b in items if b["name"] == "DefaultDataLake"), None)
    if not blueprint:
        raise ProvisionError("blueprint DefaultDataLake não encontrado no domínio")
    try:
        current = dz.get_environment_blueprint_configuration(domainIdentifier=domain, environmentBlueprintIdentifier=blueprint)
        if region in current.get("enabledRegions", []):
            return blueprint, current["manageAccessRoleArn"]
    except ClientError as exc:
        if code(exc) not in ("ResourceNotFoundException", "ValidationException"):
            raise
    access_role, provisioning_role, bucket = setup()
    dz.put_environment_blueprint_configuration(
        domainIdentifier=domain, environmentBlueprintIdentifier=blueprint, enabledRegions=[region],
        manageAccessRoleArn=access_role, provisioningRoleArn=provisioning_role,
        regionalParameters={region: {"S3Location": f"s3://{bucket}/datazone"}})
    return blueprint, access_role


def ensure_lake_admins(lf, roles: list[str]) -> None:
    settings = lf.get_data_lake_settings()["DataLakeSettings"]
    admins = settings.get("DataLakeAdmins", [])
    known = {a["DataLakePrincipalIdentifier"] for a in admins}
    missing = [r for r in roles if r not in known]
    if missing:
        settings["DataLakeAdmins"] = admins + [{"DataLakePrincipalIdentifier": r} for r in missing]
        lf.put_data_lake_settings(DataLakeSettings=settings)


def ensure_project(dz, domain: str, name: str) -> str:
    found = [p for p in dz.list_projects(domainIdentifier=domain).get("items", []) if p["name"] == name]
    return found[0]["id"] if found else dz.create_project(domainIdentifier=domain, name=name)["id"]


def ensure_environment(dz, domain: str, project: str, blueprint: str, account: str, region: str, name: str,
                       timeout: float = 1200, poll: float = 15, sleep=None) -> str:
    found = [e for e in dz.list_environments(domainIdentifier=domain, projectIdentifier=project).get("items", [])
             if e["name"] == name]
    if found:
        env = found[0]["id"]
    else:
        profiles = dz.list_environment_profiles(domainIdentifier=domain, projectIdentifier=project).get("items", [])
        profile = next((p["id"] for p in profiles if p["name"] == f"{name}-perfil"), None) or dz.create_environment_profile(
            domainIdentifier=domain, projectIdentifier=project, environmentBlueprintIdentifier=blueprint,
            name=f"{name}-perfil", awsAccountId=account, awsAccountRegion=region)["id"]
        env = dz.create_environment(domainIdentifier=domain, projectIdentifier=project,
                                    environmentProfileIdentifier=profile, name=name)["id"]
    wait_for(lambda: dz.get_environment(domainIdentifier=domain, identifier=env), lambda s: s == "ACTIVE",
             f"ambiente {name}", timeout, poll, sleep)
    return env


def ensure_member(dz, domain: str, project: str, role_arn: str) -> None:
    from botocore.exceptions import ClientError

    try:
        dz.create_user_profile(domainIdentifier=domain, userIdentifier=role_arn, userType="IAM_ROLE")
    except ClientError as exc:
        if code(exc) not in ("ConflictException", "ValidationException"):  # a API devolve Validation se já existe
            raise
    try:
        dz.create_project_membership(domainIdentifier=domain, projectIdentifier=project,
                                     member={"userIdentifier": role_arn}, designation="PROJECT_CONTRIBUTOR")
    except ClientError as exc:
        if code(exc) not in ("ConflictException", "ValidationException"):  # já é membro
            raise


def owner_identity(value: str, account: str, partition: str) -> tuple[str, str]:
    """Aceita o nome de um usuário IAM ou o ARN de um usuário ou role IAM."""
    arn = value if value.startswith("arn:") else f"arn:{partition}:iam::{account}:user/{value}"
    if ":user/" in arn:
        return arn, "IAM_USER"
    if ":role/" in arn:
        return arn, "IAM_ROLE"
    raise ProvisionError(f"DATAZONE_DONOS: '{value}' não é um usuário nem uma role IAM")


def ensure_owner(dz, domain: str, project: str, arn: str, user_type: str) -> None:
    """Torna a pessoa dona do projeto: é o que permite aprovar assinaturas no portal."""
    from botocore.exceptions import ClientError

    try:
        dz.create_user_profile(domainIdentifier=domain, userIdentifier=arn, userType=user_type)
    except ClientError as exc:
        if code(exc) not in ("ConflictException", "ValidationException"):  # a API devolve Validation se já existe
            raise
    user = dz.get_user_profile(domainIdentifier=domain, userIdentifier=arn, type="IAM")["id"]
    request = {"domainIdentifier": domain, "projectIdentifier": project}
    while True:
        page = dz.list_project_memberships(**request)
        if any(m.get("memberDetails", {}).get("user", {}).get("userId") == user for m in page.get("members", [])):
            return
        if not page.get("nextToken"):
            break
        request["nextToken"] = page["nextToken"]
    dz.create_project_membership(domainIdentifier=domain, projectIdentifier=project,
                                 member={"userIdentifier": arn}, designation="PROJECT_OWNER")


def ensure_data_source(dz, domain: str, project: str, env: str, name: str, access_role: str, databases: list[str],
                       timeout: float = 600, poll: float = 10, sleep=None) -> str:
    found = [s for s in dz.list_data_sources(domainIdentifier=domain, projectIdentifier=project, environmentIdentifier=env)
             .get("items", []) if s["name"] == name]
    if found:
        source = found[0]["dataSourceId"]
    else:
        filters = [{"databaseName": d, "filterExpressions": [{"type": "INCLUDE", "expression": "*"}]} for d in databases]
        source = dz.create_data_source(
            domainIdentifier=domain, projectIdentifier=project, environmentIdentifier=env, name=name, type="GLUE",
            enableSetting="ENABLED", publishOnImport=True,
            configuration={"glueRunConfiguration": {"dataAccessRole": access_role, "relationalFilterConfigurations": filters}},
        )["id"]
    wait_for(lambda: dz.get_data_source(domainIdentifier=domain, identifier=source), lambda s: s == "READY",
             f"data source {name}", timeout, poll, sleep)
    return source


def put_param(ssm, name: str, value: str) -> None:
    ssm.put_parameter(Name=name, Value=value, Type="String", Overwrite=True)


def origens(folder: Path) -> dict[str, dict]:
    return {f.stem: (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) for f in sorted(folder.glob("*.yaml"))}


def provision(clients: dict, cfg: dict, cadastrados: dict[str, dict], account: str, partition: str = "aws",
              owners: tuple = ()) -> dict:
    project, region = cfg["project"], cfg["region"]
    project_name = (cfg.get("datazone") or {}).get("project", "producer")
    iam, dz = clients["iam"], clients["datazone"]
    for origem, body in cadastrados.items():
        if body.get("glue_regiao", region) != region:
            raise ProvisionError(f"{origem}: glue_regiao {body['glue_regiao']} difere de region ({region}); "
                                 "o ambiente do catálogo precisa estar na mesma região do database")
    base = f"arn:{partition}:iam::{account}:role"
    identities = [owner_identity(o, account, partition) for o in owners]  # valida antes de criar qualquer coisa
    domain_role = ensure_role(iam, f"{project}-domain-execution", trust(account, True), DOMAIN_POLICY)
    prov_role = ensure_role(iam, f"{project}-provisioning", trust(account, False), PROVISIONING_POLICY)
    domain = ensure_domain(dz, project, domain_role)

    def setup() -> tuple[str, str, str]:
        bucket = f"{project}-data-{account}-{region}"
        ensure_bucket(clients["s3"], bucket, region)
        return ensure_role(iam, f"{project}-glue-access", trust(account, False), ACCESS_POLICY), prov_role, bucket

    blueprint, access_role = ensure_blueprint(dz, domain, region, setup)
    ensure_lake_admins(clients["lakeformation"], [prov_role, access_role])
    project_id = ensure_project(dz, domain, project_name)
    env = ensure_environment(dz, domain, project_id, blueprint, account, region, f"lake-{project_name}")
    ensure_member(dz, domain, project_id, f"{base}/{project}-datazone-sync")
    for arn, user_type in identities:
        ensure_owner(dz, domain, project_id, arn, user_type)
    sources = {}
    for origem, body in cadastrados.items():
        databases = [d for d in (body["glue_database"], body.get("glue_database_visao")) if d]
        sources[origem] = ensure_data_source(dz, domain, project_id, env, f"glue-{origem}", access_role, databases)
    ssm = clients["ssm"]
    put_param(ssm, f"/{project}/datazone/domain_id", domain)
    put_param(ssm, f"/{project}/datazone/project_id", project_id)
    for origem, source in sources.items():
        put_param(ssm, f"/{project}/datazone/data_source/{origem}", source)
    return {"domain": domain, "project": project_id, "environment": env, "data_sources": sources}


def existing_datazone(cfg: dict) -> str:
    """ID do domínio informado no config.yaml. Preenchido = o DataZone já existe e nada é criado nele."""
    datazone = cfg.get("datazone") or {}
    domain = str(datazone.get("domain_id") or "").strip()
    if not domain and str(datazone.get("project_id") or "").strip():
        raise ProvisionError("config.yaml: datazone.project_id exige datazone.domain_id")
    if domain and not domain.startswith(("dzd-", "dzd_")):
        raise ProvisionError(f"config.yaml: datazone.domain_id '{domain}' não é um ID de domínio (dzd-... ou dzd_...)")
    return domain


def main() -> int:
    import boto3
    from botocore.config import Config

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    try:
        domain = existing_datazone(cfg)
    except ProvisionError as exc:
        print(f"ERRO: {exc}")
        return 1
    if domain:
        print(f"DataZone existente ({domain}): nada é criado no catálogo; o pipeline só publica os assets")
        return 0
    region = cfg["region"]
    config = Config(retries={"max_attempts": 8, "mode": "adaptive"})
    clients = {name: boto3.client(name, region_name=region, config=config)
               for name in ("iam", "s3", "datazone", "lakeformation", "ssm")}
    identity = boto3.client("sts", region_name=region).get_caller_identity()
    partition = identity["Arn"].split(":")[1]
    try:
        owners = tuple(o.strip() for o in os.environ.get("DATAZONE_DONOS", "").split(",") if o.strip())
        result = provision(clients, cfg, origens(ROOT / "cadastrados"), identity["Account"], partition, owners)
    except ProvisionError as exc:
        print(f"ERRO: {exc}")
        return 1
    print(f"domínio {result['domain']}, projeto {result['project']}, ambiente {result['environment']}, "
          f"data sources {', '.join(f'{k}={v}' for k, v in result['data_sources'].items())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
