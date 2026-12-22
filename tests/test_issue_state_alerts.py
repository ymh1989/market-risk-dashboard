"""게시된 판독의 개인 알림, 자료 누락 오판 방지, 재시도·재시작을 검증합니다."""

import copy
from datetime import timedelta
import io
import json
import urllib.error

import pytest

from scripts import issue_state_alerts as alerts
from scripts import run_issue_review_bot as bot_module
from scripts.issue_review_store import ReviewStore
from test_issue_review import NOW, FakeBot, enroll, radar, store


def published(now=NOW, *, level="경계", score=88.7, direction="악화", lifecycle="active"):
    result = radar(now, level=level, levelScore=score, direction=direction)
    item = result["issues"][0]
    item["title"] = "반도체 사이클 우려"
    item["lifecycle"] = {"state": lifecycle, "version": 1}
    item["reading"]["asOf"] = now.date().isoformat()
    item["reading"]["scoreComponents"] = [
        {"id": "first", "label": "AI 반도체 스트레스", "value": score, "date": now.date().isoformat()},
        {"id": "second", "label": "AI 수요 부담", "value": 30, "date": now.date().isoformat()},
    ]
    for m in item["metrics"]:
        m["deltaUnit"] = "%"
    return result


def tick(store, bot, snapshot, now=NOW):
    alerts.notify_published_issue_changes(store, bot, now, fetcher=lambda _: (snapshot, '"version"'))


def baseline(store):
    enroll(store)
    bot = FakeBot()
    tick(store, bot, published())
    assert not bot.calls
    return bot


def followup(now=NOW):
    return {"status": "ok", "attemptedAt": now.isoformat(), "followups": [
        {"issueId": "europe", "issue": "유럽 재정", "headline": "검증은행 회사채 급락",
         "evidenceId": "original", "newsAt": now.isoformat(),
         "corroboration": {"sourceGroups": 3, "spanHours": 5.5, "policyVersion": 1}}]}


def test_verified_followup_only_once_and_private_even_after_retry(store):
    bot = baseline(store)
    before = store.public_snapshot()
    notice = followup()
    store.put("discovery", notice)
    alerts.notify_verified_followups(store, bot, NOW)
    alerts.notify_verified_followups(store, bot, NOW)
    notice["followups"][0]["evidenceId"] = "next"
    store.put("discovery", notice)
    alerts.notify_verified_followups(store, bot, NOW + timedelta(hours=1))
    assert len(bot.calls) == 1
    assert bot.calls[0][1]["chat_id"] == 123
    assert "독립 출처 3개" in bot.calls[0][1]["text"]
    assert store.public_snapshot() == before and not store.pending(NOW)


@pytest.mark.parametrize("case", ["owner", "stale", "partial", "archived", "lower", "sources",
                                  "missing", "transition", "old_news", "old_format"])
def test_no_followup_when_unverified_or_already_reported(store, case):
    bot = baseline(store)
    notice = followup()
    item = notice["followups"][0]
    data = published(NOW + timedelta(minutes=5))
    if case == "owner":
        store.put("ownerId", -1)
    if case == "stale":
        notice["attemptedAt"] = (NOW - timedelta(hours=3)).isoformat()
    if case == "partial":
        data["issues"][0]["reading"]["partial"] = True
    if case == "archived":
        data["issues"][0]["lifecycle"]["state"] = "archived"
    if case == "lower":
        data["issues"][0]["reading"]["level"] = "주의"
    if case == "sources":
        item["corroboration"]["sourceGroups"] = 2
    if case == "missing":
        data["issues"] = []
    if case == "transition":
        tick(store, bot, published(NOW + timedelta(minutes=5), direction="혼조"), NOW + timedelta(minutes=5))
        data = published(NOW + timedelta(minutes=10))
    if case == "old_news":
        item["newsAt"] = (NOW - timedelta(days=2)).isoformat()
    if case == "old_format":
        item.pop("evidenceId")
    store.put("discovery", notice)
    tick(store, bot, data, NOW + timedelta(minutes=10))
    assert all("후속 보도" not in params["text"] for _, params in bot.calls)


def test_first_snapshot_and_new_issue_are_silent_baselines(store):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    data = published(later)
    added = copy.deepcopy(data["issues"][0])
    added["id"] = "newly-approved"
    data["issues"].append(added)
    tick(store, bot, data, later)
    assert not bot.calls
    assert len(store.get(alerts.KEY)["baseline"]) == 2


def test_direction_change_is_private_and_does_not_call_level_improved(store):
    before = store.public_snapshot()
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    tick(store, bot, published(later, direction="뚜렷한 변화 없음"), later)
    assert len(bot.calls) == 1
    method, params = bot.calls[0]
    assert method == "sendMessage" and params["chat_id"] == 123
    text = params["text"]
    assert "위험 수준: 경계 → 경계" in text
    assert "변화 방향: 악화 → 뚜렷한 변화 없음" in text
    assert "현재 위험 수준은 경계 유지" in text
    assert "88.7 → 88.7" in text and "-10.00%" in text and "KST" in text
    assert len(text) < 4096 and params["disable_web_page_preview"]
    assert store.public_snapshot() == before
    assert not store.get(alerts.KEY)["outbox"]


@pytest.mark.parametrize("level,score,direction", [("주의", 70, "악화"), ("보통", 50, "완화"), ("경계", 90, "알 수 없음")])
def test_level_changes_and_unknown_direction(store, level, score, direction):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    tick(store, bot, published(later, level=level, score=score, direction=direction), later)
    assert len(bot.calls) == (0 if direction == "알 수 없음" else 1)


def test_score_only_same_snapshot_polling_and_restart_do_not_repeat(store):
    bot = baseline(store)
    calls = []
    def forbidden(etag):
        calls.append(etag)
        pytest.fail("5분 이내 중복 조회 금지")
    alerts.notify_published_issue_changes(store, bot, NOW + timedelta(minutes=1), forbidden)
    later = NOW + timedelta(minutes=5)
    tick(store, bot, published(later, score=85), later)
    assert not bot.calls and not calls
    changed = published(later + timedelta(minutes=5), direction="혼조")
    tick(store, bot, changed, later + timedelta(minutes=5))
    restarted = ReviewStore(store.path.parent)
    tick(restarted, bot, changed, later + timedelta(minutes=10))
    assert len(bot.calls) == 1
    assert restarted.get(alerts.KEY)["history"][0]["before"]["reading"]["score"] == 85


@pytest.mark.parametrize("owner", [None, -123, "123", True])
def test_no_unpaired_or_group_recipient_even_with_group_env(store, monkeypatch, owner):
    store.put("ownerId", owner)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100999")
    bot = FakeBot()
    def forbidden(_):
        pytest.fail("등록된 개인 계정이 없으면 조회·발송하지 않음")
    alerts.notify_published_issue_changes(store, bot, NOW, forbidden)
    assert not bot.calls and store.get(alerts.KEY) is None


@pytest.mark.parametrize("bad", ["partial", "stale", "missing", "short", "nan", "future", "old", "backward", "component", "score-nan"])
def test_incomplete_or_regressing_data_does_not_signal_easing(store, bad):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    data = published(later, direction="완화", score=70, level="주의")
    item = data["issues"][0]
    if bad == "partial": item["reading"]["partial"] = True
    if bad in {"stale", "missing"}: item["metrics"][0]["status"] = bad
    if bad == "short": item["metrics"].pop()
    if bad == "nan": item["metrics"][0]["change1w"] = float("nan")
    if bad == "future": item["metrics"][0]["asOf"] = (NOW + timedelta(days=1)).date().isoformat()
    if bad == "old": item["metrics"][0]["asOf"] = (NOW - timedelta(days=12)).date().isoformat()
    if bad == "backward": item["metrics"][0]["asOf"] = (NOW - timedelta(days=1)).date().isoformat()
    if bad == "component": item["reading"]["scoreComponents"].pop()
    if bad == "score-nan": item["reading"]["levelScore"] = float("nan")
    tick(store, bot, data, later)
    assert not bot.calls and store.get(alerts.KEY)["heldIssues"] == ["europe"]
    assert store.get(alerts.KEY)["baseline"]["europe"]["reading"]["direction"] == "악화"
    recovered = later + timedelta(minutes=5)
    tick(store, bot, published(recovered, direction="완화"), recovered)
    assert len(bot.calls) == 1 and "악화 → 완화" in bot.calls[0][1]["text"]


def test_news_failure_does_not_hide_complete_published_market_change(store):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    data = published(later, direction="혼조")
    data["issues"][0]["news"] = {"status": "failed", "articles": []}
    tick(store, bot, data, later)
    assert len(bot.calls) == 1


def test_delivery_failure_keeps_outbox_and_restart_retries_once(store):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    class OfflineBot:
        def call(self, *args, **kwargs):
            raise bot_module.TelegramError("sendMessage", "네트워크 연결 실패")
    with pytest.raises(bot_module.TelegramError):
        tick(store, OfflineBot(), published(later, direction="혼조"), later)
    pending = store.get(alerts.KEY)["outbox"]
    assert len(pending) == 1 and not store.get(alerts.KEY).get("history")
    restarted = ReviewStore(store.path.parent)
    tick(restarted, bot, None, later + timedelta(seconds=20))
    tick(restarted, bot, None, later + timedelta(minutes=5))
    state = restarted.get(alerts.KEY)
    assert len(bot.calls) == 1 and not state["outbox"]
    assert state["history"][0]["id"] == pending[0]["id"]


def test_individual_send_ack_survives_mid_batch_failure(store):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    data = published(later)
    other = copy.deepcopy(data["issues"][0])
    other["id"] = "another"
    data["issues"].append(other)
    tick(store, bot, data, later)
    data["generatedAt"] = (later + timedelta(minutes=5)).isoformat()
    for issue in data["issues"]:
        issue["reading"]["direction"] = "완화"
    class FailsSecond(FakeBot):
        def call(self, method, **params):
            if self.calls:
                raise bot_module.TelegramError(method, "네트워크 연결 실패")
            return super().call(method, **params)
    flaky = FailsSecond()
    with pytest.raises(bot_module.TelegramError):
        tick(store, flaky, data, later + timedelta(minutes=5))
    assert len(store.get(alerts.KEY)["outbox"]) == 1
    tick(ReviewStore(store.path.parent), bot, None, later + timedelta(minutes=6))
    assert len(bot.calls) == 1 and len(store.get(alerts.KEY)["history"]) == 2


def test_website_failure_does_not_block_already_recorded_notification(store):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    alerts.record_snapshot(store, published(later, direction="완화"), '"changed"', later)
    def unavailable(_):
        raise TimeoutError("조회 실패")
    with pytest.raises(TimeoutError):
        alerts.notify_published_issue_changes(store, bot, later + timedelta(minutes=5), unavailable)
    assert len(bot.calls) == 1 and not store.get(alerts.KEY)["outbox"]


def test_response_without_message_id_is_not_acknowledged(store):
    baseline(store)
    class Unconfirmed:
        def call(self, *args, **kwargs): return {}
    later = NOW + timedelta(minutes=5)
    with pytest.raises(RuntimeError, match="발송 확인"):
        tick(store, Unconfirmed(), published(later, direction="완화"), later)
    assert len(store.get(alerts.KEY)["outbox"]) == 1


def test_approved_lifecycle_change_and_disappearance_are_not_conflated(store):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    empty = published(later)
    empty["issues"] = []
    tick(store, bot, empty, later)
    assert not bot.calls
    archived = published(later + timedelta(minutes=5), lifecycle="archived")
    tick(store, bot, archived, later + timedelta(minutes=5))
    assert "승인 상태: 활성 → 보관" in bot.calls[0][1]["text"]
    assert "변화 방향:" not in bot.calls[0][1]["text"]
    active = published(later + timedelta(minutes=10), direction="혼조")
    tick(store, bot, active, later + timedelta(minutes=10))
    assert "승인 상태: 보관 → 활성" in bot.calls[1][1]["text"]
    assert "변화 방향:" not in bot.calls[1][1]["text"]


@pytest.mark.parametrize("bad", ["old", "future", "backward", "duplicate", "invalid"])
def test_invalid_publication_does_not_advance_checkpoint(store, bad):
    bot = baseline(store)
    before = store.get(alerts.KEY)
    later = NOW + timedelta(minutes=5)
    data = published(later, direction="완화")
    if bad == "old": data["generatedAt"] = (NOW - timedelta(days=3)).isoformat()
    if bad == "future": data["generatedAt"] = (NOW + timedelta(hours=1)).isoformat()
    if bad == "backward": data["generatedAt"] = (NOW - timedelta(minutes=1)).isoformat()
    if bad == "duplicate": data["issues"] *= 2
    if bad == "invalid": data["generatedAt"] = "bad"
    with pytest.raises(ValueError):
        tick(store, bot, data, later)
    assert store.get(alerts.KEY) == before and not bot.calls


def test_conditional_get_and_status_are_private(store, monkeypatch):
    bot = baseline(store)
    later = NOW + timedelta(minutes=5)
    seen = []
    def unchanged(etag):
        seen.append(etag)
        return None, etag
    alerts.notify_published_issue_changes(store, bot, later, unchanged)
    assert seen == ['"version"'] and not bot.calls
    text = alerts.status_text(store)
    assert "5분" in text and "개인방" in text and "발송 대기 0건" in text
    snapshot, _ = store.public_snapshot()
    assert alerts.KEY not in json.dumps(snapshot)


def test_fetch_validates_response_and_handles_304(monkeypatch):
    class Response(io.BytesIO):
        headers = {"ETag": '"new"'}
    seen = []
    def fetch(request, timeout):
        seen.append((request, timeout))
        return Response(json.dumps({"sections": [{"id": "market", "issueRadar": published()}]}).encode())
    monkeypatch.setattr(alerts.urllib.request, "urlopen", fetch)
    value, etag = alerts.fetch_published_radar('"old"')
    assert value == published() and etag == '"new"'
    assert seen[0][0].get_header("If-none-match") == '"old"' and seen[0][1] == 15
    def unchanged(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 304, "Not Modified", {}, None)
    monkeypatch.setattr(alerts.urllib.request, "urlopen", unchanged)
    assert alerts.fetch_published_radar('"old"') == (None, '"old"')


def test_monitor_failure_does_not_block_other_bot_stages(store):
    enroll(store)
    class Bot(FakeBot):
        def call(self, method, **params):
            return [] if method == "getUpdates" else super().call(method, **params)
    class Publisher:
        calls = 0
        def tick(self, bot): self.calls += 1
    def failed(*args):
        raise RuntimeError("TOKEN_SECRET")
    bot, publisher, retry = Bot(), Publisher(), {}
    bot_module.service_tick(store, bot, publisher, NOW, retry, state_notifier=failed)
    health = store.get("botHealth")["state"]
    assert health["status"] == "failed" and health["detail"] == "RuntimeError"
    assert publisher.calls == 1 and "state" in retry
    bot_module.service_tick(store, bot, publisher, NOW, retry, state_notifier=failed)
    assert publisher.calls == 2 and store.get("botHealth")["state"]["consecutiveFailures"] == 1
