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
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = response.read(2_000_001)
            if len(payload) > 2_000_000:
                raise ValueError("GitHub API 응답 크기 제한 초과")
            return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"GitHub API {method} 실패: HTTP {error.code}") from None


def eligible_run(run: dict, repository: str, run_id: int) -> bool:
    """외부 저장소·다른 브랜치·진행 중·이미 재시도한 실행을 제외합니다."""
    return (
        run.get("id") == run_id
        and run.get("name") == PAGES_WORKFLOW
        and run.get("path") == PAGES_PATH
        and run.get("event") == "dynamic"
        and run.get("head_branch") == "main"
        and (run.get("head_repository") or {}).get("full_name") == repository
        and run.get("status") == "completed" and run.get("conclusion") == "failure"
        and run.get("run_attempt") == 1
        and bool(re.fullmatch(r"[a-f0-9]{40}", str(run.get("head_sha", ""))))
        and type(run.get("workflow_id")) is int
    )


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
    if not eligible_run(run, repository, run_id):
        return "재시도 제외: 실행 상태 또는 시도 횟수 변경"
    sha = run["head_sha"]
    ref_path = f"{prefix}/git/ref/heads/main"
    if client.request("GET", ref_path)["object"]["sha"] != sha:
        return "재시도 제외: 더 최신 커밋 존재"
    jobs = client.request("GET", run_path + "/jobs?filter=latest&per_page=100")["jobs"]
    failed = [job for job in jobs if job.get("conclusion") == "failure"]
    if (len(jobs) >= 100 or not failed or any(job.get("status") != "completed" for job in jobs)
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
    runs = client.request("GET", f"{prefix}/actions/workflows/{run['workflow_id']}/runs?head_sha={sha}&per_page=100")["workflow_runs"]
    if len(runs) >= 100 or any(
        item.get("id") != run_id and (item.get("status") != "completed" or item.get("conclusion") == "success")
        for item in runs
    ):
        return "재시도 제외: 다른 배포가 진행 중이거나 완료됨"
    if client.request("GET", ref_path)["object"]["sha"] != sha:
        return "재시도 제외: 대기 중 최신 커밋 변경"
    client.request("POST", run_path + "/rerun-failed-jobs")
    return f"실패한 Pages 배포 재시도 요청 완료: run={run_id} · commit={sha[:12]} · 추가 1회 한도"


def main() -> None:
    if os.environ.get("GITHUB_EVENT_NAME") != "workflow_run":
        raise SystemExit("workflow_run 완료 이벤트에서만 실행할 수 있습니다.")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    result = retry_failed_deployment(event, os.environ["GITHUB_REPOSITORY"],
                                     GitHubActionsClient(os.environ.get("GITHUB_TOKEN", "")))
    print(result)


if __name__ == "__main__":
    main()
