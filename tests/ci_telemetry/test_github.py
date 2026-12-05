import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest

from goblinshift.entrypoints.ci_telemetry.github import (
    MAX_BODY,
    ROOT,
    GitHubClient,
    GitHubError,
    HttpReply,
    decode_metadata,
)
from goblinshift.entrypoints.ci_telemetry.model import REPOSITORY_ID, CiError

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def raw_run(**changes: object) -> dict[str, object]:
    return {
        "repository": {"id": REPOSITORY_ID},
        "head_repository": {"id": REPOSITORY_ID},
        "head_branch": "main",
        "event": "push",
        "path": ".github/workflows/ci.yml",
        "workflow_id": 22,
        "status": "completed",
        "run_attempt": 1,
        "id": 11,
        "head_sha": "a" * 40,
        "conclusion": "success",
        "run_started_at": "2026-12-04T00:00:00Z",
        "created_at": "2026-12-04T00:00:00Z",
        **changes,
    }


def client_for(payload: object, *, status: int = 200, link: str = "") -> GitHubClient:
    def transport(_path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        return HttpReply(status, {"link": link}, json.dumps(payload).encode())

    return GitHubClient(lambda: True, transport=transport, workflow_id=22)


@pytest.mark.parametrize(
    "changes",
    [
        {"head_repository": {"id": 1}},
        {"repository": {"id": 1}},
        {"event": "pull_request"},
        {"head_branch": "other"},
        {"workflow_id": 23},
        {"head_sha": "wrong"},
        {"run_attempt": True},
        {"id": 12},
        {"path": ".github/workflows/other.yml"},
    ],
)
def test_attempt_trust_boundary(changes: dict[str, object]) -> None:
    with pytest.raises(CiError):
        client_for(raw_run(**changes)).attempt(11, 1)


def test_runs_page_uses_local_path_not_link_destination() -> None:
    seen: list[str] = []

    def transport(path: str, headers: Mapping[str, str], timeout: float) -> HttpReply:
        seen.append(path)
        assert headers["X-GitHub-Api-Version"] == "2026-03-10"
        assert timeout == 5
        return HttpReply(
            200,
            {"link": '<https://evil.invalid/token>; rel="next"'},
            json.dumps({"total_count": 1, "workflow_runs": [raw_run()]}).encode(),
        )

    client = GitHubClient(lambda: True, transport=transport, workflow_id=22)
    result = client.runs_page(NOW - timedelta(days=1), NOW, 1)
    assert result.has_next and result.items[0].run_id == 11
    assert len(seen) == 1 and seen[0].startswith(ROOT + "/actions/runs?")
    assert "evil" not in seen[0]


@pytest.mark.parametrize(
    "body",
    [
        b"x" * (MAX_BODY + 1),
        b"[" * 33 + b"]" * 33,
        b'{"a":[' + b"0," * 50001 + b"0]}",
        b'{"a":NaN}',
        b'{"a":1,"a":2}',
        b"invalid",
    ],
)
def test_decoder_bounds(body: bytes) -> None:
    with pytest.raises(CiError):
        decode_metadata(body)


def test_string_punctuation_is_not_structure() -> None:
    assert decode_metadata(json.dumps({"safe": '{[,:]}\\"' * 10000}).encode())["safe"]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le", "utf-16-be"])
@pytest.mark.parametrize("limit", ["depth", "tokens"])
def test_decoder_encoding_cannot_bypass_structure_limits(encoding: str, limit: str) -> None:
    nested: object = 0
    for _ in range(40):
        nested = [nested]
    payload = {"prefix": '"', "items": nested if limit == "depth" else [0] * 60000}
    body = json.dumps(payload).encode(encoding)
    assert len(body) < MAX_BODY
    reason = "json_structure_limit" if encoding == "utf-8" else "invalid_json"
    with pytest.raises(CiError, match=reason):
        decode_metadata(body)


def test_decoder_accepts_valid_utf8_with_string_punctuation() -> None:
    payload = {"safe": 'ação: {[,:]}\\"' * 10000}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    assert decode_metadata(body) == payload


@pytest.mark.parametrize("body", [b'{"value":"\xff"}', b'{"value":"\xc3("}'])
def test_decoder_rejects_invalid_utf8(body: bytes) -> None:
    with pytest.raises(CiError, match="invalid_json"):
        decode_metadata(body)


def test_redirect_is_not_followed_and_error_body_not_retained() -> None:
    with pytest.raises(GitHubError) as error:
        client_for({"secret": "CANARY"}, status=302).attempt(11, 1)
    assert error.value.reply is not None and error.value.reply.body == b""
    assert "CANARY" not in str(error.value)


def test_requests_are_reserved_before_transport() -> None:
    def transport(_path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        pytest.fail("transport must not run without budget")

    with pytest.raises(GitHubError, match="request_budget"):
        GitHubClient(lambda: False, transport=transport).request(ROOT)


def test_page_caps_and_free_paths_are_rejected() -> None:
    client = client_for({})
    with pytest.raises(CiError):
        client.runs_page(NOW, NOW, 11)
    with pytest.raises(CiError):
        client.jobs_page(11, 1, 3)
    with pytest.raises(CiError):
        client.request("https://evil.invalid/")


def test_job_payload_drops_unneeded_remote_fields() -> None:
    result = client_for({"total_count": 1, "jobs": [{"id": 3, "steps": ["CANARY"]}]}).jobs_page(
        11, 1, 1
    )
    assert result.items == ({"id": 3},)


@pytest.mark.parametrize(
    "changes",
    [
        {"id": 1},
        {"private": True},
        {"visibility": "private"},
        {"default_branch": "other"},
    ],
)
def test_daily_validation_rejects_source_changes(changes: dict[str, object]) -> None:
    repo = {
        "id": REPOSITORY_ID,
        "private": False,
        "visibility": "public",
        "default_branch": "main",
        **changes,
    }
    with pytest.raises(CiError, match="source_changed"):
        client_for(repo).validate_source()


def test_daily_validation_pins_workflow_id() -> None:
    calls: list[str] = []

    def transport(path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        calls.append(path)
        payload: object = (
            {
                "id": REPOSITORY_ID,
                "private": False,
                "visibility": "public",
                "default_branch": "main",
            }
            if path == ROOT
            else {"id": 22, "path": ".github/workflows/ci.yml"}
        )
        return HttpReply(200, {}, json.dumps(payload).encode())

    client = GitHubClient(lambda: True, transport=transport)
    assert client.validate_source() == 22
    assert calls == [ROOT, ROOT + "/actions/workflows/ci.yml"]


def test_changed_page_does_not_claim_completion() -> None:
    with pytest.raises(CiError, match="page_changed"):
        client_for({"total_count": 1, "workflow_runs": []}).runs_page(NOW, NOW, 1)


def test_exact_full_page_without_next_link_is_complete() -> None:
    result = client_for({"total_count": 100, "jobs": [{"id": n} for n in range(100)]}).jobs_page(
        11, 1, 1
    )
    assert not result.has_next
