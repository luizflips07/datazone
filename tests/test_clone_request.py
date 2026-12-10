import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import clone_configure as cc  # noqa: E402
import clone_request as cr  # noqa: E402

GOOD = {
    cr.NAME_FIELD: "novo-repo",
    cr.PROJECT_FIELD: "datazone-vendas",
    cr.ENVIRONMENT_FIELD: "dev",
    cr.REGION_FIELD: "us-east-1",
    cr.DATABASE_FIELD: "comercial_vendas",
    cr.OWNER_FIELD: "squad-comercial",
    cr.COST_FIELD: "9876",
    "TFSTATE_BUCKET": "empresa-state",
    "DATA_BUCKET": "empresa-dados",
    "PRODUCER_DEPLOY_ROLE_ARN": "arn:aws:iam::123456789012:role/gha-datazone-vendas-producer",
    "TFSTATE_KMS_KEY_ARN": "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000",
    "PRODUCER_SYNC_ROLE_ARN": "arn:aws:iam::123456789012:role/gha-datazone-vendas-sync",
    "DATAZONE_SYNC_ROLE_ARN": "arn:aws:iam::123456789012:role/datazone-vendas-datazone-sync",
    "DATAZONE_DOMAIN_ID": "dzd-abc123def456",
    "DATAZONE_DATA_SOURCE_ID": "pendente",
}
KEYS = {"name": cr.NAME_FIELD, "project": cr.PROJECT_FIELD, "environment": cr.ENVIRONMENT_FIELD,
        "region": cr.REGION_FIELD, "database": cr.DATABASE_FIELD, "owner": cr.OWNER_FIELD,
        "cost": cr.COST_FIELD} | {name: name for name in cr.SECRETS}
FORM = ROOT / ".github" / "ISSUE_TEMPLATE" / "clonar-repositorio.yml"


def _body(**changes: str) -> str:
    values = GOOD | {KEYS[k]: v for k, v in changes.items()}
    return "".join(f"### {label}\r\n\r\n{value}\r\n\r\n" for label, value in values.items())


def _repo(tmp_path: Path) -> Path:
    """Cópia do config.yaml com um project fixo: o teste vale também dentro de um clone."""
    text = (ROOT / "config.yaml").read_text(encoding="utf-8")
    text = cr.set_value(text, "project", "projeto-de-origem")
    (tmp_path / "config.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def test_reads_all_required_fields():
    assert cr.parse(_body()) == GOOD


@pytest.mark.parametrize("changes", [
    {"name": ""}, {"name": ".."}, {"name": "outro/dono"}, {"name": "x;rm -rf ."},
    {"project": ""}, {"project": "Vendas"}, {"project": "ab"}, {"project": "a" * 31},
    {"environment": ""}, {"environment": "Prod"},
    {"region": ""}, {"region": "brasil"}, {"region": "us-east-1; id"},
    {"database": ""}, {"database": "com-hifen"}, {"database": "1vendas"},
    {"owner": ""}, {"owner": "squad dados"}, {"owner": 'x"\nregion: y'},
    {"cost": ""}, {"cost": "$(id)"}, {"cost": "_No response_"},
    *[{name: ""} for name in cr.SECRETS],
    {"TFSTATE_BUCKET": "s3://empresa"}, {"DATA_BUCKET": "Maiuscula"},
    {"PRODUCER_DEPLOY_ROLE_ARN": "gha-role"}, {"PRODUCER_SYNC_ROLE_ARN": "arn:aws:iam::123:role/x"},
    {"DATAZONE_SYNC_ROLE_ARN": "arn:aws:iam::123456789012:user/x"},
    {"TFSTATE_KMS_KEY_ARN": "alias/datazone"}, {"DATAZONE_DOMAIN_ID": "meu-dominio"},
    {"DATAZONE_DATA_SOURCE_ID": "$(id)"},
])
def test_rejects_missing_or_invalid_values(changes):
    with pytest.raises(ValueError):
        cr.parse(_body(**changes))


def test_reports_every_problem_at_once():
    with pytest.raises(ValueError) as error:
        cr.parse(_body(region="", database="X"))
    assert cr.REGION_FIELD in str(error.value) and cr.DATABASE_FIELD in str(error.value)


def test_rejects_free_text_issue():
    with pytest.raises(ValueError):
        cr.parse("quero um clone")


def test_main_writes_the_values_into_the_copy(tmp_path, monkeypatch):
    root, output, answer = _repo(tmp_path), tmp_path / "out", tmp_path / "resposta.md"
    before = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    monkeypatch.setenv("ISSUE_BODY", _body())
    monkeypatch.setenv("ROOT_PATH", str(root))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("REPLY_FILE", str(answer))
    monkeypatch.setenv("OWNER", "dono")
    assert cr.main() == 0

    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    assert (cfg["project"], cfg["environment"], cfg["region"]) == ("datazone-vendas", "dev", "us-east-1")
    assert cfg["glue"]["database"] == "comercial_vendas"
    assert (cfg["tags"]["owner"], cfg["tags"]["cost-center"]) == ("squad-comercial", "9876")
    assert cfg["sync"] == before["sync"]
    assert cfg["glue"]["data_bucket"] == before["glue"]["data_bucket"]
    assert output.read_text(encoding="utf-8").splitlines() == ["repo_name=novo-repo", "project=datazone-vendas"]

    text = answer.read_text(encoding="utf-8")
    assert "https://github.com/dono/novo-repo" in text
    assert "gh secret set DATAZONE_DATA_SOURCE_ID --repo dono/novo-repo --env datazone-sync" in text


def test_project_stays_unquoted_for_the_deploy_workflow(tmp_path):
    """O deploy.yml monta a key do state com sed sobre a linha `project:`."""
    config = (_repo(tmp_path) / "config.yaml").read_text(encoding="utf-8")
    updated = cr.apply_config(config, GOOD)
    assert re.search(r"^project:[ \t]*datazone-vendas$", updated, re.MULTILINE)
    assert 'cost-center: "9876"' in updated


def test_form_covers_every_secret_and_variable_the_pipeline_uses():
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    assert set(re.findall(r"secrets\.([A-Z_]+)", workflow)) == set(cr.SECRETS)
    assert set(re.findall(r"vars\.([A-Z_]+)", workflow)) == set(cr.settings(GOOD)["variables"])


def test_each_secret_goes_to_the_environment_that_reads_it():
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8"))["jobs"]
    for job in jobs.values():
        for name in re.findall(r"secrets\.([A-Z_]+)", str(job)):
            assert cr.SECRETS[name] in (None, job.get("environment")), name


def test_secret_values_never_leave_the_settings_file(tmp_path, monkeypatch, capsys):
    root = _repo(tmp_path)
    files = {name: tmp_path / name for name in ("REPLY_FILE", "REDACTED_FILE", "SETTINGS_FILE", "GITHUB_OUTPUT")}
    for name, path in files.items():
        monkeypatch.setenv(name, str(path))
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"issue": {"body": _body(DATAZONE_DATA_SOURCE_ID="abc123xyz")}}), encoding="utf-8")
    monkeypatch.delenv("ISSUE_BODY", raising=False)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("ROOT_PATH", str(root))
    assert cr.main() == 0

    values = [GOOD[name] for name in cr.SECRETS if name != "DATAZONE_DATA_SOURCE_ID"] + ["abc123xyz"]
    public = capsys.readouterr().out + "".join(
        files[name].read_text(encoding="utf-8") for name in ("REPLY_FILE", "REDACTED_FILE", "GITHUB_OUTPUT"))
    public += (root / "config.yaml").read_text(encoding="utf-8")
    assert [value for value in values if value in public] == []
    redacted = files["REDACTED_FILE"].read_text(encoding="utf-8")
    assert redacted.count(cr.REDACTED) == len(cr.SECRETS) and "datazone-vendas" in redacted
    saved = json.loads(files["SETTINGS_FILE"].read_text(encoding="utf-8"))
    assert [s["value"] for s in saved["secrets"]] == values


def test_configure_registers_everything_without_values_in_the_arguments():
    calls = []
    cc.configure("dono/novo", cr.settings(GOOD), run=lambda args, stdin=None: calls.append((args, stdin)) or True)
    assert (["variable", "set", "AWS_REGION", "--repo", "dono/novo"], "us-east-1") in calls
    secrets = {args[2]: (args, stdin) for args, stdin in calls if args[:2] == ["secret", "set"]}
    assert set(secrets) == set(cr.SECRETS)
    for name, (args, stdin) in secrets.items():
        assert stdin == GOOD[name] and GOOD[name] not in args
        assert (args[-2:] == ["--env", cr.SECRETS[name]]) == bool(cr.SECRETS[name])
    # os environments existem antes dos secrets deles
    first_secret = next(i for i, (args, _) in enumerate(calls) if args[:2] == ["secret", "set"])
    assert sum("environments/" in " ".join(args) for args, _ in calls[:first_secret]) == 4


def test_configure_falls_back_when_the_plan_has_no_branch_policy():
    calls = []

    def run(args, stdin=None):
        calls.append(args)
        return "--input" not in args  # o PUT com restrição de branch é recusado

    cc.configure("dono/novo", cr.settings(GOOD), run=run)
    assert ["api", "--method", "PUT", "repos/dono/novo/environments/producer-prod"] in calls


def test_configure_stops_and_names_what_failed():
    with pytest.raises(cc.ConfigureError, match="DATA_BUCKET"):
        cc.configure("dono/novo", cr.settings(GOOD), run=lambda args, stdin=None: "DATA_BUCKET" not in args)


@pytest.mark.parametrize("body", [_body(project="projeto-de-origem"), _body(region="x"), ""])
def test_invalid_request_changes_nothing(tmp_path, monkeypatch, body):
    root, output = _repo(tmp_path), tmp_path / "out"
    monkeypatch.setenv("ISSUE_BODY", body)
    monkeypatch.setenv("ROOT_PATH", str(root))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    before = (root / "config.yaml").read_bytes()
    assert cr.main() == 1
    assert (root / "config.yaml").read_bytes() == before
    assert output.read_text(encoding="utf-8").startswith("error=")


def test_form_asks_every_field_as_required():
    form = yaml.safe_load(FORM.read_text(encoding="utf-8"))
    fields = {f["attributes"]["label"]: f["validations"]["required"] for f in form["body"] if f["type"] != "markdown"}
    assert fields == dict.fromkeys(cr.RULES, True)
    assert form["title"].startswith("[clone]")
