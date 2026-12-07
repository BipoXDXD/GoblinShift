import http.client
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import gate

SHA = "a" * 40


class GateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ci_run = {
            "head_sha": SHA,
            "head_branch": "main",
            "event": "push",
            "path": ".github/workflows/ci.yml",
            "head_repository": {"full_name": "BipoXDXD/stillon"},
            "status": "completed",
            "conclusion": "success",
        }
        self.jobs = [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in gate.REQUIRED["stillon"]
        ]

    def test_all_exact_jobs_success(self) -> None:
        self.assertEqual(gate.validate(self.ci_run, self.jobs, "stillon", SHA), SHA)

    def test_wrong_run_ref_repository_or_state_refused(self) -> None:
        for field, value in [
            ("head_sha", "b" * 40),
            ("head_branch", "feature"),
            ("event", "pull_request"),
            ("path", ".github/workflows/fake.yml"),
            ("conclusion", "failure"),
            ("head_repository", {"full_name": "fork/stillon"}),
            ("status", "in_progress"),
        ]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                gate.validate({**self.ci_run, field: value}, self.jobs, "stillon", SHA)

    def test_missing_duplicate_skipped_failed_or_running_gate_refused(self) -> None:
        for jobs in [
            self.jobs[:-1],
            [*self.jobs, self.jobs[0]],
            [{**self.jobs[0], "conclusion": "skipped"}, *self.jobs[1:]],
            [{**self.jobs[0], "conclusion": "failure"}, *self.jobs[1:]],
            [{**self.jobs[0], "status": "in_progress"}, *self.jobs[1:]],
        ]:
            with self.assertRaises(ValueError):
                gate.validate(self.ci_run, jobs, "stillon", SHA)

    def test_sha_not_interpreted_as_arguments_or_newline(self) -> None:
        for sha in ["a" * 7, "--help", "a" * 40 + "\n"]:
            with self.assertRaises(ValueError):
                gate.validate(self.ci_run, self.jobs, "stillon", sha)


class GoblinShiftGateTests(unittest.TestCase):
    GVISOR_JOURNEYS = "Jornadas reais sob gVisor (Playwright)"

    def setUp(self) -> None:
        self.ci_run = {
            "head_sha": SHA,
            "head_branch": "main",
            "event": "push",
            "path": ".github/workflows/ci.yml",
            "head_repository": {"full_name": "BipoXDXD/GoblinShift"},
            "status": "completed",
            "conclusion": "success",
        }
        self.jobs = [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in gate.REQUIRED["goblinshift"]
        ]

    def test_all_jobs_with_browser_journeys_under_gvisor_succeed(self) -> None:
        self.assertEqual(gate.validate(self.ci_run, self.jobs, "goblinshift", SHA), SHA)

    def test_release_requires_real_results_from_both_legacy_contexts(self) -> None:
        migrated = {"Deploy na VPS", "Jornadas na VPS (pós-deploy)"}
        self.assertEqual(gate.validate(self.ci_run, self.jobs, "goblinshift", SHA), SHA)
        for name in migrated:
            for conclusion in ("skipped", "cancelled", "failure"):
                jobs = [
                    {**job, "conclusion": conclusion} if job["name"] == name else job
                    for job in self.jobs
                ]
                with self.subTest(name=name, conclusion=conclusion), self.assertRaises(ValueError):
                    gate.validate(self.ci_run, jobs, "goblinshift", SHA)

    def test_workflow_run_requires_attempt_and_refuses_a_newer_attempt(self) -> None:
        env = {
            "RELEASE_PROJECT": "goblinshift",
            "GITHUB_REPOSITORY": "BipoXDXD/GoblinShift",
            "RELEASE_COMMIT": SHA,
            "GITHUB_EVENT_NAME": "workflow_run",
            "CI_RUN_ID": "44",
        }
        for attempt, error in [
            ("", "Workflow run requires an exact CI run and attempt"),
            ("1", "CI attempt changed after OCI artifact admission"),
        ]:
            with (
                self.subTest(attempt=attempt),
                patch.dict(os.environ, {**env, "CI_RUN_ATTEMPT": attempt}, clear=True),
                patch.object(gate, "current_main", return_value=True),
                patch.object(
                    gate, "api", return_value={**self.ci_run, "id": 44, "run_attempt": 2}
                ) as api,
                self.assertRaisesRegex(ValueError, error),
            ):
                try:
                    gate.main()
                finally:
                    self.assertEqual(api.call_count, int(bool(attempt)))

    def test_exact_attempt_is_used_in_jobs_query_and_receipt(self) -> None:
        run = {**self.ci_run, "id": 44, "run_attempt": 2}
        jobs = {"total_count": len(self.jobs), "jobs": self.jobs}
        for event in ("workflow_run", "workflow_dispatch"):
            with self.subTest(event=event), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "output"
                env = {
                    "RELEASE_PROJECT": "goblinshift",
                    "GITHUB_REPOSITORY": "BipoXDXD/GoblinShift",
                    "RELEASE_COMMIT": SHA,
                    "GITHUB_EVENT_NAME": event,
                    "GITHUB_OUTPUT": str(output),
                }
                if event == "workflow_run":
                    env.update(CI_RUN_ID="44", CI_RUN_ATTEMPT="2")
                    run_result = run
                else:
                    run_result = {"workflow_runs": [run]}
                with (
                    patch.dict(os.environ, env, clear=True),
                    patch.object(gate, "current_main", return_value=True),
                    patch.object(gate, "api", side_effect=[run_result, jobs]) as api,
                ):
                    gate.main()
                self.assertEqual(
                    api.call_args.args[0],
                    "repos/BipoXDXD/GoblinShift/actions/runs/44/attempts/2/jobs?per_page=100",
                )
                self.assertIn("ci_run=44\nci_attempt=2\n", output.read_text())

    def test_manual_recovery_pins_the_historical_successful_ci_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            env = {
                "RELEASE_PROJECT": "goblinshift",
                "GITHUB_REPOSITORY": "BipoXDXD/GoblinShift",
                "RELEASE_COMMIT": SHA,
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "RESUME_CI_RUN_ID": "44",
                "RESUME_CI_RUN_ATTEMPT": "1",
                "GITHUB_OUTPUT": str(output),
            }
            attempt = {**self.ci_run, "id": 44, "run_attempt": 1}
            jobs = {"total_count": len(self.jobs), "jobs": self.jobs}
            endpoint = "repos/BipoXDXD/GoblinShift/actions/runs/44/attempts/1"

            def api(path: str) -> dict[str, object]:
                if path == endpoint:
                    return attempt
                if path == f"{endpoint}/jobs?per_page=100":
                    return jobs
                self.fail(f"Recovery queried a different CI attempt: {path}")

            with (
                patch.dict(os.environ, env, clear=True),
                patch.object(gate, "current_main", return_value=True),
                patch.object(gate, "api", side_effect=api),
            ):
                gate.main()
            self.assertIn("ci_run=44\nci_attempt=1\n", output.read_text())

    def test_browser_journeys_under_gvisor_cannot_be_missing_or_skipped(self) -> None:
        others = [job for job in self.jobs if job["name"] != self.GVISOR_JOURNEYS]
        skipped = {
            "name": self.GVISOR_JOURNEYS,
            "status": "completed",
            "conclusion": "skipped",
        }
        for jobs in [others, [*others, skipped]]:
            with self.subTest(jobs=len(jobs)), self.assertRaises(ValueError):
                gate.validate(self.ci_run, jobs, "goblinshift", SHA)


class SupersededReleaseTests(unittest.TestCase):
    def test_superseded_release_is_successful_noop_before_any_ci_query(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            env = {
                "RELEASE_PROJECT": "goblinshift",
                "GITHUB_REPOSITORY": "BipoXDXD/GoblinShift",
                "RELEASE_COMMIT": SHA,
                "GITHUB_OUTPUT": str(output),
                "SKIP_SUPERSEDED": "true",
            }
            with (
                patch.dict(os.environ, env, clear=True),
                patch.object(gate, "api", return_value={"sha": "b" * 40}) as api,
            ):
                gate.main()
            self.assertIn("eligible=false", output.read_text())
            self.assertEqual(api.call_count, 1)

    def test_strict_callers_still_refuse_stale_commits(self) -> None:
        with (
            patch.dict(
                os.environ,
                {
                    "RELEASE_PROJECT": "goblinshift",
                    "GITHUB_REPOSITORY": "BipoXDXD/GoblinShift",
                    "RELEASE_COMMIT": SHA,
                },
                clear=True,
            ),
            patch.object(gate, "api", return_value={"sha": "b" * 40}),
            self.assertRaises(ValueError),
        ):
            gate.main()


class _FakeResponse:
    def __init__(
        self,
        status: int,
        body: bytes = b"{}",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._body = body
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}

    def read(self) -> bytes:
        return self._body

    def getheader(self, name: str, default: str | None = None) -> str | None:
        return self._headers.get(name.lower(), default)


class _FakeConnection:
    def __init__(self, outcome: _FakeResponse | BaseException) -> None:
        self._outcome = outcome
        self.closed = False

    def request(self, method: str, url: str, headers: dict[str, str] | None = None) -> None:
        if isinstance(self._outcome, BaseException):
            raise self._outcome

    def getresponse(self) -> _FakeResponse:
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return self._outcome

    def close(self) -> None:
        self.closed = True


class GateApiRetryTests(unittest.TestCase):
    FAKE_GH_CREDENTIAL = "fixture-gh-credential-do-not-leak"

    def test_api_retries_transient_502_then_succeeds(self) -> None:
        conns = [
            _FakeConnection(_FakeResponse(502, b"Bad Gateway")),
            _FakeConnection(_FakeResponse(200, b'{"ok": true}')),
        ]
        with (
            patch.dict(os.environ, {"GH_TOKEN": self.FAKE_GH_CREDENTIAL}, clear=True),
            patch.object(http.client, "HTTPSConnection", side_effect=conns) as conn_cls,
            patch.object(time, "sleep") as sleep,
        ):
            result = gate.api("repos/BipoXDXD/GoblinShift/commits/main")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(conn_cls.call_count, 2)
        self.assertTrue(all(c.closed for c in conns))
        sleep.assert_called_once_with(1.0)

    def test_api_retries_connection_timeout_and_remote_disconnected_then_succeeds(self) -> None:
        for exc in (TimeoutError("timed out"), http.client.RemoteDisconnected("closed")):
            conns = [
                _FakeConnection(exc),
                _FakeConnection(_FakeResponse(200, b'{"sha": "abc"}')),
            ]
            with (
                self.subTest(exc=type(exc).__name__),
                patch.dict(os.environ, {"GH_TOKEN": self.FAKE_GH_CREDENTIAL}, clear=True),
                patch.object(http.client, "HTTPSConnection", side_effect=conns) as conn_cls,
                patch.object(time, "sleep") as sleep,
            ):
                result = gate.api("repos/BipoXDXD/GoblinShift/commits/main")
            self.assertEqual(result, {"sha": "abc"})
            self.assertEqual(conn_cls.call_count, 2)
            self.assertTrue(all(c.closed for c in conns))
            sleep.assert_called_once_with(1.0)

    def test_api_respects_capped_retry_after_and_falls_back_when_invalid_on_429(self) -> None:
        capped_conns = [
            _FakeConnection(_FakeResponse(429, b"rate limited", {"Retry-After": "999"})),
            _FakeConnection(_FakeResponse(200, b'{"ok": 1}')),
        ]
        with (
            patch.dict(os.environ, {"GH_TOKEN": self.FAKE_GH_CREDENTIAL}, clear=True),
            patch.object(http.client, "HTTPSConnection", side_effect=capped_conns),
            patch.object(time, "sleep") as sleep,
        ):
            result = gate.api("repos/BipoXDXD/GoblinShift/commits/main")
        self.assertEqual(result, {"ok": 1})
        self.assertEqual(sleep.call_count, 1)
        self.assertLessEqual(sleep.call_args.args[0], 10.0)
        self.assertEqual(sleep.call_args.args[0], 10.0)

        fallback_conns = [
            _FakeConnection(_FakeResponse(429, b"rate limited", {"Retry-After": "invalid"})),
            _FakeConnection(_FakeResponse(200, b'{"ok": 2}')),
        ]
        with (
            patch.dict(os.environ, {"GH_TOKEN": self.FAKE_GH_CREDENTIAL}, clear=True),
            patch.object(http.client, "HTTPSConnection", side_effect=fallback_conns),
            patch.object(time, "sleep") as sleep,
        ):
            result = gate.api("repos/BipoXDXD/GoblinShift/commits/main")
        self.assertEqual(result, {"ok": 2})
        sleep.assert_called_once_with(1.0)

    def test_api_raises_after_max_attempts_on_persistent_502_without_token_leak(self) -> None:
        conns = [
            _FakeConnection(_FakeResponse(502, b"bad gateway")),
            _FakeConnection(_FakeResponse(502, b"bad gateway")),
            _FakeConnection(_FakeResponse(502, b"bad gateway")),
        ]
        with (
            patch.dict(os.environ, {"GH_TOKEN": self.FAKE_GH_CREDENTIAL}, clear=True),
            patch.object(http.client, "HTTPSConnection", side_effect=conns) as conn_cls,
            patch.object(time, "sleep") as sleep,
            self.assertRaises(ValueError) as ctx,
        ):
            gate.api("repos/BipoXDXD/GoblinShift/commits/main")
        self.assertIn("502", str(ctx.exception))
        self.assertNotIn(self.FAKE_GH_CREDENTIAL, str(ctx.exception))
        self.assertEqual(conn_cls.call_count, 3)
        self.assertTrue(all(c.closed for c in conns))
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1.0, 2.0])

    def test_api_does_not_retry_non_transient_4xx(self) -> None:
        for status in (403, 404):
            conns = [_FakeConnection(_FakeResponse(status, b"nope"))]
            with (
                self.subTest(status=status),
                patch.dict(os.environ, {"GH_TOKEN": self.FAKE_GH_CREDENTIAL}, clear=True),
                patch.object(http.client, "HTTPSConnection", side_effect=conns) as conn_cls,
                patch.object(time, "sleep") as sleep,
                self.assertRaises(ValueError) as ctx,
            ):
                gate.api("repos/BipoXDXD/GoblinShift/commits/main")
            self.assertIn(str(status), str(ctx.exception))
            self.assertEqual(conn_cls.call_count, 1)
            self.assertTrue(conns[0].closed)
            sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
