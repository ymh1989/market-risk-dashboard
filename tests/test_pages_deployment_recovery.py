"""배포 재시도가 진행 중 작업·최신 데이터·재시도 한도를 침해하지 않는지 검증합니다."""

import copy
import io
import urllib.error
from pathlib import Path

import pytest
import yaml

from scripts import retry_failed_pages_deployment as recovery
from scripts.retry_failed_pages_deployment import retry_failed_deployment, watch_push


REPO = "owner/dashboard"
SHA = "a" * 40
PUSH = {"ref": "refs/heads/main", "repository": {"full_name": REPO}, "after": SHA}
RUN = {"id": 123, "workflow_id": 55, "name": "pages build and deployment",
       "path": "dynamic/pages/pages-build-deployment", "event": "dynamic", "head_branch": "main",
       "head_repository": {"full_name": REPO}, "status": "completed", "conclusion": "failure",
       "run_attempt": 1, "head_sha": SHA}
JOBS = [{"name": "build", "status": "completed", "conclusion": "success"},
        {"name": "report-build-status", "status": "completed", "conclusion": "success"},
        {"name": "deploy", "status": "completed", "conclusion": "failure", "steps": [
            {"name": "Deploy to GitHub Pages", "conclusion": "failure"}]}]


class FakeGitHub:
    def __init__(self):
        self.run = copy.deepcopy(RUN)
        self.jobs = copy.deepcopy(JOBS)
        self.sha = SHA
        self.runs = [copy.deepcopy(RUN)]
        self.calls = []
        self.retry_result = {**RUN, "run_attempt": 2, "conclusion": "success"}

    def request(self, method, path):
        self.calls.append((method, path))
        if method == "POST":
            assert path == f"/repos/{REPO}/actions/runs/123/rerun-failed-jobs"
            self.run = self.retry_result
            return {}
        if path.endswith("/actions/runs/123"):
            return copy.deepcopy(self.run)
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": self.sha}}
        if "/jobs?" in path:
            return {"jobs": copy.deepcopy(self.jobs)}
        if path == f"/repos/{REPO}/actions/runs?head_sha={SHA}&per_page=100":
            return {"workflow_runs": copy.deepcopy(self.runs)}
        pytest.fail(f"예상하지 않은 API 호출: {method} {path}")


def run(client, *, sleep=lambda seconds: None, event=None):
    return retry_failed_deployment(event or {"workflow_run": copy.deepcopy(RUN)}, REPO, client, sleep=sleep)


def test_only_failed_deploy_is_retried_once_after_cooldown():
    client = FakeGitHub()
    waits = []
    assert "재배포 성공 확인" in run(client, sleep=waits.append)
    assert waits == [45, 10]
    assert [call for call in client.calls if call[0] == "POST"] == [
        ("POST", f"/repos/{REPO}/actions/runs/123/rerun-failed-jobs")]


@pytest.mark.parametrize("field,value", [
    ("run_attempt", 2), ("status", "in_progress"), ("conclusion", "success"),
    ("conclusion", "cancelled"), ("head_branch", "feature"), ("event", "pull_request"),
    ("head_repository", {"full_name": "stranger/dashboard"}), ("name", "other"),
    ("path", ".github/workflows/untrusted.yml"), ("head_sha", "invalid"),
])
def test_ineligible_events_never_contact_api(field, value):
    client = FakeGitHub()
    event = {"workflow_run": {**RUN, field: value}}
    assert "제외" in run(client, event=event)
    assert client.calls == []


@pytest.mark.parametrize("kind", ["build-failure", "setup-failure", "other-failure", "running", "truncated", "cancelled"])
def test_non_deployment_failures_are_not_retried(kind):
    client = FakeGitHub()
    if kind == "build-failure":
        client.jobs[0]["conclusion"] = "failure"
    elif kind == "setup-failure":
        client.jobs[2]["steps"][0]["name"] = "Set up job"
    elif kind == "other-failure":
        client.jobs[1]["conclusion"] = "failure"
    elif kind == "running":
        client.jobs[2]["status"] = "in_progress"
    elif kind == "cancelled":
        client.jobs[1]["conclusion"] = "cancelled"
    else:
        client.jobs *= 34
    assert "제외" in run(client)
    assert not any(method == "POST" for method, _ in client.calls)


@pytest.mark.parametrize("kind", ["new-head", "manual-retry", "success", "running", "another-running", "another-success"])
def test_state_is_rechecked_after_cooldown(kind):
    client = FakeGitHub()
    def changed(seconds):
        if kind == "new-head":
            client.sha = "b" * 40
        elif kind == "manual-retry":
            client.run["run_attempt"] = 2
        elif kind == "success":
            client.run["conclusion"] = "success"
        elif kind == "running":
            client.run["status"] = "queued"
        else:
            client.runs.append({**RUN, "id": 124, "status": "in_progress" if kind == "another-running" else "completed",
                                "conclusion": None if kind == "another-running" else "success"})
    assert "제외" in run(client, sleep=changed)
    assert not any(method == "POST" for method, _ in client.calls)


def test_obsolete_commit_is_skipped_without_waiting():
    client = FakeGitHub()
    client.sha = "b" * 40
    assert "최신 커밋" in run(client, sleep=lambda _: pytest.fail("오래된 게시본 재시도 금지"))


def test_api_errors_are_not_retried_implicitly():
    client = FakeGitHub()
    original = client.request
    def uncertain(method, path):
        result = original(method, path)
        if method == "POST":
            raise TimeoutError("결과 불명확")
        return result
    client.request = uncertain
    with pytest.raises(TimeoutError):
        run(client)
    assert sum(method == "POST" for method, _ in client.calls) == 1


def test_push_waits_for_its_pages_run_and_ignores_itself():
    client = FakeGitHub()
    client.runs = [{**RUN, "event": "push", "name": "Pages 배포 확인 및 복구"},
                   {**RUN, "head_sha": "b" * 40, "conclusion": "success"}]
    waits = []

    def advance(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            client.runs.append({**RUN, "status": "queued", "conclusion": None})
        else:
            client.runs[-1].update(status="completed", conclusion="success")

    assert "배포 성공" in watch_push(PUSH, REPO, client, sleep=advance)
    assert waits == [10, 10]
    assert all(method == "GET" for method, _ in client.calls)


@pytest.mark.parametrize("change", [
    {"ref": "refs/heads/test"}, {"ref": "refs/tags/main"}, {"after": "invalid"},
    {"deleted": True}, {"repository": {"full_name": "other/repo"}},
])
def test_wrong_push_excluded_before_api_calls(change):
    client = FakeGitHub()
    assert "제외" in watch_push({**PUSH, **change}, REPO, client)
    assert not client.calls


@pytest.mark.parametrize("kind", ["absent", "queued", "new-head", "two-failures", "already-retried", "build-failed"])
def test_push_cannot_replay_unconfirmed_or_ambiguous_deployments(kind):
    client = FakeGitHub()
    if kind == "absent":
        client.runs.clear()
    if kind == "queued":
        client.runs[0].update(status="in_progress", conclusion=None)
    if kind == "new-head":
        client.sha = "b" * 40
    if kind == "two-failures":
        client.runs.append({**RUN, "id": 124})
    if kind == "already-retried":
        client.runs[0]["run_attempt"] = 2
    if kind == "build-failed":
        client.jobs[0]["conclusion"] = "failure"
    waits = []
    if kind in {"absent", "queued"}:
        with pytest.raises(TimeoutError, match="완료 미확인"):
            watch_push(PUSH, REPO, client, sleep=waits.append)
        assert sum(waits) == 180
    else:
        watch_push(PUSH, REPO, client, sleep=waits.append)
        assert not waits
    assert all(method == "GET" for method, _ in client.calls)


@pytest.mark.parametrize("kind", ["success", "failure", "stale", "foreign"])
def test_push_checks_the_result_after_one_retry(kind):
    client = FakeGitHub()
    if kind == "failure":
        client.retry_result["conclusion"] = "failure"
    if kind == "stale":
        client.retry_result = RUN
    if kind == "foreign":
        client.retry_result["head_sha"] = "b" * 40
    waits = []
    if kind == "success":
        assert "재배포 성공" in watch_push(PUSH, REPO, client, sleep=waits.append)
    else:
        with pytest.raises((RuntimeError, TimeoutError), match="실패|미확인|불일치"):
            watch_push(PUSH, REPO, client, sleep=waits.append)
    assert waits[0] == 45
    assert sum(method == "POST" for method, _ in client.calls) == 1


@pytest.mark.parametrize("method,code", [("GET", 500), ("GET", 403), ("POST", 500)])
def test_only_safe_transient_lookups_retry(monkeypatch, method, code):
    calls = []

    def open_request(request, timeout):
        calls.append(request.method)
        if len(calls) == 1:
            raise urllib.error.HTTPError(request.full_url, code, "error", {}, None)
        return io.BytesIO(b'{"ok":true}')

    monkeypatch.setattr(recovery.urllib.request, "urlopen", open_request)
    monkeypatch.setattr(recovery.time, "sleep", lambda _: None)
    client = recovery.GitHubActionsClient("test")
    if method == "GET" and code == 500:
        assert client.request(method, "/test") == {"ok": True}
        assert calls == ["GET", "GET"]
    else:
        with pytest.raises(RuntimeError, match=f"HTTP {code}"):
            client.request(method, "/test")
        assert calls == [method]


def test_workflow_has_bounded_permissions_and_trusted_checkout():
    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load((root / ".github/workflows/retry-pages-deployment.yml").read_text())
    trigger = workflow.get("on", workflow.get(True))
    assert trigger == {"push": {"branches": ["main"]},
                       "workflow_run": {"workflows": ["pages build and deployment"], "types": ["completed"], "branches": ["main"]}}
    assert workflow["permissions"] == {"contents": "read", "actions": "write"}
    assert workflow["concurrency"]["cancel-in-progress"] is False
    job = workflow["jobs"]["retry-deploy"]
    assert "workflow_run.head_sha || github.sha" in workflow["concurrency"]["group"]
    assert job["timeout-minutes"] == 9
    assert "github.event_name == 'push'" in job["if"]
    assert "run_attempt == 1" in job["if"]
    assert "head_repository.full_name == github.repository" in job["if"]
    checkout, retry = job["steps"]
    assert checkout["with"] == {"ref": "main", "persist-credentials": False,
                                "sparse-checkout": "scripts/retry_failed_pages_deployment.py",
                                "sparse-checkout-cone-mode": False}
    assert retry["env"] == {"GITHUB_TOKEN": "${{ github.token }}"}
    assert retry["run"] == "python3 scripts/retry_failed_pages_deployment.py"
