from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import html
import json
from pathlib import Path
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from news_deduplication import (
    EventDeduper, RecentArticles, canonical_url, has_new_facts, comparable_earnings,
)
from news_delivery_history import DeliveryHistory, message_articles, without_recent
import send_risk_news_digest as digest
from llm_news_filter import OllamaNewsClassifier, RelevanceResult


KB_TITLES = [
    "KB증권, SKT와 금융 AI 협력…맞춤형 자산관리 지원 추진",
    "SK텔레콤, KB증권 품고 '실행형 AI' 판 키운다",
    "KB증권·SK텔레콤, 일상 속 맞춤형 AI 금융서비스 협력",
    "KB증권, SK텔레콤 '모두의 AI' 합류…금융 AI 서비스 협력",
    "AI 비서로 주식·자산관리까지…KB증권, SKT ‘모두의 AI’ 합류",
    "어려운 금융정보, AI로 쉽게…KB증권·SK텔레콤 '모두의 AI'로 맞손",
]


def news(title, index=0, topic="KB증권"):
    return digest.Article(topic, title, f"https://example.com/{index}", "Test", "https://example.com",
                          datetime(2026, 10, 29, 0, tzinfo=timezone.utc))


def message(rows):
    return "<b>리스크 뉴스 브리핑</b>\n2026-10-29 12:30 KST\n\n<b>[KB금융]</b>\n" + "\n".join(
        f'• <a href="{html.escape(row["url"], quote=True)}">{html.escape(row["title"])}</a>' for row in rows)


@pytest.fixture(autouse=True)
def isolated_history(monkeypatch, tmp_path):
    monkeypatch.setenv("NEWS_DIGEST_HISTORY_PATH", str(tmp_path / "delivery/history.sqlite3"))
    monkeypatch.setenv("NEWS_DIGEST_RECENT_HOURS", "24")


def test_history_is_scoped_expires_and_survives_token_rotation():
    store = DeliveryHistory()
    now = datetime(2026, 10, 29, 3, tzinfo=timezone.utc)
    row = {"title": "KB증권 금융 AI 협력", "url": "https://example.com/1?utm_source=x"}
    assert store.recent("123:old", "-1", now) == []
    assert not store.path.exists()
    store.record([row], "123:old", "-1", now - timedelta(hours=2))
    assert RecentArticles(store.recent("123:new", "-1", now)).contains({**row, "url": "https://example.com/1"})
    assert store.recent("123:old", "-2", now) == []
    assert store.recent("456:other", "-1", now) == []
    assert store.recent("123:old", "-1", now + timedelta(hours=23)) == []
    assert store.recent("123:old", "-1", now - timedelta(hours=3)) == []
    assert b"123:old" not in store.path.read_bytes()


def test_collection_history_only_contains_news_seen_by_all_recipients():
    store = DeliveryHistory()
    row = {"title": "KB증권 금융 AI 협력", "url": "https://example.com/1"}
    store.record([row], "123:t", "a")
    assert store.common_recent("123:t", ["a", "b"]) == []
    store.record([row], "123:t", "b")
    assert len(store.common_recent("123:t", ["a", "b"])) == 1


def test_url_tracking_is_removed_but_article_query_identity_is_kept():
    assert canonical_url("https://x.test/read?id=1&utm_source=a#top") == "https://x.test/read?id=1"
    assert canonical_url("https://x.test/read?id=1") != canonical_url("https://x.test/read?id=2")


def test_new_numbers_in_updated_url_are_not_suppressed():
    recent = RecentArticles([{"title": "KB증권 손실 100억원", "url": "https://example.com/live"}])
    assert not recent.contains({"title": "KB증권 손실 200억원으로 확대", "url": "https://example.com/live"})


def test_history_html_filter_preserves_escaping_and_removes_empty_sections():
    rows = [{"title": "KB & SK <AI> 협력", "url": "https://example.com/1?a=1&b=2"}]
    original = message(rows)
    assert message_articles(original)[0]["title"] == rows[0]["title"]
    assert without_recent(original, [])[0] == original
    filtered, count = without_recent(original, rows)
    assert count == 0
    assert "[KB금융]" not in filtered
    assert "중복을 제외한 새 금융뉴스" in filtered
    assert "2026-10-29 12:30 KST" in filtered


def test_unlinked_compacted_article_is_still_recorded():
    rows = message_articles("<b>[KB금융]</b>\n• KB증권 &amp; SK텔레콤 협력")
    assert rows == [{"title": "KB증권 & SK텔레콤 협력", "url": "", "line": 1}]


def test_unconfirmed_article_is_not_recorded_and_does_not_block_retry(monkeypatch):
    row = {"title": "KB증권 금융 AI 협력", "url": "https://example.com/1"}
    def fail(*args):
        raise TimeoutError("no acknowledgement")
    monkeypatch.setattr(digest, "send_telegram", fail)
    with pytest.raises(TimeoutError):
        digest.send_news_digest(message([row]), "123:t", "-1")
    assert DeliveryHistory().recent("123:t", "-1") == []
    monkeypatch.setattr(digest, "send_telegram", lambda *args: None)
    assert digest.send_news_digest(message([row]), "123:t", "-1") == 1


def test_prior_13_articles_from_47_are_removed_from_delivery():
    rows = [{"title": f"독립적인 금융 기사 {i}", "url": f"https://example.com/{i}"} for i in range(47)]
    filtered, count = without_recent(message(rows), rows[:13])
    assert count == 34
    assert len(message_articles(filtered)) == 34


def test_send_history_is_written_only_after_acknowledgement_per_chunk(monkeypatch):
    rows = [{"title": "첫 번째 회사채 발행", "url": "https://example.com/1"},
            {"title": "두 번째 회사채 발행", "url": "https://example.com/2"}]
    chunks = [message([row]) for row in rows]
    monkeypatch.setattr(digest, "split_message", lambda text: chunks)
    def send(chunk, *args):
        if chunk == chunks[1]:
            raise TimeoutError("Telegram unavailable")
    monkeypatch.setattr(digest, "send_telegram", send)
    with pytest.raises(TimeoutError):
        digest.send_news_digest(message(rows), "123:t", "-1")
    recorded = DeliveryHistory().recent("123:t", "-1")
    assert [row["title"] for row in recorded] == [rows[0]["title"]]


def test_prepared_message_is_rechecked_at_delivery_and_other_chat_still_receives_it(monkeypatch):
    row = {"title": "KB증권 금융 AI 협력", "url": "https://example.com/1"}
    original = message([row])
    calls = []
    monkeypatch.setattr(digest, "send_telegram", lambda text, token, chat: calls.append((text, chat)))
    assert digest.send_news_digest(original, "123:t", "-1") == 1
    assert digest.send_news_digest(original, "123:t", "-1") == 0
    assert digest.send_news_digest(original, "123:t", "-2") == 1
    assert "중복을 제외" in calls[1][0]
    assert digest.send_news_digest(original, "123:t", "-1", suppress_recent=False) == 1


def test_concurrent_deliveries_to_same_chat_are_serialized(monkeypatch):
    row = {"title": "KB증권 금융 AI 협력", "url": "https://example.com/1"}
    calls = []
    ready = threading.Barrier(2)
    def send(text, *args):
        time.sleep(0.02)
        calls.append(text)
    monkeypatch.setattr(digest, "send_telegram", send)
    def run():
        ready.wait(timeout=3)
        return digest.send_news_digest(message([row]), "123:t", "-1")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(run), pool.submit(run)
        assert sorted([first.result(timeout=3), second.result(timeout=3)]) == [0, 1]
    assert sum(len(message_articles(text)) for text in calls) == 1


def test_scheduled_dry_run_does_not_record_or_send(monkeypatch):
    target = datetime(2026, 10, 29, 12, 30, tzinfo=digest.KST)
    row = {"title": "KB증권 금융 AI 협력", "url": "https://example.com/1"}
    monkeypatch.setattr(digest, "load_env_file", lambda: None)
    monkeypatch.setattr(digest, "should_send_scheduled_now", lambda times: (True, target, "due"))
    monkeypatch.setattr(digest, "load_scheduled_digest", lambda target: {"domestic": {"message": message([row]), "articleCount": 1}})
    monkeypatch.setattr(digest, "should_build_market_commentary", lambda target: False)
    monkeypatch.setattr(digest, "send_news_digest", lambda *args, **kwargs: pytest.fail("dry-run sent news"))
    monkeypatch.setattr(digest.sys, "argv", ["digest", "--only-at-scheduled-kst", "--dry-run"])
    digest.main()
    assert not DeliveryHistory().path.exists()


@pytest.mark.parametrize("candidate,reference", [
    ("KB증권 손실 200억원", "KB증권 손실 100억원"),
    ("KB증권 불완전판매 배상 확정", "KB증권 불완전판매 논란"),
    ("KB증권 과징금 부과", "KB증권 금융사고"),
    ("미래에셋 산코증권 인수 완료", "미래에셋 산코증권 인수 검토"),
    ("[단독] KB증권 AI 금융 협력", "KB증권 AI 금융 협력"),
    ("회사채 신용등급 하향", "회사채 신용등급 상향"),
    ("신용등급 AA- 확정", "신용등급 AA+ 확정"),
    ("증권주 5%↑", "증권주 5%↓"),
    ("증권주 -5%", "증권주 +5%"),
])
def test_material_updates_are_protected_even_if_model_would_merge(candidate, reference):
    assert has_new_facts(candidate, reference)
    engine = EventDeduper(lambda pairs: [p["id"] for p in pairs])
    result = engine.select([news(candidate)], [{"title": reference, "url": "https://other.test/1"}])
    assert len(result) == 1


def test_same_event_keeps_fact_rich_representative():
    engine = EventDeduper(lambda pairs: [p["id"] for p in pairs])
    rows = [news("미래에셋, 일본 산코증권 인수", 1),
            news("미래에셋증권, 日 산코증권 100% 인수…1000억 투입", 2)]
    result = engine.select(rows)
    assert result == [rows[1]]


@pytest.mark.parametrize("titles", [
    ["KB증권, 3분기 누적 순익 1조740억원…전년比 113.8%↑",
     "KB증권, 3분기 누적 순익 1조원 돌파…전년比 114%↑"],
    ["KB증권, 3분기 순익 전년比 71.3% 증가…주식·ELS 호조",
     "KB증권, 3분기 순이익 2730억…전년 동기比 70% 증가"],
    ["KB증권, 3분기 누적 순익 1조740억원…전년比 113.8%↑",
     "KB증권, 3분기 누적 순이익 1조원 돌파…9개월 만에 연간 실적 넘어"],
    ["KB증권, 3분기 누적 순이익 첫 1조 돌파…전 분기 실적은 39% 감소",
     "KB증권, 누적 순익 1조 돌파…3분기는 39%↓"],
])
def test_earnings_variants_with_numbers_are_reviewed_not_automatically_kept(titles):
    pairs_seen = []
    def judge(pairs):
        pairs_seen.extend(pairs)
        return [p["id"] for p in pairs]
    rows = [news(title, i) for i, title in enumerate(titles)]
    assert comparable_earnings(*titles)
    assert len(EventDeduper(judge).select(rows)) == 1
    assert any(p.get("comparison") == "same_period_earnings" for p in pairs_seen)
    assert EventDeduper(lambda pairs: []).select(rows) == rows
    assert EventDeduper().select(rows) == rows


@pytest.mark.parametrize("candidate,reference", [
    ("KB증권, 3분기 누적 순익 1조 돌파…전분기 대비 39% 감소",
     "KB증권, 3분기 누적 순익 1조740억원…전년比 113.8%↑"),
    ("KB증권, 3분기 순익 1조원", "KB증권, 3분기 누적 순익 1조원"),
    ("KB증권, 3분기 순익 100억원 감소", "KB증권, 3분기 순익 100억원 증가"),
    ("KB증권, 2분기 순익 100억원", "KB증권, 3분기 순익 100억원"),
    ("KB증권, 2025년 3분기 순익 100억원", "KB증권, 2026년 3분기 순익 100억원"),
    ("KB증권, 3분기 순익 100억원", "KB증권, 3분기 영업익 100억원"),
    ("KB증권, 3분기 순익 100억원…법인세 효과 분석", "KB증권, 3분기 순익 100억원"),
    ("KB증권, 3분기 순익 100억원 정정 공시", "KB증권, 3분기 순익 100억원"),
    ("KB증권, 3분기 순익 200억원", "KB증권, 3분기 순익 100억원"),
    ("KB증권, 3분기 순익 1조원 돌파", "KB증권, 3분기 순익 2조원"),
    ("KB증권, 3분기 순익 1조원 돌파", "KB증권, 3분기 순익 1조7천억원"),
    ("KB증권, 3분기 순익 100억원", "KB증권, 3분기 순익 -100억원"),
    ("KB증권, 3분기 순익 전년比 20% 증가", "KB증권, 3분기 순익 전년比 10% 증가"),
    ("KB증권, 3분기 순익 전년比 4% 증가", "KB증권, 3분기 순익 전년比 2% 증가"),
    ("KB증권, 3분기 순익 전분기 대비 39% 감소", "KB증권, 3분기 순익 전년 대비 39% 감소"),
    ("KB금융, 3분기 순익 100억원", "KB증권, 3분기 순익 100억원"),
    ("대호특수강 30일 하루 공매도 금지", "폴라리스우노, 30일 공매도 거래 금지"),
])
def test_earnings_scope_updates_and_distinct_issuers_cannot_be_overridden(candidate, reference):
    rows = [news(candidate)]
    assert EventDeduper(lambda pairs: [p["id"] for p in pairs]).select(
        rows, [{"title": reference, "url": "https://reference.test"}]) == rows
    assert not digest.is_similar_title(digest.normalize_title_for_dedupe(candidate),
                                       digest.normalize_title_for_dedupe(reference))


def test_reserved_budget_allows_final_selected_articles_to_be_checked():
    calls = []
    def judge(pairs):
        calls.append(pairs)
        return []
    engine = EventDeduper(judge, max_calls=3)
    rows = [news(f"KB증권 SK텔레콤 AI 금융 협력 {chr(65+i)}", i) for i in range(15)]
    engine.select(rows, max_calls=2)
    assert len(calls) == 2
    assert engine.remaining_calls == 1
    engine.select(rows)
    assert len(calls) == 3


@pytest.mark.parametrize("titles", [
    ["KB증권, 3분기 순익 1조740억원", "KB증권, 3분기 순익 1조원 돌파"],
    ["KB증권, 3분기 순익 1조740억원", "KB증권, 3분기 순익 10,740억원"],
    ["KB증권, 3분기 순익 1.074조원", "KB증권, 3분기 순익 1조740억원"],
    ["KB증권, 3분기 순익 -1조740억원", "KB증권, 3분기 순익 -10,740억원"],
    ["KB증권, 3분기 순익 1조7천억원", "KB증권, 3분기 순익 17,000억원"],
    ["KB증권, 3분기 순익 1조2천5백억원", "KB증권, 3분기 순익 12,500억원"],
    ["KB증권, 3분기 순익 2026억원", "KB증권, 3분기 순익 2030억원"],
])
def test_composite_korean_amounts_and_threshold_headlines_can_be_compared(titles):
    rows = [news(title, i) for i, title in enumerate(titles)]
    assert len(EventDeduper(lambda pairs: [p["id"] for p in pairs]).select(rows)) == 1


def test_pair_budget_is_shared_across_candidates_not_spent_on_one_cluster():
    calls = []
    def judge(pairs):
        calls.append(pairs)
        return []
    rows = [news(f"KB증권 SK텔레콤 AI 금융 협력 {chr(0xac00+i)}", i) for i in range(15)]
    EventDeduper(judge, max_calls=1).select(rows)
    reviewed = {pair["candidate"]["title"] for pair in calls[0]}
    assert len(reviewed) == len(rows) - 1


def test_kb_aliases_and_reworded_same_event_are_offered_to_model():
    engine = EventDeduper(lambda pairs: [p["id"] for p in pairs])
    rows = [news(title, i) for i, title in enumerate(KB_TITLES)]
    assert len(engine.select(rows)) == 1


def test_same_company_distinct_stories_are_kept_when_judge_rejects_merge():
    calls = []
    def judge(pairs):
        calls.extend(pairs)
        return []
    rows = [news("KB증권, SK텔레콤 AI 금융 협력", 1), news("KB증권, 네이버 AI 금융 협력", 2)]
    assert EventDeduper(judge).select(rows) == rows
    assert calls


@pytest.mark.parametrize("response", [[True], [99], "0", None])
def test_invalid_model_ids_do_not_remove_articles(response):
    rows = [news(title, i) for i, title in enumerate(KB_TITLES[:2])]
    assert EventDeduper(lambda pairs: response).select(rows) == rows


def test_event_model_failure_keeps_news_and_stops_further_calls():
    calls = []
    def fail(pairs):
        calls.append(1)
        raise TimeoutError("busy")
    rows = [news(title, i) for i, title in enumerate(KB_TITLES)]
    engine = EventDeduper(fail)
    assert engine.select(rows) == rows
    assert engine.select(rows) == rows
    assert len(calls) == 1


def test_event_model_request_budget_and_decision_cache():
    calls = []
    def judge(pairs):
        calls.append(pairs)
        return []
    rows = [news(f"KB증권 SK텔레콤 AI 금융 협력 {chr(65+i)}", i) for i in range(15)]
    engine = EventDeduper(judge, max_calls=2)
    engine.select(rows)
    engine.select(rows)
    assert len(calls) == 2
    assert all(len(json.dumps(batch, ensure_ascii=False).encode()) <= 14000 for batch in calls)


def test_recent_exact_articles_are_removed_before_keyword_limit(monkeypatch):
    first, second, third = [news(f"기업{letter} 회사채 발행", i) for i, letter in enumerate("ABC")]
    recent = RecentArticles([{"title": first.title, "url": first.link}])
    monkeypatch.setattr(digest, "fetch_topic_articles", lambda *args: [first, second, third])
    # Distinct company identifiers must remain independently eligible.
    monkeypatch.setattr(digest, "seen_similar_title", lambda *args: False)
    result = digest.collect_articles([{"name": "KB증권"}], 24, 2, 10, recent=recent)
    assert result == [second, third]


def test_expanded_pool_refills_keyword_slot_after_same_event_clustering(monkeypatch):
    monkeypatch.setenv("NEWS_DIGEST_WALLSTREETCN_ENABLED", "false")
    monkeypatch.setenv("NEWS_DIGEST_EVENT_DEDUPE", "true")
    rows = [news(KB_TITLES[0], 0), news(KB_TITLES[1], 1),
            news("KB증권, 회사채 유동성 위험 점검", 2)]
    monkeypatch.setattr(digest, "read_topics", lambda path: [{"name": "KB증권"}])
    monkeypatch.setattr(digest, "fetch_topic_articles", lambda *args: rows)
    class Classifier:
        threshold = 65
        classified = []
        def duplicate_pairs(self, pairs):
            return [p["id"] for p in pairs if "AI" in p["candidate"]["title"] and "AI" in p["reference"]["title"]]
        def classify(self, item):
            self.classified.append(item.title)
            return RelevanceResult(True, 90, "Banking / Securities / Insurance", "", "금융뉴스")
    classifier = Classifier()
    text, count = digest.build_digest(top_per_topic=2, max_items=2, classifier=classifier)
    assert count == 2
    assert rows[2].title in text
    assert len(classifier.classified) == 2
    assert not DeliveryHistory().path.exists()


def test_old_title_filter_no_longer_discards_changed_numbers():
    left = digest.normalize_title_for_dedupe("KB증권, 손실 100억원 발생")
    right = digest.normalize_title_for_dedupe("KB증권, 손실 200억원 발생")
    assert not digest.is_similar_title(left, right)


@pytest.mark.parametrize("left,right", [("신용등급 AA+", "신용등급 AA-"),
                                        ("증권주 5%↑", "증권주 5%↓"),
                                        ("증권주 -5%", "증권주 +5%")])
def test_numeric_signs_credit_notches_and_directions_survive_early_filter(left, right):
    assert not digest.is_similar_title(digest.normalize_title_for_dedupe(left), digest.normalize_title_for_dedupe(right))
    assert not RecentArticles([{"title": left, "url": "https://x.test/1"}]).contains(
        {"title": right, "url": "https://x.test/1"})


def test_event_judge_uses_bounded_structured_request_without_retry():
    captured = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return json.dumps({"message": {"content": json.dumps({"duplicates": [0]})}}).encode()
    def opener(request, timeout):
        captured.append(json.loads(request.data))
        return Response()
    client = OllamaNewsClassifier(urlopen=opener)
    assert client.duplicate_pairs([{"id": 0, "candidate": {}, "reference": {}}]) == [0]
    assert captured[0]["options"]["num_ctx"] == 8192
    calls = []
    def fail(request, timeout):
        calls.append(1)
        raise TimeoutError("busy")
    client.urlopen = fail
    with pytest.raises(RuntimeError):
        client.duplicate_pairs([{"id": 0}])
    assert len(calls) == 1
