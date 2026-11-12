import base64

import pytest


@pytest.fixture(autouse=True)
def _synthetic_checkpoint_signing_key(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	monkeypatch.setenv(
		"PAMHA_CHECKPOINT_SIGNING_KEY",
		base64.urlsafe_b64encode(b"p" * 32).decode("ascii").rstrip("="),
	)
	monkeypatch.setenv("PAMHA_CHECKPOINT_SIGNING_KEY_ID", "synthetic-tests-v1")
