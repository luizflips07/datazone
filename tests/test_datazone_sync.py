import sys
from pathlib import Path

import boto3
import pytest
from botocore.stub import Stubber

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import datazone_sync as dz  # noqa: E402

DOMAIN, SOURCE, RUN = "dzd_abc123", "src123", "run123"


def run_response(status, **stats):
    body = {
        "id": RUN, "domainId": DOMAIN, "dataSourceId": SOURCE, "projectId": "prj123",
        "status": status, "type": "PRIORITIZED",
        "createdAt": "2026-12-10T00:00:00Z", "updatedAt": "2026-12-10T00:00:00Z",
    }
    if stats:
        body["runStatisticsForAssets"] = stats
    return body


@pytest.fixture
def client():
    c = boto3.client("datazone", region_name="sa-east-1",
                     aws_access_key_id="test", aws_secret_access_key="test")
    with Stubber(c) as stub:
        c.stub = stub
        yield c
        stub.assert_no_pending_responses()


def expect_start(client):
    client.stub.add_response("start_data_source_run", run_response("REQUESTED"),
                             {"domainIdentifier": DOMAIN, "dataSourceIdentifier": SOURCE})


def expect_get(client, status, **stats):
    client.stub.add_response("get_data_source_run", run_response(status, **stats),
                             {"domainIdentifier": DOMAIN, "identifier": RUN})


def run_sync(client, timeout=100, clock=lambda: 0):
    return dz.sync(client, DOMAIN, SOURCE, timeout, 1, sleep=lambda _: None, clock=clock)


def test_success_after_polling(client):
    expect_start(client)
    expect_get(client, "RUNNING")
    expect_get(client, "SUCCESS", added=1)
    assert "added=1" in run_sync(client)


def test_rerun_with_unchanged_assets_is_success(client):
    expect_start(client)
    expect_get(client, "SUCCESS", unchanged=2)
    assert "unchanged=2" in run_sync(client)


def test_conflict_waits_and_starts_own_run(client):
    client.stub.add_client_error("start_data_source_run", "ConflictException", http_status_code=409)
    expect_start(client)
    expect_get(client, "SUCCESS", updated=1)
    run_sync(client)


@pytest.mark.parametrize("status,stats", [
    ("FAILED", {}),
    ("PARTIALLY_SUCCEEDED", {"added": 1, "failed": 1}),
    ("SUCCESS", {"added": 1, "failed": 1}),
    ("SUCCESS", {"skipped": 3}),
    ("SUCCESS", {}),
])
def test_not_published_fails(client, status, stats):
    expect_start(client)
    expect_get(client, status, **stats)
    with pytest.raises(dz.SyncError):
        run_sync(client)


def test_timeout(client):
    expect_start(client)
    expect_get(client, "RUNNING")
    times = iter([0, 200])
    with pytest.raises(dz.SyncError, match="tempo esgotado"):
        run_sync(client, clock=lambda: next(times))


def test_config_has_sync_settings():
    cfg = dz.yamldecode_config()
    assert cfg["region"] == "us-east-1"
    assert cfg["sync"]["timeout_seconds"] > cfg["sync"]["poll_seconds"] > 0


def test_run_sem_assets_vale_quando_o_repositorio_nao_declara_tabelas():
    run = {"status": "SUCCESS", "runStatisticsForAssets": {}}
    assert "added=0" in dz.check(run, require_assets=False)


# ---------- resolve: projeto e data source pelo database ----------
class FakeDZ:
    def __init__(self, projects, sources, details):
        self.projects, self.sources, self.details = projects, sources, details

    def list_projects(self, **kw):
        return {"items": self.projects}

    def list_data_sources(self, projectIdentifier, **kw):
        if projectIdentifier == "negado":
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "x"}}, "ListDataSources")
        return {"items": self.sources.get(projectIdentifier, [])}

    def get_data_source(self, identifier, **kw):
        return {"configuration": {"glueRunConfiguration": {"relationalFilterConfigurations":
                [{"databaseName": d} for d in self.details[identifier]]}}}


def source(id_, name="ds", type_="GLUE", status="READY"):
    return {"dataSourceId": id_, "name": name, "type": type_, "status": status}


def fake(**extra):
    return FakeDZ([{"id": "p1", "name": "produtor"}, {"id": "p2", "name": "outro"}, {"id": "negado", "name": "x"}],
                  {"p1": [source("d1"), source("d2", type_="REDSHIFT")], "p2": extra.get("p2", [])},
                  {"d1": ["raw", "trusted"], "d2": ["raw"], "d3": ["raw"]})


def test_resolve_finds_by_database_and_skips_denied_projects():
    assert dz.resolve(fake(), "dom", "raw") == ("p1", "d1")
    assert dz.resolve(fake(), "dom", "trusted") == ("p1", "d1")


def test_resolve_ignores_failed_and_non_glue_sources():
    client = FakeDZ([{"id": "p1", "name": "produtor"}], {"p1": [source("d1", status="FAILED_CREATION"), source("d2", type_="REDSHIFT")]},
                    {"d1": ["raw"], "d2": ["raw"]})
    with pytest.raises(dz.SyncError, match="nenhum data source"):
        dz.resolve(client, "dom", "raw")


def test_resolve_ambiguous_asks_for_project_and_name_disambiguates():
    client = fake(p2=[source("d3", name="copia")])
    with pytest.raises(dz.SyncError, match="mais de um data source.*datazone_project"):
        dz.resolve(client, "dom", "raw")
    assert dz.resolve(client, "dom", "raw", project_name="outro") == ("p2", "d3")
    assert dz.resolve(client, "dom", "raw", project_id="p1") == ("p1", "d1")


def test_resolve_unknown_project_name_and_explicit_ids():
    with pytest.raises(dz.SyncError, match="não existe"):
        dz.resolve(fake(), "dom", "raw", project_name="nada")
    assert dz.resolve(fake(), "dom", "qualquer", project_id="pX", data_source_id="dY") == ("pX", "dY")
