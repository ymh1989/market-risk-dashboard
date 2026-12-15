"""평가 도중 운영 DB·승인·발송 상태가 바뀌지 않는지 확인한다."""

from datetime import date
import json

import pytest

from scripts.evaluate_local_llm import compare_cases, news_report, review_report
from test_issue_review import NOW, store


def test_replay_uses_only_checked_titles_without_mutating_store(store):
    before = store.public_snapshot()
    articles = [{"id": "a", "title": "외국인 올해 237조원 순매도"},
                {"id": "b", "title": "외국인 5일 237조원 순매도"}]
    candidate = {"title": "외국인 5일 237조원 순매도", "articleIds": ["b"], "rationale": "거래 부담"}
    store.record_discovery({"attemptedAt": NOW.isoformat(), "slot": "test", "status": "ok"}, articles,
                           [{"action": "new", "candidate": candidate, "status": "proposed", "reviewedArticleIds": ["a"]}], NOW)
    result = review_report(store.path, NOW.date(), NOW.date())
    assert result["상정 중 수치 재검증 제외"] == 1
    assert result["결정 건 중 승인율(%)"] is None
    assert store.public_snapshot() == before


def test_delivery_does_not_double_count_or_silently_ignore_missing_runs(tmp_path):
    prepared = tmp_path / "data/news-digest-prepared"
    prepared.mkdir(parents=True)
    for stamp in ("0830", "1230", "1610"):
        (prepared / f"2026-12-01-{stamp}.json").write_text(json.dumps(
            {"domestic": {"message": "• 같은 기사\n• 같은 기사"}}), encoding="utf-8")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "news-digest-prepare.log").write_text("")
    (logs / "news-digest.log").write_text("".join(
        f"[2026-12-01 {stamp} KST] Sent 3 articles\n" for stamp in ("08:30:12", "08:31:01", "12:42:07")))
    result = news_report(tmp_path, date(2026, 12, 1), date(2026, 12, 1))
    assert result["발송 확인"] == 2 and result["2분 이내 완료"] == 1
    assert result["1시간 내 발송 미확인"] == 1 and result["준비본 내 동일 제목 중복률(%)"] == 50


def test_human_labels_required_for_model_comparison(tmp_path):
    path = tmp_path / "cases.jsonl"
    row = {"id": "a", "relevant": True, "major": True, "baseline": False, "candidate": True}
    path.write_text(json.dumps(row))
    result = compare_cases(path)
    assert result["baseline"]["관련 뉴스 정밀도(%)"] is None
    assert result["candidate"]["주요 사건 재현율(%)"] == 100
    path.write_text(json.dumps(row) + "\n" + json.dumps(row))
    with pytest.raises(ValueError):
        compare_cases(path)
