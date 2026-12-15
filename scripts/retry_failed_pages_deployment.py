"""최신 Pages 실행의 배포 단계 실패만 한 번 재시도하며 데이터·커밋은 변경하지 않습니다."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path


PAGES_WORKFLOW = "pages build and deployment"
PAGES_PATH = "dynamic/pages/pages-build-deployment"
POLL_LIMIT = 19
POLL_SECONDS = 10


class GitHubActionsClient:
    """워크플로 전용 토큰으로 GitHub API를 호출하며 실패한 POST를 반복하지 않습니다."""

    def __init__(self, token: str):
        if not token:
            raise ValueError("GitHub Actions 토큰이 없습니다.")
        self.token = token

    def request(self, method: str, path: str) -> dict:
        request = urllib.request.Request(
            "https://api.github.com" + path,
            data=b"{}" if method == "POST" else None,
            method=method,
            headers={"Authorization": f"Bearer {self.token}",
                     "Accept": "application/vnd.github+json", "Content-Type": "application/json",
                     "X-GitHub-Api-Version": "2022-11-28"},
        )
        # 조회만 일시 오류에 한 번 더 시도합니다. 재배포 요청은 응답이 끊겨도 반복하지 않습니다.
        for attempt in range(2):
            try:
                with urllib.request.urlopen(request, timeout=15) as response:
                    payload = response.read(2_000_001)
                if len(payload) > 2_000_000:
                    raise ValueError("GitHub API 응답 크기 제한 초과")
                return json.loads(payload) if payload else {}
            except urllib.error.HTTPError as error:
                if method != "GET" or attempt or error.code not in {500, 502, 503, 504}:
                    raise RuntimeError(f"GitHub API {method} 실패: HTTP {error.code}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if method != "GET" or attempt:
                    raise RuntimeError(f"GitHub API {method} 연결 실패") from None
            time.sleep(3)


def is_pages_run(run: dict, repository: str, sha: str) -> bool:
    """같은 커밋의 다른 작업과 외부 저장소의 실행을 제외합니다."""
    return (
        type(run.get("id")) is int
        and run.get("name") == PAGES_WORKFLOW
        and run.get("path") == PAGES_PATH
        and run.get("event") == "dynamic"
        and run.get("head_branch") == "main"
        and (run.get("head_repository") or {}).get("full_name") == repository
        and run.get("head_sha") == sha
        and bool(re.fullmatch(r"[a-f0-9]{40}", str(sha)))
        and type(run.get("workflow_id")) is int
    )


def eligible_run(run: dict, repository: str, run_id: int) -> bool:
    """처음 실패한 Pages 실행만 복구 대상으로 허용합니다."""
    return (is_pages_run(run, repository, run.get("head_sha", ""))
            and run["id"] == run_id and run.get("status") == "completed"
            and run.get("conclusion") == "failure" and run.get("run_attempt") == 1)


def pages_runs(client, repository: str, sha: str) -> list[dict]:
    """저장소의 실행 목록에서 현재 커밋에 해당하는 Pages만 찾습니다."""
    data = client.request("GET", f"/repos/{repository}/actions/runs?head_sha={sha}&per_page=100")
    runs = data["workflow_runs"]
    if len(runs) >= 100 or data.get("total_count", len(runs)) > len(runs):
        raise RuntimeError("실행 목록이 잘려 배포 상태를 확인할 수 없습니다.")
    return [run for run in runs if is_pages_run(run, repository, sha)]


def watch_push(event: dict, repository: str, client, *, sleep=time.sleep) -> str:
    """정기 갱신의 push 직후부터 동적 Pages 실행의 등록과 완료를 기다립니다."""
    sha = event.get("after", "")
    if (event.get("ref") != "refs/heads/main" or event.get("deleted")
            or (event.get("repository") or {}).get("full_name") != repository
            or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
            or not re.fullmatch(r"[a-f0-9]{40}", str(sha))):
        return "확인 제외: 현재 저장소 main 게시가 아님"
    for attempt in range(POLL_LIMIT):
        if attempt:
            sleep(POLL_SECONDS)
        runs = pages_runs(client, repository, sha)
        if any(r.get("status") == "completed" and r.get("conclusion") == "success" for r in runs):
            return f"Pages 배포 성공 확인: {sha[:12]}"
        if client.request("GET", f"/repos/{repository}/git/ref/heads/main")["object"]["sha"] != sha:
            return "확인 종료: 더 최신 커밋 존재"
        if not runs or any(r.get("status") != "completed" for r in runs):
            continue
        if len(runs) != 1:
            return "재시도 제외: 같은 커밋에 여러 배포 기록 존재"
        return retry_failed_deployment({"workflow_run": runs[0]}, repository, client, sleep=sleep)
    raise TimeoutError(f"Pages 배포 완료 미확인: {sha[:12]} · 대기 중인 배포는 그대로 유지")


def retry_failed_deployment(event: dict, repository: str, client, *, sleep=time.sleep) -> str:
    """서버 오류 등에 의한 배포 실패를 최신 main에 한해 1회 재요청합니다."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("저장소 이름 형식 오류")
    announced = event.get("workflow_run") or {}
    run_id = announced.get("id")
    if type(run_id) is not int or not eligible_run(announced, repository, run_id):
        return "재시도 제외: 대상 Pages 최초 배포 실패가 아님"
    prefix = f"/repos/{repository}"
    run_path = f"{prefix}/actions/runs/{run_id}"
    run = client.request("GET", run_path)
    if not eligible_run(run, repository, run_id) or run["head_sha"] != announced["head_sha"]:
        return "재시도 제외: 실행 상태 또는 시도 횟수 변경"
    sha = run["head_sha"]
    ref_path = f"{prefix}/git/ref/heads/main"
    if client.request("GET", ref_path)["object"]["sha"] != sha:
        return "재시도 제외: 더 최신 커밋 존재"
    result = client.request("GET", run_path + "/jobs?filter=latest&per_page=100")
    jobs = result["jobs"]
    failed = [job for job in jobs if job.get("conclusion") == "failure"]
    if (len(jobs) >= 100 or result.get("total_count", len(jobs)) > len(jobs) or not failed
            or any(job.get("status") != "completed" or job.get("conclusion") not in {"success", "failure"} for job in jobs)
            or not any(job.get("name") == "build" and job.get("conclusion") == "success" for job in jobs)
            or any(job.get("name") != "deploy" for job in failed)
            or not all(any(step.get("name") == "Deploy to GitHub Pages" and step.get("conclusion") == "failure"
                           for step in job.get("steps", [])) for job in failed)):
        return "재시도 제외: 빌드 성공·Pages 배포 단계 실패 조건 불충족"
    # 짧은 서버 장애가 진정되기를 기다린 뒤 최신 커밋과 실제 실행 상태를 다시 확인합니다.
    sleep(45)
    run = client.request("GET", run_path)
    if not eligible_run(run, repository, run_id) or run["head_sha"] != sha:
        return "재시도 제외: 대기 중 실행 상태 변경"
    runs = pages_runs(client, repository, sha)
    if len(runs) != 1 or not eligible_run(runs[0], repository, run_id):
        return "재시도 제외: 단일 최초 실패 실행을 확인할 수 없음"
    if client.request("GET", ref_path)["object"]["sha"] != sha:
        return "재시도 제외: 대기 중 최신 커밋 변경"
    client.request("POST", run_path + "/rerun-failed-jobs")
    print(f"Pages 배포 재시도 요청 완료: run={run_id} · commit={sha[:12]}", flush=True)
    for _ in range(POLL_LIMIT - 1):
        sleep(POLL_SECONDS)
        current = client.request("GET", run_path)
        if current.get("id") != run_id or not is_pages_run(current, repository, sha):
            raise RuntimeError("재시도한 Pages 실행 정보 불일치")
        if current.get("run_attempt", 0) < 2 or current.get("status") != "completed":
            continue
        if current.get("conclusion") == "success":
            return f"Pages 재배포 성공 확인: run={run_id} · commit={sha[:12]}"
        raise RuntimeError(f"Pages 재배포 실패: run={run_id} · 추가 요청 중단")
    raise TimeoutError(f"Pages 재배포 완료 미확인: run={run_id} · 추가 요청 중단")


def main() -> None:
    handlers = {"push": watch_push, "workflow_run": retry_failed_deployment}
    handler = handlers.get(os.environ.get("GITHUB_EVENT_NAME"))
    if not handler:
        raise SystemExit("main push 또는 Pages 완료 이벤트에서만 실행할 수 있습니다.")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    result = handler(event, os.environ["GITHUB_REPOSITORY"],
                     GitHubActionsClient(os.environ.get("GITHUB_TOKEN", "")))
    print(result)


if __name__ == "__main__":
    main()
