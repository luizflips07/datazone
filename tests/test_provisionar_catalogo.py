import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import provisionar_catalogo as pc  # noqa: E402

ACC = "123456789012"
CFG = {"project": "cat", "region": "us-east-1", "datazone": {"project": "prod"}}


def err(code):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "op")


class FakeIam:
    def __init__(self):
        self.roles, self.attached, self.created = {}, {}, []

    def get_role(self, RoleName):
        if RoleName not in self.roles:
            raise err("NoSuchEntity")
        return {"Role": {"Arn": self.roles[RoleName]}}

    def create_role(self, RoleName, AssumeRolePolicyDocument):
        self.roles[RoleName] = f"arn:aws:iam::{ACC}:role/{RoleName}"
        self.created.append(RoleName)
        return {"Role": {"Arn": self.roles[RoleName]}}

    def list_attached_role_policies(self, RoleName):
        return {
            "AttachedPolicies": [
                {"PolicyArn": a} for a in self.attached.get(RoleName, [])
            ]
        }

    def attach_role_policy(self, RoleName, PolicyArn):
        self.attached.setdefault(RoleName, []).append(PolicyArn)


class FakeS3:
    def __init__(self):
        self.buckets = set()

    def head_bucket(self, Bucket, **kw):
        if Bucket not in self.buckets:
            raise err("404")

    def create_bucket(self, Bucket, **kw):
        self.buckets.add(Bucket)

    def put_public_access_block(self, **kw):
        pass

    def put_bucket_encryption(self, **kw):
        pass

    def put_bucket_versioning(self, **kw):
        pass


class FakeLf:
    def __init__(self):
        self.admins = []

    def get_data_lake_settings(self):
        return {
            "DataLakeSettings": {
                "DataLakeAdmins": [
                    {"DataLakePrincipalIdentifier": a} for a in self.admins
                ]
            }
        }

    def put_data_lake_settings(self, DataLakeSettings):
        self.admins = [
            a["DataLakePrincipalIdentifier"] for a in DataLakeSettings["DataLakeAdmins"]
        ]


class FakeSsm:
    def __init__(self):
        self.params = {}

    def put_parameter(self, Name, Value, **kw):
        self.params[Name] = Value


class FakeDz:
    def __init__(self):
        self.domains, self.projects, self.envs, self.profiles, self.sources = (
            [],
            [],
            [],
            [],
            [],
        )
        self.blueprint_cfg, self.members, self.creates = None, [], []

    def _new(self, kind, **kw):
        self.creates.append(kind)
        return f"{kind}-{len(self.creates)}"

    def list_domains(self):
        return {"items": self.domains}

    def create_domain(self, name, domainExecutionRole):
        i = self._new("dom")
        self.domains.append({"id": i, "name": name, "status": "AVAILABLE"})
        return {"id": i}

    def get_domain(self, identifier):
        return {"status": "AVAILABLE"}

    def list_environment_blueprints(self, **kw):
        return {"items": [{"id": "bp1", "name": "DefaultDataLake"}]}

    def get_environment_blueprint_configuration(self, **kw):
        if not self.blueprint_cfg:
            raise err("ResourceNotFoundException")
        return self.blueprint_cfg

    def put_environment_blueprint_configuration(
        self, enabledRegions, manageAccessRoleArn, **kw
    ):
        self._new("bp")
        self.blueprint_cfg = {
            "enabledRegions": enabledRegions,
            "manageAccessRoleArn": manageAccessRoleArn,
        }

    def list_projects(self, **kw):
        return {"items": self.projects}

    def create_project(self, domainIdentifier, name):
        i = self._new("prj")
        self.projects.append({"id": i, "name": name})
        return {"id": i}

    def list_environments(self, **kw):
        return {"items": self.envs}

    def list_environment_profiles(self, **kw):
        return {"items": self.profiles}

    def create_environment_profile(self, name, **kw):
        i = self._new("prf")
        self.profiles.append({"id": i, "name": name})
        return {"id": i}

    def create_environment(self, name, **kw):
        i = self._new("env")
        self.envs.append({"id": i, "name": name})
        return {"id": i}

    def get_environment(self, **kw):
        return {"status": "ACTIVE"}

    def create_user_profile(self, **kw):
        if "user" in self.members:
            raise err("ConflictException")
        self.members.append("user")

    def create_project_membership(self, **kw):
        if "member" in self.members:
            raise err("ConflictException")
        self.members.append("member")

    def list_data_sources(self, **kw):
        return {"items": self.sources}

    def create_data_source(self, name, configuration, **kw):
        i = self._new("ds")
        self.sources.append({"dataSourceId": i, "name": name, "cfg": configuration})
        return {"id": i}

    def get_data_source(self, **kw):
        return {"status": "READY"}


def clients():
    return {
        "iam": FakeIam(),
        "s3": FakeS3(),
        "datazone": FakeDz(),
        "lakeformation": FakeLf(),
        "ssm": FakeSsm(),
    }


CADASTRADOS = {"dyn": {"glue_database": "raw", "glue_database_visao": "trusted"}}


def test_first_run_creates_everything_and_publishes_ids(monkeypatch):
    monkeypatch.setattr(pc.time, "sleep", lambda s: None)
    c = clients()
    result = pc.provision(c, CFG, CADASTRADOS, ACC)
    assert set(c["iam"].created) == {
        "cat-domain-execution",
        "cat-provisioning",
        "cat-glue-access",
    }
    assert f"cat-data-{ACC}-us-east-1" in c["s3"].buckets
    assert c["ssm"].params["/cat/datazone/domain_id"] == result["domain"]
    assert c["ssm"].params["/cat/datazone/project_id"] == result["project"]
    assert (
        c["ssm"].params["/cat/datazone/data_source/dyn"]
        == result["data_sources"]["dyn"]
    )
    filters = c["datazone"].sources[0]["cfg"]["glueRunConfiguration"][
        "relationalFilterConfigurations"
    ]
    assert [f["databaseName"] for f in filters] == ["raw", "trusted"]
    assert len(c["lakeformation"].admins) == 2


def test_second_run_creates_nothing(monkeypatch):
    monkeypatch.setattr(pc.time, "sleep", lambda s: None)
    c = clients()
    first = pc.provision(c, CFG, CADASTRADOS, ACC)
    creates, roles = list(c["datazone"].creates), list(c["iam"].created)
    assert pc.provision(c, CFG, CADASTRADOS, ACC) == first
    assert c["datazone"].creates == creates and c["iam"].created == roles


def test_existing_manual_blueprint_is_kept(monkeypatch):
    monkeypatch.setattr(pc.time, "sleep", lambda s: None)
    c = clients()
    manual = "arn:aws:iam::123456789012:role/AmazonDataZoneGlueManageAccessRole-x"
    c["datazone"].blueprint_cfg = {
        "enabledRegions": ["us-east-1"],
        "manageAccessRoleArn": manual,
    }
    pc.provision(c, CFG, CADASTRADOS, ACC)
    assert "cat-glue-access" not in c["iam"].created
    assert manual in c["lakeformation"].admins


def test_region_mismatch_is_rejected():
    with pytest.raises(pc.ProvisionError, match="glue_regiao"):
        pc.provision(
            clients(),
            CFG,
            {"x": {"glue_database": "raw", "glue_regiao": "sa-east-1"}},
            ACC,
        )


def test_wait_for_fails_on_failed_status_and_timeout():
    with pytest.raises(pc.ProvisionError, match="FAILED_CREATION"):
        pc.wait_for(
            lambda: {"status": "FAILED_CREATION"},
            lambda s: s == "READY",
            "x",
            5,
            1,
            sleep=lambda s: None,
        )
    ticks = iter(range(100))
    with pytest.raises(pc.ProvisionError, match="não ficou pronto"):
        pc.wait_for(
            lambda: {"status": "CREATING"},
            lambda s: s == "READY",
            "x",
            3,
            1,
            sleep=lambda s: None,
            clock=lambda: next(ticks),
        )


class _Members:
    def __init__(self, members):
        self.members, self.added = members, []

    def create_user_profile(self, **_):
        pass

    def get_user_profile(self, **_):
        return {"id": "u1"}

    def list_project_memberships(self, **_):
        return {"members": [{"memberDetails": {"user": {"userId": m}}} for m in self.members]}

    def create_project_membership(self, **request):
        self.added.append(request)


@pytest.mark.parametrize("members,added", [([], 1), (["u1"], 0)])
def test_owner_is_added_only_once(members, added):
    dz = _Members(members)
    pc.ensure_owner(dz, "d", "p", "arn:aws:iam::123:user/ana", "IAM_USER")
    assert len(dz.added) == added
    assert all(r["designation"] == "PROJECT_OWNER" for r in dz.added)


def test_owner_accepts_user_name_or_arn():
    assert pc.owner_identity("ana", "123", "aws") == ("arn:aws:iam::123:user/ana", "IAM_USER")
    assert pc.owner_identity("arn:aws:iam::123:role/adm", "123", "aws")[1] == "IAM_ROLE"
    with pytest.raises(pc.ProvisionError):
        pc.owner_identity("arn:aws:iam::123:root", "123", "aws")


@pytest.mark.parametrize("datazone,expected", [({}, ""), ({"domain_id": None}, ""), ({"domain_id": " dzd-abc "}, "dzd-abc")])
def test_reads_the_existing_domain_from_config(datazone, expected):
    assert pc.existing_datazone({"datazone": datazone}) == expected


@pytest.mark.parametrize("datazone", [{"project_id": "p1"}, {"domain_id": "meu-dominio"}])
def test_rejects_incomplete_existing_datazone(datazone):
    with pytest.raises(pc.ProvisionError):
        pc.existing_datazone({"datazone": datazone})


def test_existing_datazone_creates_nothing(monkeypatch, capsys):
    monkeypatch.setattr(pc.yaml, "safe_load", lambda _: {"region": "us-east-1", "datazone": {"domain_id": "dzd-abc"}})
    monkeypatch.setattr("boto3.client", lambda *a, **k: pytest.fail("não deveria chamar a AWS"))
    assert pc.main() == 0
    assert "nada é criado" in capsys.readouterr().out
