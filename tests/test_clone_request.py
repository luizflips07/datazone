import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import clone_request as cr  # noqa: E402

GOOD = {
    cr.NAME_FIELD: "novo-repo",
    cr.PROJECT_FIELD: "datazone-vendas",
    cr.ENVIRONMENT_FIELD: "dev",
    cr.REGION_FIELD: "us-east-1",
    cr.DATABASE_FIELD: "comercial_vendas",
    cr.OWNER_FIELD: "squad-comercial",
    cr.COST_FIELD: "9876",
}
KEYS = {"name": cr.NAME_FIELD, "project": cr.PROJECT_FIELD, "environment": cr.ENVIRONMENT_FIELD,
        "region": cr.REGION_FIELD, "database": cr.DATABASE_FIELD, "owner": cr.OWNER_FIELD,
        "cost": cr.COST_FIELD}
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
    assert 'gh variable set AWS_REGION --repo dono/novo-repo --body "us-east-1"' in text
    assert "gh secret set DATAZONE_DATA_SOURCE_ID --repo dono/novo-repo --env datazone-sync" in text


def test_project_stays_unquoted_for_the_deploy_workflow(tmp_path):
    """O deploy.yml monta a key do state com sed sobre a linha `project:`."""
    config = (_repo(tmp_path) / "config.yaml").read_text(encoding="utf-8")
    updated = cr.apply_config(config, GOOD)
    assert re.search(r"^project:[ \t]*datazone-vendas$", updated, re.MULTILINE)
    assert 'cost-center: "9876"' in updated


def test_reply_lists_every_secret_the_pipeline_uses():
    workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    used = {part.split("}")[0].strip() for part in workflow.split("secrets.")[1:]}
    text = cr.reply("dono", GOOD)
    assert used and all(f"gh secret set {name} " in text for name in used)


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
