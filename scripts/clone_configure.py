"""Cadastra no repositório novo a variável, os environments e os secrets do pedido de clone.

  REPO           dono/repositorio criado
  SETTINGS_FILE  JSON gerado pelo clone_request.py
  GH_TOKEN       CLONE_TOKEN, usado pela GitHub CLI

Os valores vão pela entrada padrão da CLI: não aparecem no log nem na lista de processos.
Só biblioteca padrão.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


class ConfigureError(Exception):
    pass


def gh(args: list[str], stdin: str | None = None) -> bool:
    return subprocess.run(["gh", *args], input=stdin, text=True, stdout=subprocess.DEVNULL).returncode == 0


def create_environment(repo: str, name: str, run=gh) -> None:
    """Cria o environment restrito à branch main."""
    url = f"repos/{repo}/environments/{name}"
    policy = {"deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True}}
    if run(["api", "--method", "PUT", url, "--input", "-"], json.dumps(policy)):
        if run(["api", "--method", "POST", f"{url}/deployment-branch-policies", "-f", "name=main"]):
            return
        raise ConfigureError(f"não foi possível restringir o environment {name} à main")
    # a restrição por branch depende do plano do GitHub em repositório privado
    if not run(["api", "--method", "PUT", url]):
        raise ConfigureError(f"não foi possível criar o environment {name}")
    print(f"::warning::environment {name} criado sem restrição de branch")


def configure(repo: str, settings: dict, run=gh) -> None:
    for name, value in settings["variables"].items():
        if not run(["variable", "set", name, "--repo", repo], value):
            raise ConfigureError(f"não foi possível criar a variável {name}")
    environments = dict.fromkeys(s["environment"] for s in settings["secrets"] if s["environment"])
    for environment in environments:
        create_environment(repo, environment, run)
    for secret in settings["secrets"]:
        args = ["secret", "set", secret["name"], "--repo", repo]
        if secret["environment"]:
            args += ["--env", secret["environment"]]
        if not run(args, secret["value"]):
            raise ConfigureError(f"não foi possível criar o secret {secret['name']}")
        print(f"secret {secret['name']} cadastrado")


def main() -> int:
    repo = os.environ["REPO"]
    settings = json.loads(Path(os.environ["SETTINGS_FILE"]).read_text(encoding="utf-8"))
    try:
        configure(repo, settings)
    except ConfigureError as exc:
        message = f"o repositório {repo} foi criado, mas {exc}; confira as permissões do CLONE_TOKEN"
        print(f"::error::{message}")
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as fh:
                fh.write(f"error={message}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
