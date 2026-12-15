"""Loopback-only, request-level coordination for the operational Ollama clients."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import select
import socket
import threading
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo


LOGGER = logging.getLogger("local_llm_gateway")
MODEL = "qwen3.5:9b-q4_K_M"
MAX_BODY = 1_000_000
MAX_RESPONSE = 2_000_000
ROUTES = {
    "/api/chat": "issue-radar",
    "/news/api/chat": "risk-news",
    "/commentary/api/chat": "market-commentary",
    "/finance/api/chat": "finance-bot",
}


class QueueTimeout(TimeoutError):
    pass


class ClientGone(ConnectionError):
    pass


class QueueFull(RuntimeError):
    pass


@dataclass(eq=False)
class Ticket:
    caller: str
    entered: float


class RequestQueue:
    def __init__(self, urgent=lambda: False, max_pending=16, max_priority_wait=10):
        self.condition = threading.Condition()
        self.pending = []
        self.active = None
        self.urgent = urgent
        self.max_pending = max_pending
        self.max_priority_wait = max_priority_wait

    def _next(self, now):
        oldest = self.pending[0]
        # A deadline preference must not starve dashboards or manual requests.
        if now - oldest.entered < self.max_priority_wait and self.urgent():
            return next((t for t in self.pending if t.caller == "risk-news"), oldest)
        return oldest

    @contextmanager
    def acquire(self, caller, timeout, cancelled=lambda: False):
        ticket = Ticket(caller, time.monotonic())
        with self.condition:
            if len(self.pending) >= self.max_pending:
                raise QueueFull("Local LLM queue is full")
            self.pending.append(ticket)
            try:
                while True:
                    now = time.monotonic()
                    if cancelled():
                        raise ClientGone("Caller disconnected before inference")
                    if now - ticket.entered >= timeout:
                        raise QueueTimeout("Local LLM queue wait expired")
                    if self.active is None and self._next(now) is ticket:
                        self.pending.remove(ticket)
                        self.active = ticket
                        break
                    self.condition.wait(min(0.1, timeout - (now - ticket.entered)))
            except BaseException:
                self.pending.remove(ticket)
                self.condition.notify_all()
                raise
        try:
            yield time.monotonic() - ticket.entered
        finally:
            with self.condition:
                self.active = None
                self.condition.notify_all()

    def status(self):
        with self.condition:
            return {
                "active": self.active.caller if self.active else None,
                "waiting": [ticket.caller for ticket in self.pending],
            }


def news_deadline_near(times, now=None):
    now = now or datetime.now(ZoneInfo("Asia/Seoul"))
    minute = now.hour * 60 + now.minute + now.second / 60
    return any(0 <= target - minute <= 5 for target in times)


def bounded_seconds(value, maximum):
    value = float(value)
    if not math.isfinite(value) or not 0 < value <= maximum:
        raise ValueError("Invalid timeout budget")
    return value


def request_budget(caller, headers):
    if caller in {"risk-news", "market-commentary"}:
        wait = bounded_seconds(headers.get("X-LLM-Queue-Seconds", "120"), 300)
        inference = bounded_seconds(headers.get("X-LLM-Inference-Seconds", "60"), 180)
        return wait, inference, wait + inference
    if caller == "finance-bot":
        return 60, 175, 175
    # The unmodified radar client caps its complete HTTP request at 60 seconds.
    return 20, 55, 55


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Upstream redirects are disabled")


def forward_to_ollama(payload, timeout):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(
        "http://127.0.0.1:11434/api/chat",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(request, timeout=timeout) as response:
        body = response.read(MAX_RESPONSE + 1)
    if len(body) > MAX_RESPONSE:
        raise ValueError("Ollama response exceeded size limit")
    result = json.loads(body)
    if not isinstance(result, dict) or "error" in result:
        raise ValueError("Ollama returned an invalid response")
    return body


class GatewayServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, queue, forward=forward_to_ollama):
        if address[0] != "127.0.0.1":
            raise ValueError("Gateway must bind to IPv4 loopback")
        self.queue = queue
        self.forward = forward
        super().__init__(address, GatewayHandler)


class GatewayHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, format, *args):
        pass

    def reply(self, code, body, timings=None):
        if isinstance(body, dict):
            body = json.dumps(body).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if timings:
                for name, value in timings.items():
                    self.send_header(name, f"{value:.3f}")
            self.end_headers()
            self.wfile.write(body)
        except (OSError, TimeoutError):
            pass

    def disconnected(self):
        readable, _, _ = select.select([self.connection], [], [], 0)
        return bool(readable) and not self.connection.recv(1, socket.MSG_PEEK)

    def do_GET(self):
        if self.path != "/health":
            self.reply(404, {"error": "Unknown endpoint"})
            return
        self.reply(200, {"service": "marketlab-local-llm", "status": "ok", "model": MODEL, "num_ctx": 8192,
                         **self.server.queue.status()})

    def do_POST(self):
        caller = ROUTES.get(self.path)
        if caller is None:
            self.reply(404, {"error": "Unknown endpoint"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY or self.headers.get("Transfer-Encoding"):
                raise ValueError("Invalid request size")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or payload.get("model") != MODEL:
                raise ValueError("Unsupported model")
            if payload.get("stream") is not False:
                raise ValueError("Only non-streaming requests are supported")
            if not isinstance(payload.get("messages"), list) or not payload["messages"]:
                raise ValueError("Messages are required")
            options = payload.setdefault("options", {})
            if not isinstance(options, dict):
                raise ValueError("Invalid model options")
            options["num_ctx"] = 8192
            payload["keep_alive"] = "20m"
            wait_limit, inference_limit, total_limit = request_budget(caller, self.headers)
        except (ValueError, TypeError, OSError):
            self.reply(400, {"error": "Invalid local LLM request"})
            return

        started = time.monotonic()
        wait = inference = 0.0
        status = "error"
        try:
            with self.server.queue.acquire(caller, wait_limit, self.disconnected) as wait:
                inference_started = time.monotonic()
                remaining = total_limit - (inference_started - started)
                if remaining <= 0 or self.disconnected():
                    raise ClientGone("Request expired before inference")
                try:
                    body = self.server.forward(payload, min(inference_limit, remaining))
                finally:
                    inference = time.monotonic() - inference_started
            status = "ok"
            self.reply(200, body, {"X-LLM-Wait-Seconds": wait,
                                   "X-LLM-Inference-Seconds": inference})
        except QueueFull:
            status = "queue_full"
            self.reply(503, {"error": status})
        except QueueTimeout:
            status = "queue_timeout"
            wait = time.monotonic() - started
            self.reply(503, {"error": status})
        except ClientGone:
            status = "client_disconnected"
            wait = time.monotonic() - started
        except (TimeoutError, urllib.error.URLError, OSError, ValueError):
            status = "inference_error"
            self.reply(502, {"error": status})
        finally:
            LOGGER.info(json.dumps({
                "caller": caller, "status": status,
                "wait_seconds": round(wait, 3), "inference_seconds": round(inference, 3),
                "total_seconds": round(time.monotonic() - started, 3),
                "num_ctx": 8192,
            }))


def parse_times(value):
    minutes = []
    for item in value.split(","):
        hour, minute = map(int, item.strip().split(":"))
        if not 0 <= hour < 24 or not 0 <= minute < 60:
            raise ValueError("Invalid news delivery time")
        minutes.append(hour * 60 + minute)
    return minutes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=11435)
    parser.add_argument("--news-times", default="08:30,12:30,16:10")
    args = parser.parse_args()
    times = parse_times(args.news_times)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    server = GatewayServer(("127.0.0.1", args.port), RequestQueue(lambda: news_deadline_near(times)))
    LOGGER.info("gateway_started port=%d model=%s num_ctx=8192", args.port, MODEL)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
