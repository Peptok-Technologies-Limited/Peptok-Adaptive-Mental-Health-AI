from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROVIDER_DIRECTORY = Path(__file__).resolve().parent
METADATA_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def _run(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if check and result.returncode:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {command[0]}\n"
            f"{result.stderr[-3000:]}",
        )
    return result


def _check_build_context_exclusions(temp_root: Path) -> None:
    context = temp_root / "context"
    context.mkdir()
    (context / ".dockerignore").write_text(
        (ROOT / ".dockerignore").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (context / "Dockerfile").write_text(
        "FROM scratch\nCOPY . /context/\n",
        encoding="utf-8",
    )
    (context / "keep.txt").write_text("included", encoding="utf-8")
    sensitive_files = (
        ".env",
        ".env.production",
        "nested/.env",
        "nested/.env.production",
        "terraform.tfstate",
        "terraform.tfstate.backup",
        "nested/terraform.tfstate",
        "nested/terraform.tfstate.backup",
        "production.tfvars",
        "production.tfvars.json",
        "nested/production.tfvars",
        "nested/production.tfvars.json",
    )
    for relative_path in sensitive_files:
        path = context / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic-exclusion-check", encoding="utf-8")

    output = temp_root / "context-output"
    _run(
        [
            "docker",
            "buildx",
            "build",
            "--file",
            "Dockerfile",
            "--output",
            f"type=local,dest={output}",
            str(context),
        ]
    )
    exported_context = output / "context"
    if not (exported_context / "keep.txt").is_file():
        raise AssertionError(
            "Docker context check did not retain the non-secret sentinel"
        )
    included = [
        relative_path
        for relative_path in sensitive_files
        if (exported_context / relative_path).exists()
    ]
    if included:
        raise AssertionError(
            f"Docker context contains excluded file patterns: {included}"
        )


def _write_credentials(path: Path) -> str:
    api_key = secrets.token_urlsafe(32)
    payload = [
        {
            "tenant_id": "container-acceptance",
            "name": "Synthetic container acceptance tenant",
            "api_key": api_key,
            "permissions": ["inference:generate", "inference:metrics:read"],
            "model_access": ["pamha-core"],
            "roles": ["inference_service"],
            "environment": "testing",
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        }
    ]
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o444)
    return api_key


def _request(
    url: str,
    *,
    method: str = "GET",
    api_key: str | None = None,
    payload: dict | None = None,
) -> tuple[int, bytes]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {}
    if api_key is not None:
        headers["Authorization"] = f"Bearer {api_key}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _container_info(container_id: str) -> dict:
    return json.loads(_run(["docker", "inspect", container_id]).stdout)[0]


def _wait_for_readiness(container_id: str, port: int) -> None:
    url = f"http://127.0.0.1:{port}/health/ready"
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            status, body = _request(url)
            if status == 200 and json.loads(body)["status"] == "ok":
                return
        except (OSError, TimeoutError, json.JSONDecodeError):
            pass
        info = _container_info(container_id)
        if info["State"]["Status"] != "running":
            logs = _run(["docker", "logs", container_id], check=False).stderr
            raise RuntimeError(f"Container exited before readiness: {logs[-3000:]}")
        time.sleep(0.5)
    raise TimeoutError("Inference container did not become ready within 120 seconds")


def _assert_runtime_configuration(container_id: str) -> None:
    info = _container_info(container_id)
    if info["Config"]["User"] != "10001:10001":
        raise AssertionError(
            "Container does not run as the configured non-root UID/GID"
        )
    if info["HostConfig"]["ReadonlyRootfs"] is not True:
        raise AssertionError("Container root filesystem is not read-only")
    mounts = {mount["Destination"]: mount for mount in info["Mounts"]}
    if mounts.get("/var/lib/pamha", {}).get("RW") is not True:
        raise AssertionError("Persistent state volume is not writable")
    for destination in (
        "/run/secrets/tenant-credentials.json",
        "/run/acceptance",
    ):
        if mounts.get(destination, {}).get("RW") is not False:
            raise AssertionError(
                f"Sensitive test mount is not read-only: {destination}"
            )
    if "/tmp" not in info["HostConfig"].get("Tmpfs", {}):
        raise AssertionError("Container does not have the bounded /tmp tmpfs")


def _assert_emf_export(container_id: str) -> None:
    logs = _run(["docker", "logs", container_id]).stdout
    for line in logs.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        metric_sets = event.get("_aws", {}).get("CloudWatchMetrics", [])
        if (
            event.get("Service") == "inference"
            and event.get("InferenceRequestsTotal") == 1
            and event.get("InferenceRequestsGood") == 1
            and any(item.get("Namespace") == "PAMHA/Inference" for item in metric_sets)
        ):
            return
    raise AssertionError("Container did not emit successful inference EMF metrics")


def run_acceptance(image: str, expected_config_digest: str) -> None:
    if not METADATA_DIGEST.fullmatch(expected_config_digest):
        raise ValueError("Expected image config digest must be a SHA-256 digest")
    actual_config_digest = _run(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            image,
        ]
    ).stdout.strip()
    if actual_config_digest != expected_config_digest:
        raise AssertionError(
            "Loaded image config digest differs from the BuildKit metadata digest",
        )

    with tempfile.TemporaryDirectory(prefix="pamha-container-acceptance-") as directory:
        temp_root = Path(directory)
        _check_build_context_exclusions(temp_root)
        state = temp_root / "state"
        state.mkdir()
        _run(["sudo", "chown", "10001:10001", str(state)])
        credentials = temp_root / "tenant-credentials.json"
        api_key = _write_credentials(credentials)
        _run(
            [
                "docker",
                "run",
                "--rm",
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                "--mount",
                f"type=bind,src={state},dst=/var/lib/pamha",
                "--mount",
                f"type=bind,src={PROVIDER_DIRECTORY},dst=/run/acceptance,readonly",
                "--env",
                "PYTHONPATH=/run/acceptance",
                "--entrypoint",
                "python",
                image,
                "-c",
                (
                    "from pamha_container_test_provider import (\n"
                    "    register_synthetic_model,\n"
                    ")\n"
                    "register_synthetic_model('/var/lib/pamha')"
                ),
            ]
        )
        if not (state / "registry.sqlite3").is_file():
            raise AssertionError("Synthetic model setup did not persist registry state")
        if os.name == "posix" and (state / "registry.sqlite3").stat().st_uid != 10001:
            raise AssertionError(
                "Registry state is not owned by the container runtime UID"
            )

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        container_name = f"pamha-acceptance-{uuid.uuid4().hex[:12]}"
        container_id = _run(
            [
                "docker",
                "run",
                "--detach",
                "--name",
                container_name,
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges:true",
                "--pids-limit",
                "128",
                "--publish",
                f"127.0.0.1:{port}:8000",
                "--mount",
                f"type=bind,src={state},dst=/var/lib/pamha",
                "--mount",
                f"type=bind,src={credentials},dst=/run/secrets/tenant-credentials.json,readonly",
                "--mount",
                f"type=bind,src={PROVIDER_DIRECTORY},dst=/run/acceptance,readonly",
                "--env",
                "PYTHONPATH=/run/acceptance",
                "--env",
                "PAMHA_ENVIRONMENT=testing",
                "--env",
                "PAMHA_AUTH_MODE=static",
                "--env",
                "PAMHA_REGISTRY_ROOT=/var/lib/pamha",
                "--env",
                "PAMHA_TENANT_CREDENTIALS_FILE=/run/secrets/tenant-credentials.json",
                "--env",
                "PAMHA_REQUIRED_MODELS=pamha-core",
                "--env",
                "PAMHA_MODEL_RELEASE_VERIFIER_FACTORY=pamha_container_test_provider:create_verifier",
                "--env",
                "PAMHA_DEVICE=cpu",
                "--env",
                "PAMHA_PRECISION=fp32",
                image,
            ]
        ).stdout.strip()
        try:
            _assert_runtime_configuration(container_id)
            _wait_for_readiness(container_id, port)
            state_probe = _run(
                [
                    "docker",
                    "exec",
                    container_id,
                    "python",
                    "-c",
                    (
                        "from pathlib import Path\n"
                        "Path('/var/lib/pamha/acceptance-write-probe').write_text('x')"
                    ),
                ]
            )
            state_probe_path = state / "acceptance-write-probe"
            if state_probe.returncode != 0 or not state_probe_path.is_file():
                raise AssertionError(
                    "Container could not write to its persistent state mount"
                )
            if os.name == "posix" and state_probe_path.stat().st_uid != 10001:
                raise AssertionError(
                    "Persistent state write did not use the container runtime UID"
                )
            live_status, _ = _request(f"http://127.0.0.1:{port}/health/live")
            if live_status != 200:
                raise AssertionError(f"Liveness endpoint returned HTTP {live_status}")

            unauthorized_status, _ = _request(
                f"http://127.0.0.1:{port}/v1/generations",
                method="POST",
            )
            if unauthorized_status != 401:
                raise AssertionError(
                    f"Unauthenticated generation returned HTTP {unauthorized_status}",
                )
            payload = {
                "model_id": "pamha-core",
                "model_version": "0.0.0-ci",
                "prompt": "Synthetic infrastructure check",
                "options": {"max_new_tokens": 1, "greedy": True},
            }
            generation_status, generation_body = _request(
                f"http://127.0.0.1:{port}/v1/generations",
                method="POST",
                api_key=api_key,
                payload=payload,
            )
            if generation_status != 200:
                raise AssertionError(
                    f"Authorized synthetic generation returned HTTP "
                    f"{generation_status}",
                )
            generation = json.loads(generation_body)
            if generation.get("model_version") != "0.0.0-ci":
                raise AssertionError(
                    "Inference response did not identify the synthetic model"
                )
            metrics_status, metrics_body = _request(
                f"http://127.0.0.1:{port}/metrics",
                api_key=api_key,
            )
            if (
                metrics_status != 200
                or b"pamha_inference_requests_total" not in metrics_body
            ):
                raise AssertionError(
                    "Authenticated Prometheus metrics route was not available"
                )
            _assert_emf_export(container_id)

            write_probe = _run(
                [
                    "docker",
                    "exec",
                    container_id,
                    "python",
                    "-c",
                    (
                        "from pathlib import Path\n"
                        "Path('/app/ci-write-probe').write_text('x')"
                    ),
                ],
                check=False,
            )
            if write_probe.returncode == 0:
                raise AssertionError(
                    "Application filesystem was writable despite read-only mode"
                )
            print(
                f"Container acceptance passed for image config {expected_config_digest}"
            )
        finally:
            stop_result = _run(
                ["docker", "stop", "--time", "35", container_id], check=False
            )
            final_info = _container_info(container_id)
            exit_code = final_info["State"]["ExitCode"]
            _run(["docker", "rm", container_id], check=False)
            if (
                stop_result.returncode != 0
                or final_info["State"]["Status"] != "exited"
                or exit_code != 0
            ):
                raise AssertionError(
                    f"Container did not exit cleanly on SIGTERM (code {exit_code})"
                )


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: acceptance.py IMAGE EXPECTED_CONFIG_DIGEST")
    run_acceptance(sys.argv[1], sys.argv[2])


if __name__ == "__main__":
    main()
