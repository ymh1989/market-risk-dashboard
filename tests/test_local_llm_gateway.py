from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import local_llm_gateway as gateway
from llm_news_filter import OllamaNewsClassifier
from local_llm_transport import request_settings
from market_briefing_commentary import OllamaMarketCommentator


def wait_until(predicate):
    deadline = time.monotonic() + 3
    while not predicate():
        assert time.monotonic() < deadline, "Timed out waiting for test coordination"
        time.sleep(0.005)


def test_queue_serializes_individual_requests_and_preserves_fifo():
    queue = gateway.RequestQueue()
    order = []

    def run(name):
        with queue.acquire(name, 3):
            order.append(name)

    with ThreadPoolExecutor(max_workers=2) as pool:
        with queue.acquire("first-news-item", 3):
            first = pool.submit(run, "issue-radar")
            wait_until(lambda: len(queue.status()["waiting"]) == 1)
            second = pool.submit(run, "next-news-item")
            wait_until(lambda: len(queue.status()["waiting"]) == 2)
            assert order == []
        first.result(timeout=3)
        second.result(timeout=3)
    assert order == ["issue-radar", "next-news-item"]
    assert queue.status() == {"active": None, "waiting": []}


def test_priority_has_aging_and_only_applies_near_delivery():
    queue = gateway.RequestQueue(urgent=lambda: True)
    radar = gateway.Ticket("issue-radar", 100)
    news = gateway.Ticket("risk-news", 101)
    queue.pending = [radar, news]
    assert queue._next(105) is news
    assert queue._next(111) is radar
    queue.urgent = lambda: False
    assert queue._next(105) is radar
    times = gateway.parse_times("08:30,12:30,16:10")
    def at(hour, minute):
        return datetime(2026, 10, 26, hour, minute, tzinfo=ZoneInfo("Asia/Seoul"))
    assert gateway.news_deadline_near(times, at(12, 26))
    assert not gateway.news_deadline_near(times, at(12, 0))
    assert not gateway.news_deadline_near(times, at(12, 31))


def test_timed_out_and_disconnected_waiters_do_not_run_or_remain():
    queue = gateway.RequestQueue()
    with queue.acquire("active", 3):
        with pytest.raises(gateway.QueueTimeout):
            with queue.acquire("expired", 0.01):
                pytest.fail("Expired request ran")
        with pytest.raises(gateway.ClientGone):
            with queue.acquire("gone", 3, cancelled=lambda: True):
                pytest.fail("Disconnected request ran")
        assert queue.status() == {"active": "active", "waiting": []}
    with pytest.raises(ValueError):
        with queue.acquire("failed", 3):
            raise ValueError("inference failed")
    with queue.acquire("after-failure", 3):
        assert queue.status()["active"] == "after-failure"


def test_queue_capacity_is_bounded():
    queue = gateway.RequestQueue(max_pending=0)
    with pytest.raises(gateway.QueueFull):
        with queue.acquire("overload", 1):
            pytest.fail("Queue limit was ignored")


def test_transport_separates_news_wait_and_inference_budgets():
    url, headers, timeout = request_settings("http://127.0.0.1:11435/news", 60, "risk-news")
    assert url == "http://127.0.0.1:11435/news/api/chat"
    assert headers["X-LLM-Inference-Seconds"] == "60"
    assert headers["X-LLM-Queue-Seconds"] == "120"
    assert timeout == 185
    assert request_settings("http://localhost:11435/news", 60, "market-commentary")[0].endswith("/commentary/api/chat")
    direct_url, direct_headers, direct_timeout = request_settings("http://localhost:11434", 7, "risk-news")
    assert direct_url == "http://localhost:11434/api/chat"
    assert "X-LLM-Queue-Seconds" not in direct_headers
    assert direct_timeout == 7


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1", "301", "no"])
def test_invalid_wait_budget_is_rejected(value):
    with pytest.raises(ValueError):
        gateway.request_budget("risk-news", {"X-LLM-Queue-Seconds": value})


def test_legacy_client_budgets_leave_time_to_receive_the_response():
    assert gateway.request_budget("issue-radar", {}) == (20, 55, 55)
    assert gateway.request_budget("finance-bot", {}) == (60, 175, 175)


@pytest.mark.parametrize("kind,route", [("news", "news"), ("commentary", "commentary")])
def test_actual_news_clients_use_queue_aware_transport(monkeypatch, kind, route):
    captured = []
    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return b'{"message":{"content":"{}"}}'
    def open_request(request, timeout):
        captured.append((request, timeout))
        return Response()
    if kind == "news":
        client = OllamaNewsClassifier(base_url="http://127.0.0.1:11435/news", urlopen=open_request)
        assert client.request_payload({})["options"]["num_ctx"] == 8192
        assert client.translation_repair_payload({})["options"]["num_ctx"] == 8192
        assert client._request_json({}, "test") == {}
    else:
        client = OllamaMarketCommentator(base_url="http://127.0.0.1:11435/news", urlopen=open_request)
        monkeypatch.setattr(client, "request_payload", lambda packet: {})
        monkeypatch.setattr("market_briefing_commentary._validate_llm_result", lambda result, packet: result)
        assert client.generate({}) == {}
    request, timeout = captured[0]
    assert request.full_url == f"http://127.0.0.1:11435/{route}/api/chat"
    assert request.get_header("X-llm-queue-seconds") == "120"
    assert request.get_header("X-llm-inference-seconds") == "60.0"
    assert timeout == 185


@contextmanager
def running_server(forward):
    server = gateway.GatewayServer(("127.0.0.1", 0), gateway.RequestQueue(), forward=forward)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def post(url, payload=None, headers=None):
    payload = payload or {"model": gateway.MODEL, "stream": False,
                          "messages": [{"role": "user", "content": "test"}]}
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json", **(headers or {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=5) as response:
        return json.load(response), dict(response.headers)


def test_http_clients_share_one_inference_and_normalized_context(caplog):
    caplog.set_level("INFO", logger="local_llm_gateway")
    started = threading.Event()
    finish = threading.Event()
    calls = []

    def forward(payload, timeout):
        calls.append((payload, timeout))
        if len(calls) == 1:
            started.set()
            assert finish.wait(3)
        return b'{"done":true,"message":{"content":"ok"}}'

    with running_server(forward) as (server, url), ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(post, url + "/news/api/chat")
        assert started.wait(3)
        second = pool.submit(post, url + "/api/chat")
        wait_until(lambda: server.queue.status()["waiting"] == ["issue-radar"])
        assert len(calls) == 1
        finish.set()
        assert first.result(timeout=3)[0]["done"]
        result, headers = second.result(timeout=3)
        assert result["done"]
        assert float(headers["X-LLM-Wait-Seconds"]) > 0
    assert len(calls) == 2
    assert all(p["options"]["num_ctx"] == 8192 and p["keep_alive"] == "20m" for p, _ in calls)
    assert calls[0][1] == 60
    assert 0 < calls[1][1] <= 55
    records = [json.loads(record.message) for record in caplog.records]
    assert {record["caller"] for record in records} == {"risk-news", "issue-radar"}
    assert all(record["status"] == "ok" for record in records)
    assert all("wait_seconds" in record and "inference_seconds" in record for record in records)


def test_http_wait_timeout_does_not_reach_upstream():
    calls = []
    with running_server(lambda *args: calls.append(args)) as (server, url):
        with server.queue.acquire("busy", 3):
            with pytest.raises(urllib.error.HTTPError) as error:
                post(url + "/news/api/chat", headers={"X-LLM-Queue-Seconds": "0.02"})
            assert error.value.code == 503
        assert calls == []
        assert server.queue.status()["waiting"] == []


def test_disconnected_http_waiter_is_removed():
    calls = []
    with running_server(lambda *args: calls.append(args)) as (server, url):
        with server.queue.acquire("busy", 3):
            conn = socket.create_connection(server.server_address)
            body = json.dumps({"model": gateway.MODEL, "stream": False,
                               "messages": [{"role": "user", "content": "cancel"}]}).encode()
            conn.sendall(f"POST /api/chat HTTP/1.0\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
            wait_until(lambda: bool(server.queue.status()["waiting"]))
            conn.close()
            wait_until(lambda: not server.queue.status()["waiting"])
        assert calls == []


def test_http_upstream_failure_releases_queue():
    calls = []
    def forward(payload, timeout):
        calls.append(payload)
        if len(calls) == 1:
            raise TimeoutError("test timeout")
        return b'{"done":true}'
    with running_server(forward) as (server, url):
        with pytest.raises(urllib.error.HTTPError) as error:
            post(url + "/news/api/chat")
        assert error.value.code == 502
        assert post(url + "/finance/api/chat")[0]["done"]
        assert server.queue.status() == {"active": None, "waiting": []}


@pytest.mark.parametrize("change", [{"stream": True}, {"model": "different-model"},
                                    {"options": []}, {"messages": []}])
def test_http_rejects_unsupported_requests_without_inference(change):
    calls = []
    with running_server(lambda *args: calls.append(args)) as (_, url):
        payload = {"model": gateway.MODEL, "stream": False,
                   "messages": [{"role": "user", "content": "test"}], **change}
        with pytest.raises(urllib.error.HTTPError) as error:
            post(url + "/api/chat", payload)
        assert error.value.code == 400
        assert calls == []


def test_gateway_cannot_bind_to_public_interface():
    with pytest.raises(ValueError, match="loopback"):
        gateway.GatewayServer(("0.0.0.0", 0), gateway.RequestQueue())
