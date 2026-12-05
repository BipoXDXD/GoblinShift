import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def service() -> dict[str, object]:
    data = json.loads((ROOT / "deploy/coolify/app.json").read_text())
    ci: dict[str, object] = data["services"]["ci-telemetry"]
    return ci


def test_ci_sidecar_reuses_app_image_with_private_network_and_no_dependencies() -> None:
    data = json.loads((ROOT / "deploy/coolify/app.json").read_text())
    ci = data["services"]["ci-telemetry"]
    assert ci["image"] == data["services"]["api"]["image"]
    assert ci["command"] == ["python", "-m", "goblinshift.entrypoints.ci_telemetry"]
    assert set(ci["networks"]) == {"internal"}
    assert all(key not in ci for key in ("ports", "depends_on", "env_file", "build"))
    assert ci["user"] == "10001:10001" and ci["read_only"]
    assert ci["cap_drop"] == ["ALL"] and ci["security_opt"] == ["no-new-privileges:true"]
    assert ci["deploy"]["resources"]["limits"] == {"memory": "64M", "cpus": "0.10", "pids": 32}
    assert ci["tmpfs"] == ["/tmp:size=16m,mode=1777"]  # noqa: S108 - required bounded tmpfs
    assert ci["pull_policy"] == "never"
    assert ci["volumes"] == [
        {
            "source": "/srv/goblinshift/telemetry/ci",
            "target": "/var/lib/goblinshift/ci-telemetry",
            "type": "bind",
            "bind": {"create_host_path": False},
        }
    ]
    assert {item["source"] for item in ci["secrets"]} == {"otlp_token", "ci_github_token"}
    assert "db_" not in json.dumps(ci) and "docker.sock" not in json.dumps(ci)


def test_ci_healthcheck_only_observes_pid_one_and_limits_stay_at_2560m() -> None:
    ci = service()
    health = json.dumps(ci["healthcheck"])
    assert "/proc/1/cmdline" in health
    assert all(
        word not in health for word in ("urlopen", "connect", "sqlite", "github.com", "readyz")
    )
    total = 0
    for name in ("app.json", "infra.json"):
        data = json.loads((ROOT / "deploy/coolify" / name).read_text())
        total += sum(
            int(item["deploy"]["resources"]["limits"]["memory"][:-1])
            for item in data["services"].values()
            if item["restart"] != "no"
        )
    assert total == 2560


def test_large_allocation_policy_is_fixed_only_for_ci_sidecar() -> None:
    assert service()["environment"] == {"MALLOC_MMAP_THRESHOLD_": "131072"}
    for filename in ("app.json", "infra.json"):
        data = json.loads((ROOT / "deploy/coolify" / filename).read_text())
        for name, item in data["services"].items():
            if name != "ci-telemetry":
                assert "MALLOC_MMAP_THRESHOLD_" not in item.get("environment", {})
