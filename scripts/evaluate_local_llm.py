"""개인 검토 기록과 브리핑 로그를 읽기 전용으로 재생한다. 발송·모델 호출·승인 없음."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from html import unescape
import json
from pathlib import Path
import re
import sqlite3

from scripts.issue_claims import claims, verify_claims
from scripts.issue_evidence import normalize


def ratio(numerator, denominator):
    return round(100 * numerator / denominator, 2) if denominator else None


def review_report(path: Path, start: date, end: date) -> dict:
    """당시 검토한 기사만 사용한다. 현재 등록부로 과거 판단을 덮어쓰지 않는다."""
    window = (start.isoformat(), (end + timedelta(days=1)).isoformat())
    counts = Counter()
    versions = Counter()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        records = db.execute("SELECT summary,articles,decisions FROM discovery_runs "
                             "WHERE attempted_at>=? AND attempted_at<? AND status IN ('ok','partial')", window)
        for summary, articles, decisions in records:
            run = json.loads(summary)
            versions[run.get("promptVersion", "미기록")] += 1
            counts["articles"] += run.get("reviewedArticles", 0)
            lookup = {a["id"]: a for a in json.loads(articles)}
            for decision in json.loads(decisions):
                candidate = decision.get("candidate") or {}
                if not candidate:
                    continue
                counts["drafts"] += 1
                counts[decision["status"]] += 1
                ids = decision.get("reviewedArticleIds", candidate.get("articleIds"))
                if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i in lookup for i in ids):
                    counts["missing"] += 1
                    continue
                evidence = [lookup[i] for i in ids]
                fields = [candidate.get("rationale")]
                if decision.get("action") == "new":
                    fields.append(candidate.get("title"))
                if not all(isinstance(text, str) for text in fields):
                    counts["missing"] += 1
                    continue
                try:
                    numeric = any(list(claims(text)) or re.search(r"\d+\S*연속", text) for text in fields)
                    for text in fields:
                        verify_claims(text, evidence)
                except ValueError:
                    numeric = True
                    counts["blocked"] += 1
                    counts["blocked_proposed"] += int(decision["status"] == "proposed")
                counts["numeric"] += int(numeric)
        statuses = dict(db.execute("SELECT status,count(*) FROM proposals WHERE created_at>=? AND created_at<? "
                                   "GROUP BY status", window))
    approved, rejected = statuses.get("approved", 0), statuses.get("rejected", 0)
    return {"탐색 버전별 회차": dict(versions), "검토 기사(회차 합산)": counts["articles"],
            "후보": counts["drafts"], "근거 재생 불가": counts["missing"],
            "수치 포함 후보": counts["numeric"], "수치 근거 미충족": counts["blocked"],
            "수치 근거 미충족률(%)": ratio(counts["blocked"], counts["numeric"]),
            "실제 상정": counts["proposed"], "상정 중 수치 재검증 제외": counts["blocked_proposed"],
            "검증된 후속 보도 연결": counts["followup"], "개인 승인": approved, "개인 반려": rejected,
            "결정 건 중 승인율(%)": ratio(approved, approved + rejected)}


def news_report(root: Path, start: date, end: date) -> dict:
    """준비본과 실제 발송 완료 로그를 가까운 선행 예약 시각에 한 번만 대응시킨다."""
    counts = Counter()
    targets = {}
    for path in sorted((root / "data/news-digest-prepared").glob("????-??-??-????.json")):
        target = datetime.strptime(path.stem, "%Y-%m-%d-%H%M")
        if not start <= target.date() <= end or target > datetime.now():
            continue
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            counts["unreadable"] += 1
            continue
        targets[target] = None
        commentary = item.get("marketCommentary") or {}
        counts["fallback"] += int(commentary.get("mode") == "fallback")
        counts["ready"] += int(commentary.get("status") == "ready")
        titles = []
        for key in ("domestic", "english"):
            for line in (item.get(key) or {}).get("message", "").splitlines():
                if line.startswith("• "):
                    titles.append(normalize(unescape(re.sub("<[^>]+>", "", line))))
        counts["titles"] += len(titles)
        counts["duplicate"] += len(titles) - len(set(titles))
    for filename in ("news-digest.log", "news-digest-prepare.log"):
        with (root / "logs" / filename).open(encoding="utf-8", errors="replace") as log:
            for line in log:
                if not start.isoformat() <= line.lstrip("[")[:10] <= end.isoformat():
                    continue
                sent = re.match(r"^\[(.{19}) KST\] Sent \d+ articles", line)
                if sent:
                    when = datetime.fromisoformat(sent[1])
                    match = max((t for t in targets if timedelta(0) <= when-t < timedelta(hours=1)), default=None)
                    if match and targets[match] is None:
                        targets[match] = (when - match).total_seconds()
                if " news_relevance {" in line:
                    try:
                        row = json.loads(line.split(" news_relevance ", 1)[1])
                    except ValueError:
                        continue
                    counts["filtered"] += int(row.get("delivery_selected", False))
                    counts["attempts"] += 1
                    counts["translation"] += int(row.get("failure_kind") == "translation_quality")
    confirmed = [delay for delay in targets.values() if delay is not None]
    early = sum(delay <= 120 for delay in confirmed)
    return {"예약 파일": len(targets), "파일 오류": counts["unreadable"], "발송 확인": len(confirmed),
            "2분 이내 완료": early, "준비 기록 대비 정시율(%)": ratio(early, len(targets)),
            "2분 초과": len(confirmed)-early, "1시간 내 발송 미확인": len(targets)-len(confirmed),
            "코멘트 준비": counts["ready"], "규칙 대체": counts["fallback"],
            "분류 로그": counts["attempts"], "선별 비율(%)": ratio(counts["filtered"], counts["attempts"]),
            "번역 실패 기록": counts["translation"], "준비본 내 동일 제목 중복률(%)": ratio(counts["duplicate"], counts["titles"])}


def compare_cases(path: Path) -> dict:
    """같은 사례에 대한 사람의 판정과 두 버전의 선택 결과를 비교한다."""
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not cases or len({row["id"] for row in cases}) != len(cases):
        raise ValueError("사례가 없거나 중복 ID가 있습니다.")
    for row in cases:
        if not all(isinstance(row.get(k), bool) for k in ("relevant", "major", "baseline", "candidate")):
            raise ValueError("모든 사례에 정답과 두 버전의 판정이 필요합니다.")
        if row["major"] and not row["relevant"]:
            raise ValueError("주요 사건의 관련성 정답을 확인하세요.")
    result = {"동일 평가 사례": len(cases), "주요 사건": sum(r["major"] for r in cases)}
    for key in ("baseline", "candidate"):
        picked = [row for row in cases if row[key]]
        result[key] = {"관련 뉴스 정밀도(%)": ratio(sum(r["relevant"] for r in picked), len(picked)),
                       "주요 사건 재현율(%)": ratio(sum(r["major"] for r in picked), result["주요 사건"])}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--news-root", type=Path, required=True)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, default=date.today())
    parser.add_argument("--cases", type=Path, help="사람이 검토한 동일 사례 JSONL")
    args = parser.parse_args()
    if args.start > args.end:
        parser.error("시작일이 종료일보다 늦습니다.")
    result = {"기간": f"{args.start} ~ {args.end}", "개인 검토": review_report(args.db, args.start, args.end),
              "뉴스": news_report(args.news_root, args.start, args.end),
              "정답 대조": compare_cases(args.cases) if args.cases else "미측정 · 정답 사례 없음"}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
