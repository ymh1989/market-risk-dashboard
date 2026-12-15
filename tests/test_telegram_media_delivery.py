"""사진 발송의 안전한 재시도·부분 복구·중복 방지를 검증합니다."""

import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import send_telegram_dashboard_cards as sender


class Connection:
    def __init__(self, connect_error=None, request_error=None, status=200, payload=None):
        self.connect_error = connect_error
        self.request_error = request_error
        self.status = status
        self.payload = payload if payload is not None else {"ok": True, "result": [{"message_id": 1}]}
        self.requests = 0
        self.closed = False

    def connect(self):
        if self.connect_error:
            raise self.connect_error

    def request(self, *args, **kwargs):
        self.requests += 1
        if self.request_error:
            raise self.request_error

    def getresponse(self):
        return self

    def read(self):
        return json.dumps(self.payload).encode()

    def close(self):
        self.closed = True


def install_connections(monkeypatch, connections):
    pending = iter(connections)
    monkeypatch.setattr(sender.http.client, "HTTPSConnection", lambda *a, **k: next(pending))
    monkeypatch.setattr(sender.time, "sleep", lambda value: None)


def request():
    return sender.urllib.request.Request("https://api.telegram.org/bottest/sendMediaGroup", data=b"photos")


def test_retries_tls_failure_before_upload(monkeypatch):
    failed, success = Connection(connect_error=ConnectionResetError()), Connection()
    install_connections(monkeypatch, [failed, success])
    assert sender.telegram_media_request(request()) == [{"message_id": 1}]
    assert failed.requests == 0 and success.requests == 1
    assert failed.closed and success.closed


def test_exhausted_connection_retries_are_known_unsent(monkeypatch):
    attempts = [Connection(connect_error=TimeoutError()) for _ in range(3)]
    install_connections(monkeypatch, attempts)
    with pytest.raises(sender.MediaDeliveryError) as caught:
        sender.telegram_media_request(request())
    assert caught.value.known_unsent
    assert all(item.requests == 0 and item.closed for item in attempts)


def test_upload_timeout_is_not_retried(monkeypatch):
    attempt = Connection(request_error=TimeoutError())
    install_connections(monkeypatch, [attempt])
    with pytest.raises(sender.MediaDeliveryError) as caught:
        sender.telegram_media_request(request())
    assert not caught.value.known_unsent
    assert attempt.requests == 1 and attempt.closed


def test_rate_limit_retries_known_rejection(monkeypatch):
    rejected = Connection(status=429, payload={"ok": False, "parameters": {"retry_after": 1}})
    install_connections(monkeypatch, [rejected, Connection()])
    assert sender.telegram_media_request(request()) == [{"message_id": 1}]


@pytest.mark.parametrize("status,known_unsent", [(403, True), (500, False)])
def test_http_failure_delivery_certainty(monkeypatch, status, known_unsent):
    install_connections(monkeypatch, [Connection(status=status, payload={"ok": False})])
    with pytest.raises(sender.MediaDeliveryError) as caught:
        sender.telegram_media_request(request())
    assert caught.value.known_unsent is known_unsent


@pytest.fixture
def scheduled(monkeypatch, tmp_path):
    monkeypatch.setattr(sender, "validate_scheduled_briefing_manifest", lambda *args: None)
    return {"token": "test", "chat_ids": ["-1"], "card_paths": ["a.png", "b.png", "c.png"],
            "manifest": {"marketGeneratedAt": "2026-10-19 15:36 KST", "albumCaptionHtml": "마감"},
            "briefing_time": datetime(2026, 10, 19, 16, 10, tzinfo=sender.KST),
            "state_path": tmp_path / "delivery-state.json"}


def messages(chat):
    return [{"message_id": i, "chat": {"id": int(chat)}} for i in (1, 2, 3)]


def test_success_receipts_prevent_duplicate_recovery(monkeypatch, scheduled):
    calls = []
    def send(token, chat, paths, caption):
        calls.append(chat)
        return messages(chat)
    monkeypatch.setattr(sender, "send_media_group", send)
    sender.send_scheduled_album(**scheduled)
    state = sender.send_scheduled_album(**scheduled)
    assert calls == ["-1"]
    assert state["deliveries"]["2026-10-19 16:10|-1"]["messageIds"] == [1, 2, 3]


def test_partial_recovery_skips_completed_recipient(monkeypatch, scheduled):
    scheduled["chat_ids"] = ["-1", "-2"]
    calls = []
    def send(token, chat, paths, caption):
        calls.append(chat)
        if len(calls) == 2:
            raise sender.MediaDeliveryError("접속 실패", True)
        return messages(chat)
    monkeypatch.setattr(sender, "send_media_group", send)
    with pytest.raises(sender.MediaDeliveryError):
        sender.send_scheduled_album(**scheduled)
    sender.send_scheduled_album(**scheduled)
    assert calls == ["-1", "-2", "-2"]


def test_unknown_delivery_blocks_resend(monkeypatch, scheduled):
    calls = []
    def send(*args):
        calls.append(1)
        raise sender.MediaDeliveryError("응답 유실", False)
    monkeypatch.setattr(sender, "send_media_group", send)
    with pytest.raises(sender.MediaDeliveryError):
        sender.send_scheduled_album(**scheduled)
    with pytest.raises(RuntimeError, match="중복 방지"):
        sender.send_scheduled_album(**scheduled)
    assert len(calls) == 1


def test_wrong_recipient_response_is_not_success(monkeypatch, scheduled):
    monkeypatch.setattr(sender, "send_media_group", lambda *args: messages("-2"))
    with pytest.raises(sender.MediaDeliveryError):
        sender.send_scheduled_album(**scheduled)
    state = json.loads(scheduled["state_path"].read_text())
    assert state["deliveries"]["2026-10-19 16:10|-1"]["status"] == "unknown"


def test_stale_manifest_does_not_send(monkeypatch, scheduled):
    calls = []
    def reject(*args):
        raise RuntimeError("오래된 자료")
    monkeypatch.setattr(sender, "validate_scheduled_briefing_manifest", reject)
    monkeypatch.setattr(sender, "send_media_group", lambda *args: calls.append(1))
    with pytest.raises(RuntimeError, match="오래된 자료"):
        sender.send_scheduled_album(**scheduled)
    assert not calls
    assert not scheduled["state_path"].exists()
