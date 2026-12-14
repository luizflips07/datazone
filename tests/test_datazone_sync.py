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
    assert cfg["region"] == "sa-east-1"
    assert cfg["sync"]["timeout_seconds"] > cfg["sync"]["poll_seconds"] > 0


def test_run_sem_assets_vale_quando_o_repositorio_nao_declara_tabelas():
    run = {"status": "SUCCESS", "runStatisticsForAssets": {}}
    assert "added=0" in dz.check(run, require_assets=False)


def test_has_tables(tmp_path):
    (tmp_path / "main.tf").write_text("# usando o módulo ../modules/glue_table\n", encoding="utf-8")
    assert not dz.has_tables(tmp_path)
    (tmp_path / "tabela_x.tf").write_text('module "x" {\n  source = "../modules/glue_table"\n}\n', encoding="utf-8")
    assert dz.has_tables(tmp_path)
