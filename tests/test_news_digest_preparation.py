import json
import sys
from datetime import datetime
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import news_digest_cache as cache
import prepare_risk_news_digest as preparation
import send_risk_news_digest as digest


@pytest.fixture(autouse=True)
def isolated_delivery_history(monkeypatch, tmp_path):
    monkeypatch.setenv("NEWS_DIGEST_HISTORY_PATH", str(tmp_path / "history.sqlite3"))


def kst(year, month, day, hour, minute):
    return datetime(year, month, day, hour, minute, tzinfo=digest.KST)


def test_preparation_targets_ten_minutes_before_each_batch():
    targets = [(8, 30), (12, 30), (16, 10)]

    assert preparation.preparation_target_for_now(kst(2026, 8, 19, 8, 20), targets, 10) == kst(
        2026, 8, 19, 8, 30
    )
    assert preparation.preparation_target_for_now(kst(2026, 8, 19, 12, 20), targets, 10) == kst(
        2026, 8, 19, 12, 30
    )
    assert preparation.preparation_target_for_now(kst(2026, 8, 19, 16, 0), targets, 10) == kst(
        2026, 8, 19, 16, 10
    )
    assert preparation.preparation_target_for_now(kst(2026, 8, 19, 8, 21), targets, 10) is None


def test_preparation_handles_target_just_after_midnight():
    assert preparation.preparation_target_for_now(
        kst(2026, 8, 19, 23, 55), [(0, 5)], 10
    ) == kst(2026, 8, 20, 0, 5)


def test_prepared_digest_cache_is_target_scoped_and_validated(tmp_path):
    target = kst(2026, 8, 19, 8, 30)
    payload = cache.new_prepared_digest(target, prepared_at=kst(2026, 8, 19, 8, 20))
    payload["domestic"] = {
        "status": "ready",
        "message": "<b>국내뉴스</b>",
        "articleCount": 12,
    }
    payload["english"] = {
        "status": "ready",
        "message": "<b>영문뉴스</b>",
        "articleCount": 7,
    }
    payload["status"] = "complete"

    path = cache.write_prepared_digest(payload, target, tmp_path)
    loaded = cache.load_prepared_digest(target, tmp_path)

    assert path.name == "2026-08-19-0830.json"
    assert loaded["domestic"]["articleCount"] == 12
    assert loaded["english"]["articleCount"] == 7
    assert cache.load_prepared_digest(kst(2026, 8, 19, 12, 30), tmp_path) is None


def test_invalid_or_partial_cache_is_not_used(tmp_path):
    target = kst(2026, 8, 19, 8, 30)
    path = cache.prepared_digest_path(target, tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not-json", encoding="utf-8")
    assert cache.load_prepared_digest(target, tmp_path) is None

    payload = cache.new_prepared_digest(target)
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert cache.load_prepared_digest(target, tmp_path) is None


def test_prepare_for_morning_writes_domestic_then_english(monkeypatch, tmp_path):
    target = kst(2026, 8, 19, 8, 30)
    calls = []

    def fake_domestic(**kwargs):
        state = cache.load_preparation_state(target, tmp_path)
        assert state["status"] == "preparing"
        assert state["domestic"]["status"] == "pending"
        calls.append(("domestic", kwargs["briefing_time"]))
        return "<b>국내뉴스</b>", 11

    def fake_english(**kwargs):
        calls.append(("english", kwargs["briefing_time"]))
        return "<b>영문뉴스</b>", 6

    monkeypatch.setattr(preparation, "build_digest", fake_domestic)
    monkeypatch.setattr(preparation, "build_english_digest", fake_english)
    monkeypatch.setattr(preparation, "should_send_english_news", lambda value: True)
    monkeypatch.setattr(preparation, "should_build_market_commentary", lambda value: False)

    payload, prepared = preparation.prepare_for_target(target, cache_dir=tmp_path)

    assert prepared is True
    assert calls == [("domestic", target), ("english", target)]
    assert payload["status"] == "complete"
    assert payload["domestic"]["articleCount"] == 11
    assert payload["english"]["articleCount"] == 6
    assert cache.load_prepared_digest(target, tmp_path)["english"]["message"] == "<b>영문뉴스</b>"


def test_sender_waits_for_existing_preparation_instead_of_live_build(monkeypatch, tmp_path):
    target = kst(2026, 10, 19, 8, 30)
    payload = cache.new_prepared_digest(target)
    cache.write_prepared_digest(payload, target, tmp_path)
    monkeypatch.setenv("NEWS_DIGEST_PREPARED_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("NEWS_DIGEST_PREPARED_WAIT_SECONDS", "30")
    sleeps = []

    def finish_preparation(seconds):
        sleeps.append(seconds)
        payload["status"] = "complete"
        payload["domestic"] = {
            "status": "ready", "message": "<b>주말 누적 뉴스</b>", "articleCount": 58,
        }
        cache.write_prepared_digest(payload, target, tmp_path)

    monkeypatch.setattr(digest.time, "sleep", finish_preparation)
    monkeypatch.setattr(digest, "load_env_file", lambda: None)
    monkeypatch.setattr(digest, "should_send_scheduled_now", lambda times: (True, target, "due"))
    monkeypatch.setattr(digest, "should_build_market_commentary", lambda value: False)
    monkeypatch.setattr(digest, "build_digest", lambda **kwargs: pytest.fail("concurrent live build"))
    monkeypatch.setattr(digest, "send_telegram", lambda *args: pytest.fail("dry run must not send"))
    monkeypatch.setattr(digest.sys, "argv", ["digest", "--only-at-scheduled-kst", "--dry-run"])

    digest.main()

    assert sleeps == [5]
    assert cache.load_prepared_digest(target, tmp_path)["domestic"]["articleCount"] == 58


def test_sender_waits_for_english_and_commentary_even_when_domestic_is_ready(monkeypatch, tmp_path):
    target = kst(2026, 10, 19, 8, 30)
    payload = cache.new_prepared_digest(target)
    payload["domestic"] = {"status": "ready", "message": "domestic", "articleCount": 58}
    cache.write_prepared_digest(payload, target, tmp_path)
    monkeypatch.setenv("NEWS_DIGEST_PREPARED_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("NEWS_DIGEST_PREPARED_WAIT_SECONDS", "30")

    def finish_preparation(seconds):
        payload["english"] = {"status": "ready", "message": "english", "articleCount": 8}
        payload["marketCommentary"] = {"status": "ready", "message": "commentary"}
        payload["status"] = "complete"
        cache.write_prepared_digest(payload, target, tmp_path)

    monkeypatch.setattr(digest.time, "sleep", finish_preparation)
    loaded = digest.load_scheduled_digest(target)

    assert loaded["english"]["articleCount"] == 8
    assert loaded["marketCommentary"]["status"] == "ready"


def test_sender_does_not_start_competing_work_after_preparation_wait_timeout(monkeypatch, tmp_path):
    target = kst(2026, 10, 19, 8, 30)
    cache.write_prepared_digest(cache.new_prepared_digest(target), target, tmp_path)
    monkeypatch.setenv("NEWS_DIGEST_PREPARED_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("NEWS_DIGEST_PREPARED_WAIT_SECONDS", "0")

    with pytest.raises(RuntimeError, match="preparation still running"):
        digest.load_scheduled_digest(target)


def test_failed_classifier_is_not_saved_as_ready_empty_news(monkeypatch, tmp_path):
    target = kst(2026, 10, 19, 8, 30)

    def fail_classification(**kwargs):
        raise RuntimeError("News classification failed")

    monkeypatch.setattr(preparation, "build_digest", fail_classification)
    monkeypatch.setattr(preparation, "should_build_market_commentary", lambda _: True)
    monkeypatch.setattr(preparation, "build_market_commentary",
                        lambda _, force_fallback: {"status": "ready", "fallback": force_fallback})
    with pytest.raises(RuntimeError, match="classification failed"):
        preparation.prepare_for_target(target, cache_dir=tmp_path)

    assert cache.load_prepared_digest(target, tmp_path) is None
    assert cache.load_preparation_state(target, tmp_path)["domestic"]["status"] == "failed"
    assert cache.load_preparation_state(target, tmp_path)["marketCommentary"]["fallback"] is True


def test_non_morning_preparation_does_not_build_english(monkeypatch, tmp_path):
    target = kst(2026, 8, 19, 12, 30)
    monkeypatch.setattr(
        preparation,
        "build_digest",
        lambda **kwargs: ("<b>국내뉴스</b>", 9),
    )
    monkeypatch.setattr(
        preparation,
        "build_english_digest",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("must not be called")),
    )
    monkeypatch.setattr(preparation, "should_send_english_news", lambda value: False)
    monkeypatch.setattr(preparation, "should_build_market_commentary", lambda value: False)

    payload, prepared = preparation.prepare_for_target(target, cache_dir=tmp_path)

    assert prepared is True
    assert payload["domestic"]["articleCount"] == 9
    assert payload["english"]["status"] == "not_required"


def test_interrupted_classification_is_not_cached_as_ready_partial_news(monkeypatch, tmp_path):
    from llm_news_filter import RelevanceResult

    target = kst(2026, 10, 26, 12, 30)
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")
    monkeypatch.setenv("OLLAMA_MAX_CONSECUTIVE_FAILURES", "2")

    class InterruptedClassifier:
        threshold = 65
        calls = 0

        def classify(self, news):
            self.calls += 1
            if self.calls > 3:
                raise TimeoutError("model is busy")
            return RelevanceResult(True, 90, "Macro / Rates / FX", "", "금융뉴스")

    candidates = [
        digest.Article(
            topic="test", title=f"candidate {index}",
            link=f"https://example.com/{index}", source="test",
            source_url="https://example.com", published_at=target,
        )
        for index in range(76)
    ]

    def build_partial_digest(**kwargs):
        filtered = digest.filter_articles_by_relevance(candidates, classifier=InterruptedClassifier())
        return "partial message", len(filtered)

    monkeypatch.setattr(preparation, "build_digest", build_partial_digest)
    monkeypatch.setattr(preparation, "should_build_market_commentary", lambda _: False)
    with pytest.raises(RuntimeError, match="classification incomplete"):
        preparation.prepare_for_target(target, cache_dir=tmp_path)

    assert cache.load_prepared_digest(target, tmp_path) is None
    state = cache.load_preparation_state(target, tmp_path)
    assert state["status"] == "failed"
    assert state["domestic"]["status"] == "failed"
    assert "selected=3, errors=2, skipped=71" in state["domestic"]["error"]


def test_launchd_installer_registers_separate_preparation_job():
    installer = (ROOT / "scripts" / "install_news_digest_launchd.sh").read_text(encoding="utf-8")

    assert 'PREPARE_LABEL="${NEWS_DIGEST_PREPARE_LABEL:-${LABEL}.prepare}"' in installer
    assert "NEWS_DIGEST_PREPARE_MINUTES_BEFORE" in installer
    assert "PREPARE_CALENDAR_INTERVALS" in installer
    assert "scripts/prepare_risk_news_digest.py" in installer
    assert "--only-at-preparation-kst" in installer
    assert "news-digest-prepare.log" in installer
    assert 'launchctl bootstrap "gui/$(id -u)" "$PREPARE_PLIST"' in installer


class TelegramResponse:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return b'{"ok": true}'


def test_telegram_request_retries_temporary_network_error(monkeypatch):
    calls = []
    sleeps = []

    def fake_urlopen(request, timeout):
        calls.append((request, timeout))
        if len(calls) == 1:
            raise digest.urllib.error.URLError(ConnectionResetError(54, "connection reset"))
        return TelegramResponse()

    monkeypatch.setenv("NEWS_DIGEST_TELEGRAM_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("NEWS_DIGEST_TELEGRAM_RETRY_SECONDS", "0")
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(digest.time, "sleep", sleeps.append)

    assert digest.telegram_request(object()) == {"ok": True}
    assert len(calls) == 2
    assert sleeps == [0.0]


def test_telegram_request_does_not_retry_http_400(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request, timeout))
        raise digest.urllib.error.HTTPError(
            "https://api.telegram.org", 400, "Bad Request", None, None
        )

    monkeypatch.setenv("NEWS_DIGEST_TELEGRAM_MAX_ATTEMPTS", "4")
    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen)

    try:
        digest.telegram_request(object())
    except digest.urllib.error.HTTPError as error:
        assert error.code == 400
    else:
        raise AssertionError("HTTP 400은 즉시 실패해야 합니다.")

    assert len(calls) == 1


def test_recovery_delivery_uses_prepared_target(monkeypatch):
    target = kst(2026, 8, 28, 8, 30)
    sent = []
    marked = []

    monkeypatch.setattr(digest, "load_env_file", lambda: None)
    monkeypatch.setattr(digest, "scheduled_state", lambda: {"sentKeys": []})
    monkeypatch.setattr(
        digest,
        "load_prepared_digest",
        lambda value: {
            "targetAtKst": "2026-08-28 08:30:00 KST",
            "preparedAtKst": "2026-08-28 08:26:24 KST",
            "domestic": {"message": "<b>복구 브리핑</b>", "articleCount": 15},
            "english": {"status": "not_required"},
        }
        if value == target
        else None,
    )
    monkeypatch.setattr(digest, "telegram_chat_ids", lambda: ["test-chat"])
    monkeypatch.setattr(digest, "send_telegram", lambda message, token, chat: sent.append(message))
    monkeypatch.setattr(digest, "should_build_market_commentary", lambda value: False)
    monkeypatch.setattr(digest, "should_send_english_news", lambda value: False)
    monkeypatch.setattr(digest, "should_send_dashboard_cards", lambda value: False)
    monkeypatch.setattr(digest, "mark_scheduled_sent", marked.append)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        digest.sys,
        "argv",
        ["send_risk_news_digest.py", "--recover-scheduled-kst", "2026-08-28 08:30"],
    )

    digest.main()

    assert sent == ["<b>복구 브리핑</b>"]
    assert marked == [target]
