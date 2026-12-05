"""Real Linux app-image gate; requires coordinated memory admission and monitoring."""

import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROBE = Path(__file__).with_name("resource_probe.py")
STATE_DIR = "/var/lib/goblinshift/ci-telemetry"
LABEL = "goblinshift.test=ci-resource-budget"


def command(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv, test-owned identifiers, no shell
        args,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


@pytest.mark.integration
def test_app_image_under_sidecar_limits_and_adversarial_workload(tmp_path: Path) -> None:
    docker = shutil.which("docker")
    assert docker is not None, "Docker is mandatory for the real CI resource gate"
    receipt = tmp_path / "resource-receipt.json"
    key = "gs-ci-budget-" + uuid.uuid4().hex[:12]
    volume, container, initializer = key + "-state", key + "-probe", key + "-init"
    image = os.environ.get("GS_CI_RESOURCE_IMAGE", key + ":app")
    evidence: dict[str, Any] = {"image": image, "volume": volume, "container": container}
    allocator_environment = json.loads((ROOT / "deploy/coolify/app.json").read_text())["services"][
        "ci-telemetry"
    ]["environment"]
    assert allocator_environment == {"MALLOC_MMAP_THRESHOLD_": "131072"}
    expected_source = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted((ROOT / "src/goblinshift/entrypoints/ci_telemetry").glob("*.py"))
    }
    created_volume = created_container = False
    try:
        if "GS_CI_RESOURCE_IMAGE" not in os.environ:
            build = command(
                [
                    "sh",
                    "scripts/docker-build.sh",
                    "local",
                    "-t",
                    image,
                    "-f",
                    "docker/app.Dockerfile",
                    ".",
                ],
                timeout=1200,
            )
            (tmp_path / "build.stdout").write_text(build.stdout)
            (tmp_path / "build.stderr").write_text(build.stderr)
            assert build.returncode == 0, build.stderr[-4000:]
        inspect_image = command([docker, "image", "inspect", image])
        assert inspect_image.returncode == 0, inspect_image.stderr
        evidence["image_id"] = json.loads(inspect_image.stdout)[0]["Id"]
        create = command([docker, "volume", "create", "--label", LABEL, volume])
        assert create.returncode == 0, create.stderr
        created_volume = True
        init = command(
            [
                docker,
                "run",
                "--name",
                initializer,
                "--label",
                LABEL,
                "--rm",
                "--pull=never",
                "--network=none",
                "--user=0:0",
                "--cap-drop=ALL",
                "--cap-add=CHOWN",
                "--security-opt=no-new-privileges:true",
                "--read-only",
                "--memory=64m",
                "--cpus=0.10",
                "--pids-limit=32",
                "--mount",
                f"type=volume,src={volume},dst={STATE_DIR}",
                image,
                "python",
                "-c",
                f"import os; os.chmod('{STATE_DIR}',0o700); os.chown('{STATE_DIR}',10001,10001)",
            ]
        )
        assert init.returncode == 0, init.stderr
        # Synthetic credentials only. Readable bind modes avoid host UID mapping assumptions.
        for name, value in (("otlp_token", "SYNTHETIC-ONLY"), ("ci_github_token", "")):
            secret = tmp_path / name
            secret.write_text(value)
            secret.chmod(0o444)
        create = command(
            [
                docker,
                "create",
                "--name",
                container,
                "--label",
                LABEL,
                "--pull=never",
                "--network=none",
                "--user=10001:10001",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges:true",
                "--read-only",
                "--memory=64m",
                "--cpus=0.10",
                "--pids-limit=32",
                "--tmpfs",
                "/tmp:size=16m,mode=1777",  # noqa: S108
                "--log-driver=local",
                "--log-opt=max-size=1m",
                "--log-opt=max-file=2",
                "--stop-timeout=10",
                "--env",
                "MALLOC_MMAP_THRESHOLD_=" + allocator_environment["MALLOC_MMAP_THRESHOLD_"],
                "--mount",
                f"type=volume,src={volume},dst={STATE_DIR}",
                "--mount",
                f"type=bind,src={PROBE},dst=/probe/resource_probe.py,readonly",
                "--mount",
                f"type=bind,src={tmp_path / 'otlp_token'},dst=/run/secrets/otlp_token,readonly",
                "--mount",
                f"type=bind,src={tmp_path / 'ci_github_token'},"
                "dst=/run/secrets/ci_github_token,readonly",
                image,
                "python",
                "-B",
                "/probe/resource_probe.py",
                STATE_DIR,
            ]
        )
        assert create.returncode == 0, create.stderr
        created_container = True
        run = command([docker, "start", "--attach", container], timeout=1200)
        evidence["start_exit"] = run.returncode
        (tmp_path / "probe.stdout").write_text(run.stdout)
        (tmp_path / "probe.stderr").write_text(run.stderr)
        inspection = command([docker, "inspect", container])
        assert inspection.returncode == 0, inspection.stderr
        details = json.loads(inspection.stdout)[0]
        evidence["inspection"] = details
        assert run.returncode == 0, run.stdout + run.stderr
        metrics = json.loads(run.stdout.splitlines()[-1])
        evidence["metrics"] = metrics
        assert details["State"]["ExitCode"] == 0
        assert details["State"]["OOMKilled"] is False and details["RestartCount"] == 0
        limits = details["HostConfig"]
        assert limits["Memory"] == 64 * 1024 * 1024 and limits["NanoCpus"] == 100000000
        assert limits["PidsLimit"] == 32 and limits["ReadonlyRootfs"] is True
        assert details["Config"]["User"] == "10001:10001"
        effective_environment = dict(item.split("=", 1) for item in details["Config"]["Env"])
        assert (
            effective_environment["MALLOC_MMAP_THRESHOLD_"]
            == allocator_environment["MALLOC_MMAP_THRESHOLD_"]
        )
        assert metrics["peak_rss_bytes"] <= 42 * 1024 * 1024
        assert 0 < metrics["child_peak_rss_bytes"] <= 42 * 1024 * 1024
        assert metrics["cgroup_peak_bytes"] <= 64 * 1024 * 1024
        assert metrics["source_hashes"] == expected_source
        assert metrics["disk_peak_bytes"] <= 96 * 1024 * 1024
        assert metrics["active_rounds"] == metrics["full_rounds"] == 100
        assert metrics["pending"] == 4096 and metrics["candidates"] == 256
        assert metrics["delivered"] + metrics["pending"] == 100000
        assert metrics["cgroup_peak_bytes"] > 0 and metrics["max_body_bytes"] == 2 * 1024 * 1024
    finally:
        # Retain logs, inspection and SQLite as evidence before removing only our resources.
        if created_container:
            details = command([docker, "inspect", container])
            if details.returncode == 0:
                evidence["final_inspection"] = json.loads(details.stdout)[0]
                if evidence["final_inspection"]["State"]["Running"]:
                    stopped = command([docker, "stop", "--time=1", container])
                    evidence["cleanup_stop_exit"] = stopped.returncode
            logs = command([docker, "logs", container])
            (tmp_path / "final.stdout").write_text(logs.stdout)
            (tmp_path / "final.stderr").write_text(logs.stderr)
            copied = command(
                [
                    docker,
                    "cp",
                    f"{container}:{STATE_DIR}/state.sqlite",
                    str(tmp_path / "state.sqlite"),
                ]
            )
            evidence["state_copy_exit"] = copied.returncode
            removed = command([docker, "rm", "--force", container])
            evidence["container_cleanup_exit"] = removed.returncode
        init_details = command([docker, "inspect", initializer])
        if init_details.returncode == 0:
            removed = command([docker, "rm", "--force", initializer])
            evidence["initializer_cleanup_exit"] = removed.returncode
        if created_volume:
            removed = command([docker, "volume", "rm", volume])
            evidence["volume_cleanup_exit"] = removed.returncode
        receipt.write_text(json.dumps(evidence, indent=2))
        # Image/cache retained for review/reuse by the coordinator; never prune shared state.
