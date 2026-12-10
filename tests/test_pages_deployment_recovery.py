"""배포 재시도가 진행 중 작업·최신 데이터·재시도 한도를 침해하지 않는지 검증합니다."""

import copy
from pathlib import Path

import pytest
import yaml

from scripts.retry_failed_pages_deployment import retry_failed_deployment


REPO = "owner/dashboard"
SHA = "a" * 40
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

    def request(self, method, path):
        self.calls.append((method, path))
        if method == "POST":
            assert path == f"/repos/{REPO}/actions/runs/123/rerun-failed-jobs"
            return {}
        if path.endswith("/actions/runs/123"):
            return copy.deepcopy(self.run)
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": self.sha}}
        if "/jobs?" in path:
            return {"jobs": copy.deepcopy(self.jobs)}
        if "/workflows/55/runs?" in path:
            return {"workflow_runs": copy.deepcopy(self.runs)}
        pytest.fail(f"예상하지 않은 API 호출: {method} {path}")


def run(client, *, sleep=lambda seconds: None, event=None):
    return retry_failed_deployment(event or {"workflow_run": copy.deepcopy(RUN)}, REPO, client, sleep=sleep)


def test_only_failed_deploy_is_retried_once_after_cooldown():
    client = FakeGitHub()
    waits = []
    assert "요청 완료" in run(client, sleep=waits.append)
    assert waits == [45]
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


@pytest.mark.parametrize("kind", ["build-failure", "setup-failure", "other-failure", "running", "truncated"])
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


def test_workflow_has_bounded_permissions_and_trusted_checkout():
    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load((root / ".github/workflows/retry-pages-deployment.yml").read_text())
    trigger = workflow.get("on", workflow.get(True))
    assert trigger == {"workflow_run": {"workflows": ["pages build and deployment"], "types": ["completed"], "branches": ["main"]}}
    assert workflow["permissions"] == {"contents": "read", "actions": "write"}
    assert workflow["concurrency"]["cancel-in-progress"] is False
    job = workflow["jobs"]["retry-deploy"]
    assert job["timeout-minutes"] == 5
    assert "run_attempt == 1" in job["if"]
    assert "head_repository.full_name == github.repository" in job["if"]
    checkout, retry = job["steps"]
    assert checkout["with"] == {"ref": "main", "persist-credentials": False}
    assert retry["env"] == {"GITHUB_TOKEN": "${{ github.token }}"}
    assert retry["run"] == "python3 scripts/retry_failed_pages_deployment.py"
