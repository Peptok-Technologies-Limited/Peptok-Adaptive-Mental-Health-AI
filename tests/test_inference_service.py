import hashlib
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

import pytest
import torch

from pamha_core.auth.cognito import CognitoIdentity
from pamha_core.configs import ModelConfig
from pamha_core.inference import ModelLoader, ModelManager, ModelRegistry
from pamha_core.inference.observability import CloudWatchEMFExporter
from pamha_core.inference.service import (
    METRICS_EXPORTER_ENV,
    MODEL_RELEASE_VERIFIER_FACTORY_ENV,
    _load_cognito_tenant_policies,
    _load_tenants,
    create_app,
    load_inference_metrics_exporter,
    load_model_release_verifier,
)
from pamha_core.model import PAMHACore
from pamha_core.tokenizer import ByteTokenizer


class _ApprovedSyntheticReleaseVerifier:
    def verify_release(self, manifest):
        return (
            manifest["description"] == "Synthetic infrastructure fixture only."
            and "Not trained or clinically validated." in manifest["limitations"]
        )


class _RejectingSyntheticReleaseVerifier:
    def verify_release(self, manifest):
        _ = manifest
        return False


def _register_active_model(root: Path) -> None:
    artifact_dir = root / "artifacts" / "pamha-core" / "1.0.0"
    tokenizer_dir = artifact_dir / "tokenizer"
    tokenizer_dir.mkdir(parents=True)
    tokenizer = ByteTokenizer()
    tokenizer.save(tokenizer_dir)
    config = ModelConfig(
        vocab_size=tokenizer.vocab_size,
        context_length=32,
        width=16,
        layers=1,
        heads=2,
        dropout=0,
    )
    checkpoint = artifact_dir / "model-state.pt"
    torch.save(PAMHACore(config).state_dict(), checkpoint)
    sha256 = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    relative = artifact_dir.relative_to(root).as_posix()
    manifest = {
        "schema_version": 1,
        "model_id": "pamha-core",
        "model_name": "Synthetic integration model",
        "model_family": "language-model",
        "model_version": "1.0.0",
        "architecture": "pamha_core.decoder_transformer",
        "architecture_version": 1,
        "model_config": config.__dict__,
        "tokenizer_id": "synthetic-tokenizer",
        "tokenizer_version": "1",
        "vocabulary_size": tokenizer.vocab_size,
        "context_length": config.context_length,
        "checkpoint_path": f"{relative}/model-state.pt",
        "checkpoint_format": "pytorch_state_dict_v1",
        "checkpoint_checksum": sha256(checkpoint),
        "tokenizer": {
            "type": "byte",
            "path": f"{relative}/tokenizer",
            "files": {"tokenizer.json": sha256(tokenizer_dir / "tokenizer.json")},
            "special_tokens": {
                "pad_id": tokenizer.pad_id,
                "bos_id": tokenizer.bos_id,
                "eos_id": tokenizer.eos_id,
                "unk_id": tokenizer.unk_id,
            },
        },
        "supported_devices": ["cpu"],
        "supported_precisions": ["fp32"],
        "validation_status": "pending",
        "deployment_status": "registered",
        "description": "Synthetic infrastructure fixture only.",
        "limitations": ["Not trained or clinically validated."],
    }
    registry = ModelRegistry(root)
    registry.register(manifest)
    manager = ModelManager(
        registry, ModelLoader(registry), _ApprovedSyntheticReleaseVerifier(),
    )
    manager.validate("pamha-core", "1.0.0")
    manager.activate("pamha-core", "1.0.0", cause="integration fixture")


def test_load_model_release_verifier_from_configured_factory(monkeypatch):
    module = ModuleType("synthetic_release_provider")
    module.create_verifier = _ApprovedSyntheticReleaseVerifier
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv(
        MODEL_RELEASE_VERIFIER_FACTORY_ENV,
        "synthetic_release_provider:create_verifier",
    )

    verifier = load_model_release_verifier()

    assert isinstance(verifier, _ApprovedSyntheticReleaseVerifier)


def test_load_model_release_verifier_rejects_missing_or_invalid_factory(
    monkeypatch,
):
    monkeypatch.delenv(MODEL_RELEASE_VERIFIER_FACTORY_ENV, raising=False)
    with pytest.raises(RuntimeError, match=MODEL_RELEASE_VERIFIER_FACTORY_ENV):
        load_model_release_verifier()

    with pytest.raises(RuntimeError, match=MODEL_RELEASE_VERIFIER_FACTORY_ENV):
        load_model_release_verifier("../untrusted:factory")

    with pytest.raises(RuntimeError, match="Unable to import"):
        load_model_release_verifier(
            "missing_synthetic_release_provider:create_verifier")


def test_load_model_release_verifier_rejects_invalid_factory_result(monkeypatch):
    module = ModuleType("invalid_release_provider")
    module.create_verifier = lambda: object()
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv(
        MODEL_RELEASE_VERIFIER_FACTORY_ENV,
        "invalid_release_provider:create_verifier",
    )

    with pytest.raises(TypeError, match="must return a verifier"):
        load_model_release_verifier()


def test_configured_cloudwatch_metrics_exporter_is_selected(monkeypatch):
    monkeypatch.setenv(METRICS_EXPORTER_ENV, "cloudwatch_emf")
    assert isinstance(load_inference_metrics_exporter(), CloudWatchEMFExporter)
    assert load_inference_metrics_exporter("none") is None

    with pytest.raises(RuntimeError, match=METRICS_EXPORTER_ENV):
        load_inference_metrics_exporter("unknown")


def test_service_authenticator_hashes_configured_keys_and_derives_tenant(tmp_path):
    key = "a-locally-generated-key-with-at-least-32-characters"
    expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    config = tmp_path / "tenants.json"
    config.write_text(json.dumps([{
        "tenant_id": "tenant-a",
        "name": "Tenant A",
        "api_key": key,
        "permissions": ["inference:generate"],
        "model_access": ["pamha-core"],
        "roles": ["inference_service"],
        "environment": "testing",
        "expires_at": expires_at,
    }]), encoding="utf-8")

    manager, authenticate = _load_tenants(config, environment="testing")

    principal = authenticate(key)
    assert principal.tenant_id == "tenant-a"
    assert principal.permissions == ("inference:generate",)
    assert manager.tenant_model_allowed("tenant-a", "pamha-core", "1.0.0")
    assert key not in repr(manager.credentials)
    with pytest.raises(PermissionError):
        authenticate("invalid")


def test_service_authenticator_rejects_empty_or_reused_secrets(tmp_path):
    config = tmp_path / "tenants.json"
    tenant = {
        "tenant_id": "tenant-a",
        "name": "Tenant A",
        "api_key": "",
        "permissions": ["inference:generate"],
        "model_access": ["pamha-core"],
        "roles": ["inference_service"],
        "environment": "testing",
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
    }
    config.write_text(json.dumps([tenant]), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid values"):
        _load_tenants(config, environment="testing")

    tenant["api_key"] = "a-locally-generated-key-with-at-least-32-characters"
    duplicate = {**tenant, "tenant_id": "tenant-b"}
    config.write_text(json.dumps([tenant, duplicate]), encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        _load_tenants(config, environment="testing")

    second = {**tenant, "api_key": "another-local-integration-key-with-32-characters"}
    config.write_text(json.dumps([tenant, second]), encoding="utf-8")
    with pytest.raises(ValueError, match="Tenant IDs"):
        _load_tenants(config, environment="testing")


def test_service_authenticator_binds_credentials_to_environment_and_expiry(tmp_path):
    key = "environment-bound-service-key-with-32-characters"
    config = tmp_path / "tenants.json"
    entry = {
        "tenant_id": "tenant-a",
        "name": "Tenant A",
        "api_key": key,
        "permissions": ["inference:generate"],
        "model_access": ["pamha-core"],
        "roles": ["inference_service"],
        "environment": "testing",
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
    }
    config.write_text(json.dumps([entry]), encoding="utf-8")
    with pytest.raises(ValueError, match="environment mismatch"):
        _load_tenants(config, environment="production")

    entry["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    config.write_text(json.dumps([entry]), encoding="utf-8")
    with pytest.raises(ValueError, match="future"):
        _load_tenants(config, environment="testing")


def test_cognito_tenant_policy_intersects_claimed_scopes_with_role_grants(tmp_path):
    policy_path = tmp_path / "tenant-policies.json"
    policy_path.write_text(json.dumps({
        "version": "v1",
        "tenants": [{
            "tenant_id": "tenant-a",
            "name": "Tenant A",
            "model_access": ["pamha-core"],
            "role_permissions": {
                "inference-service": ["inference:generate"],
            },
        }],
    }), encoding="utf-8")

    class FakeAuthenticator:
        def authenticate(self, token):
            return CognitoIdentity(
                tenant_id="unknown" if token == "token-for-unknown-tenant" else "tenant-a",
                subject="cognito-subject",
                roles=frozenset({"inference-service"}),
                scopes=frozenset({
                    "inference:generate",
                    "inference:metrics:read",
                }),
                mfa_verified=False,
                auth_time=int(datetime.now(timezone.utc).timestamp()),
            )

    manager, authenticate = _load_cognito_tenant_policies(
        policy_path, FakeAuthenticator())

    principal = authenticate("opaque-to-policy-loader")

    assert principal.tenant_id == "tenant-a"
    assert principal.subject == "cognito-subject"
    assert principal.permissions == ("inference:generate",)
    assert manager.tenant_model_allowed("tenant-a", "pamha-core")
    with pytest.raises(PermissionError, match="not active"):
        authenticate("token-for-unknown-tenant")


def test_service_factory_preloads_registered_model_and_serves_inference(tmp_path, monkeypatch):
    registry_root = tmp_path / "registry"
    _register_active_model(registry_root)
    credentials_file = tmp_path / "tenants.json"
    credentials_file.write_text(json.dumps([{
        "tenant_id": "tenant-a",
        "name": "Synthetic test tenant",
        "api_key": "a-local-integration-key-with-at-least-32-characters",
        "permissions": ["inference:generate"],
        "model_access": ["pamha-core"],
        "roles": ["inference_service"],
        "environment": "testing",
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
    }]), encoding="utf-8")
    monkeypatch.setenv("PAMHA_REGISTRY_ROOT", str(registry_root))
    monkeypatch.setenv("PAMHA_TENANT_CREDENTIALS_FILE", str(credentials_file))
    monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
    monkeypatch.setenv("PAMHA_DEVICE", "cpu")
    monkeypatch.setenv("PAMHA_PRECISION", "fp32")
    monkeypatch.setenv("PAMHA_REQUIRED_MODELS", "pamha-core")

    with pytest.raises(RuntimeError, match=MODEL_RELEASE_VERIFIER_FACTORY_ENV):
        create_app()
    module = ModuleType("synthetic_release_provider")
    module.create_verifier = _ApprovedSyntheticReleaseVerifier
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv(
        MODEL_RELEASE_VERIFIER_FACTORY_ENV,
        "synthetic_release_provider:create_verifier",
    )
    module.create_verifier = _RejectingSyntheticReleaseVerifier
    with pytest.raises(PermissionError, match="no valid independent release approval"):
        create_app()
    module.create_verifier = _ApprovedSyntheticReleaseVerifier
    app = create_app()
    body = json.dumps({
        "model_id": "pamha-core",
        "model_version": "1.0.0",
        "prompt": "synthetic",
        "options": {"max_new_tokens": 1, "greedy": True},
    }).encode()
    response_metadata = {}

    def start_response(status, headers):
        response_metadata["status"] = status

    response = b"".join(app({
        "PATH_INFO": "/v1/generations",
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(body)),
        "HTTP_AUTHORIZATION": "Bearer a-local-integration-key-with-at-least-32-characters",
        "wsgi.input": io.BytesIO(body),
    }, start_response))
    assert response_metadata["status"].startswith("200")
    result = json.loads(response)
    assert result["model_id"] == "pamha-core"
    assert result["model_version"] == "1.0.0"
    assert result["output_tokens"] == 1

    inactive_body = body.replace(b'"1.0.0"', b'"0.9.0"')
    inactive_metadata = {}

    def inactive_start_response(status, headers):
        inactive_metadata["status"] = status

    inactive_response = b"".join(app({
        "PATH_INFO": "/v1/generations",
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(inactive_body)),
        "HTTP_AUTHORIZATION": "Bearer a-local-integration-key-with-at-least-32-characters",
        "wsgi.input": io.BytesIO(inactive_body),
    }, inactive_start_response))
    assert inactive_metadata["status"].startswith("403")
    assert json.loads(inactive_response)["error"] == "forbidden"


def test_production_cognito_service_passes_shared_checker_to_authenticator(
    tmp_path, monkeypatch,
):
    checker = lambda claims: claims.get("jti") == "revoked"
    observed = {}
    monkeypatch.setenv("PAMHA_REGISTRY_ROOT", str(tmp_path / "registry"))
    monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
    monkeypatch.setenv("PAMHA_AUTH_MODE", "cognito")
    monkeypatch.setattr(
        "pamha_core.inference.service.load_shared_token_revocation_checker",
        lambda: checker,
    )

    def from_environment(*, revocation_checker=None):
        observed["checker"] = revocation_checker
        raise RuntimeError("stop after verifying provider injection")

    monkeypatch.setattr(
        "pamha_core.inference.service.CognitoAuthenticator.from_environment",
        from_environment,
    )

    with pytest.raises(RuntimeError, match="stop after verifying"):
        create_app()

    assert observed["checker"] is checker
