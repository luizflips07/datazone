import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import buckets  # noqa: E402

CFG = {"project": "cat", "region": "us-east-1"}
ACC = "123456789012"


class S3:
    def __init__(self, head_error=None):
        self.head_error, self.calls = head_error, []

    def __getattr__(self, name):
        def call(**kwargs):
            self.calls.append(name)
            if name == "head_bucket":
                assert kwargs["ExpectedBucketOwner"] == ACC
                if self.head_error:
                    raise ClientError({"Error": {"Code": self.head_error}}, name)

        return call


def test_default_names_and_overrides():
    assert buckets.names(CFG, ACC) == {u: f"cat-{u}-{ACC}-us-east-1" for u in ("state", "artifacts", "data")}
    assert buckets.names(CFG, ACC, "do-secret")["state"] == "do-secret"
    chosen = buckets.names(CFG | {"buckets": {"state": "meu-state", "data": "meus-dados", "artifacts": ""}}, ACC, "do-secret")
    assert (chosen["state"], chosen["data"], chosen["artifacts"]) == ("meu-state", "meus-dados", f"cat-artifacts-{ACC}-us-east-1")


def test_rejects_invalid_name():
    with pytest.raises(buckets.BucketError, match="artifacts"):
        buckets.names(CFG | {"buckets": {"artifacts": "Com_Maiuscula"}}, ACC)


def test_existing_bucket_is_not_changed():
    s3 = S3()
    assert buckets.ensure_bucket(s3, "b", "us-east-1", ACC, 30) == "existente"
    assert s3.calls == ["head_bucket"]


def test_missing_bucket_is_created_and_protected():
    s3 = S3("404")
    assert buckets.ensure_bucket(s3, "b", "us-east-1", ACC, 30) == "criado"
    assert s3.calls[1:] == ["create_bucket", "put_public_access_block", "put_bucket_encryption",
                            "put_bucket_versioning", "put_bucket_lifecycle_configuration"]


@pytest.mark.parametrize("error", ["403", "301"])
def test_bucket_of_another_account_or_region_is_never_used(error):
    s3 = S3(error)
    with pytest.raises(buckets.BucketError):
        buckets.ensure_bucket(s3, "b", "us-east-1", ACC)
    assert s3.calls == ["head_bucket"]
