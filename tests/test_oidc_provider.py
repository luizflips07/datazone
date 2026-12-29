import sys
from pathlib import Path

import boto3
from botocore.stub import Stubber

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import oidc_provider as op  # noqa: E402

URL = "token.actions.githubusercontent.com"
ARN = f"arn:aws:iam::123456789012:oidc-provider/{URL}"


def iam_with(providers, tags=None):
    client = boto3.client("iam", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="y")
    stub = Stubber(client)
    stub.add_response("list_open_id_connect_providers", {"OpenIDConnectProviderList": [{"Arn": a} for a in providers]})
    if tags is not None:
        stub.add_response("list_open_id_connect_provider_tags", {"Tags": tags}, {"OpenIDConnectProviderArn": ARN})
    stub.activate()
    return client


def test_missing_provider():
    assert op.find(iam_with([]), "proj", URL) == {"exists": "false", "managed": "false", "arn": ""}


def test_other_providers_are_ignored():
    client = iam_with(["arn:aws:iam::123456789012:oidc-provider/outro.exemplo.com"])
    assert op.find(client, "proj", URL)["exists"] == "false"


def test_existing_provider_from_another_project_is_reused_not_managed():
    tags = [{"Key": "project", "Value": "outro"}, {"Key": "managed-by", "Value": "terraform"}]
    assert op.find(iam_with([ARN], tags), "proj", URL) == {"exists": "true", "managed": "false", "arn": ARN}


def test_provider_without_tags_is_not_managed():
    assert op.find(iam_with([ARN], []), "proj", URL)["managed"] == "false"


def test_provider_created_by_this_project_stays_managed():
    tags = [{"Key": "project", "Value": "proj"}, {"Key": "managed-by", "Value": "terraform"}]
    assert op.find(iam_with([ARN], tags), "proj", URL) == {"exists": "true", "managed": "true", "arn": ARN}


def test_provider_created_under_the_previous_project_name_stays_managed():
    tags = [{"Key": "project", "Value": "catalogo-dados"}, {"Key": "managed-by", "Value": "terraform"}]
    assert op.find(iam_with([ARN], tags), "data-catalog", URL)["managed"] == "true"
