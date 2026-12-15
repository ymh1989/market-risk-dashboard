import argparse
import fcntl
import http.client
import json
import logging
import mimetypes
import os
import tempfile
import time
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from render_telegram_dashboard_cards import (
    DEFAULT_DASHBOARD_URL,
    DEFAULT_OUTPUT_DIR,
    KST,
    generate_cards,
    parse_kst_datetime,
)


ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
TELEGRAM_MEDIA_GROUP_URL = "https://api.telegram.org/bot{token}/sendMediaGroup"
TELEGRAM_SEND_PHOTO_URL = "https://api.telegram.org/bot{token}/sendPhoto"
USER_AGENT = "Mozilla/5.0 (compatible; market-lab-dashboard-cards/0.1)"
DELIVERY_STATE_FILE = DEFAULT_OUTPUT_DIR / "delivery-state.json"
LOGGER = logging.getLogger(__name__)
PUBLIC_DATA_FILES = {
    "dashboard": "risk-dashboard.json",
    "timeseries": "market-risk-timeseries.json",
    "ml": "ml-risk-signal.json",
    "els": "els-index-risk.json",
    "hmm": "hmm-regime.json",
    "market_indexes": "naver-marketindex-history.json",
    "pipeline": "pipeline-status.json",
}


def load_env_file(path=ENV_FILE):
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def telegram_chat_ids():
    raw_ids = [os.environ.get("TELEGRAM_CHAT_ID", ""), os.environ.get("TELEGRAM_CHAT_IDS", "")]
    chat_ids = []
    seen = set()
    for raw in raw_ids:
        for item in raw.split(","):
            chat_id = item.strip()
            if chat_id and chat_id not in seen:
                seen.add(chat_id)
                chat_ids.append(chat_id)
    return chat_ids


def public_data_url(dashboard_url, filename, request_token):
    base_url = dashboard_url.split("#", 1)[0]
    data_url = urljoin(base_url.rstrip("/") + "/", f"data/{filename}")
    parsed = urlsplit(data_url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["telegram"] = str(request_token)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


def fetch_json_url(url):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read().decode("utf-8"))


def validate_public_payloads(payloads):
    pipeline = payloads["pipeline"]
    current = pipeline.get("current") or {}
    if current.get("status") != "success":
        raise RuntimeError("공개 대시보드 갱신 상태가 success가 아닙니다.")

    actual_market_time = (payloads["dashboard"].get("metadata") or {}).get("generatedAt")
    expected_market_time = current.get("dashboardGeneratedAt")
    if not actual_market_time or actual_market_time != expected_market_time:
        raise RuntimeError(
            f"시장 데이터 시각 불일치: pipeline={expected_market_time}, dashboard={actual_market_time}"
        )

    artifact_times = {
        item.get("id"): item.get("generatedAt")
        for item in pipeline.get("artifacts", [])
        if item.get("id")
    }
    for artifact_id, payload_key in (("ml", "ml"), ("els", "els"), ("hmm", "hmm")):
        expected = artifact_times.get(artifact_id)
        actual = payloads[payload_key].get("generatedAt")
        if expected and expected != actual:
            raise RuntimeError(f"{artifact_id} 데이터 시각 불일치: pipeline={expected}, data={actual}")

    return {
        "pipelineGeneratedAt": pipeline.get("generatedAt"),
        "marketGeneratedAt": actual_market_time,
        "dataAsOf": current.get("dataAsOf"),
    }


def fetch_public_dashboard_bundle(dashboard_url, output_dir, attempts=5, retry_seconds=4):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    last_error = None

    for attempt in range(1, attempts + 1):
        request_token = f"{time.time_ns()}-{attempt}"
        try:
            payloads = {
                key: fetch_json_url(public_data_url(dashboard_url, filename, request_token))
                for key, filename in PUBLIC_DATA_FILES.items()
            }
            source = validate_public_payloads(payloads)
            paths = {}
            for key, filename in PUBLIC_DATA_FILES.items():
                if key == "pipeline":
                    continue
                path = output_dir / filename
                path.write_text(json.dumps(payloads[key], ensure_ascii=False), encoding="utf-8")
                paths[key] = path
            return paths, source
        except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
            last_error = error
            if attempt < attempts:
                time.sleep(retry_seconds)

    raise RuntimeError(f"최신 공개 대시보드 데이터를 확인하지 못했습니다: {last_error}")


def build_media_payload(card_paths, caption_html):
    media = []
    for index, path in enumerate(card_paths):
        item = {"type": "photo", "media": f"attach://card{index}"}
        if index == 0:
            item.update({"caption": caption_html, "parse_mode": "HTML"})
        media.append(item)
    return media


def build_multipart_body(chat_id, media, card_paths, boundary=None):
    boundary = boundary or f"market-lab-{uuid.uuid4().hex}"
    chunks = []

    def add_field(name, value, content_type=None):
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n'.encode("ascii"))
        if content_type:
            chunks.append(f"Content-Type: {content_type}\r\n".encode("ascii"))
        chunks.append(b"\r\n")
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")

    add_field("chat_id", str(chat_id))
    add_field("media", json.dumps(media, ensure_ascii=False), "application/json; charset=utf-8")
    for index, raw_path in enumerate(card_paths):
        path = Path(raw_path)
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="card{index}"; filename="{path.name}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("ascii"))
        chunks.append(path.read_bytes())
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def build_photo_multipart_body(chat_id, card_path, caption_html, boundary=None):
    boundary = boundary or f"market-lab-{uuid.uuid4().hex}"
    path = Path(card_path)
    chunks = []

    def add_field(name, value):
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")

    add_field("chat_id", chat_id)
    add_field("caption", caption_html)
    add_field("parse_mode", "HTML")
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    chunks.append(f"--{boundary}\r\n".encode("ascii"))
    chunks.append(
        f'Content-Disposition: form-data; name="photo"; filename="{path.name}"\r\n'.encode("utf-8")
    )
    chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("ascii"))
    chunks.append(path.read_bytes())
    chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class MediaDeliveryError(RuntimeError):
    """서버 접수 여부를 구분해 중복 발송을 예방합니다."""

    def __init__(self, message, known_unsent):
        super().__init__(message)
        self.known_unsent = known_unsent


def telegram_media_request(request):
    """접속 실패만 재시도하고 업로드 후 응답 유실은 확인 필요로 남깁니다."""
    parsed = urlsplit(request.full_url)
    if parsed.scheme != "https" or parsed.hostname != "api.telegram.org":
        raise ValueError("허용되지 않은 텔레그램 발송 주소입니다.")
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    for attempt in range(1, 4):
        connection = http.client.HTTPSConnection(parsed.hostname, timeout=40)
        try:
            # 업로드 이전에 TLS 접속을 완료해야 접속 오류를 안전하게 재시도할 수 있습니다.
            try:
                connection.connect()
            except OSError as error:
                if attempt == 3:
                    raise MediaDeliveryError("텔레그램 접속 실패 · 사진 미전송", True) from error
                LOGGER.warning("텔레그램 사진 접속 실패 · %d/3회 · 재시도", attempt)
                time.sleep(1.5 * attempt)
                continue
            try:
                connection.request(request.get_method(), path, body=request.data,
                                   headers=dict(request.header_items()))
                response = connection.getresponse()
                status = response.status
                payload = json.loads(response.read().decode("utf-8"))
            except (OSError, http.client.HTTPException, ValueError) as error:
                raise MediaDeliveryError(
                    "사진 업로드 후 발송 결과 확인 필요 · 자동 재전송 중단", False
                ) from error
            if status == 429 or payload.get("error_code") == 429:
                delay = float(payload.get("parameters", {}).get("retry_after", 3))
                if attempt < 3 and 0 <= delay <= 60:
                    time.sleep(delay)
                    continue
                raise MediaDeliveryError("텔레그램 호출 제한 · 사진 미전송", True)
            if status >= 400 or not payload.get("ok"):
                raise MediaDeliveryError(
                    f"텔레그램 사진 발송 거절 · HTTP {status}", 400 <= status < 500
                )
            result = payload.get("result")
            if not result:
                raise MediaDeliveryError("텔레그램 발송 응답 누락 · 결과 확인 필요", False)
            return result
        finally:
            connection.close()


def send_media_group(token, chat_id, card_paths, caption_html):
    media = build_media_payload(card_paths, caption_html)
    body, content_type = build_multipart_body(chat_id, media, card_paths)
    request = urllib.request.Request(
        TELEGRAM_MEDIA_GROUP_URL.format(token=token),
        data=body,
        headers={"User-Agent": USER_AGENT, "Content-Type": content_type},
        method="POST",
    )
    return telegram_media_request(request)


def send_photo(token, chat_id, card_path, caption_html):
    body, content_type = build_photo_multipart_body(chat_id, card_path, caption_html)
    request = urllib.request.Request(
        TELEGRAM_SEND_PHOTO_URL.format(token=token),
        data=body,
        headers={"User-Agent": USER_AGENT, "Content-Type": content_type},
        method="POST",
    )
    return telegram_media_request(request)


def write_delivery_state(path, state):
    """성공 응답을 원자적으로 저장해 부분 실패 복구에 사용합니다."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".telegram-delivery-", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(state, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def send_scheduled_album(token, chat_ids, card_paths, manifest, briefing_time, state_path=None):
    """예약시각·수신처별 발송 상태를 보존하고 미발송 사진만 복구합니다."""
    validate_scheduled_briefing_manifest(manifest, briefing_time)
    path = Path(state_path or DELIVERY_STATE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    slot = briefing_time.astimezone(KST).strftime("%Y-%m-%d %H:%M")
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"deliveries": {}}
        deliveries = state["deliveries"]
        for chat_id in chat_ids:
            key = f"{slot}|{chat_id}"
            previous = deliveries.get(key, {})
            if previous.get("status") == "sent":
                LOGGER.info("사진 복구 생략 · 이미 발송된 예약 %s", slot)
                continue
            if previous.get("status") in {"sending", "unknown"}:
                raise RuntimeError(f"{slot} 사진 발송 결과 확인 필요 · 중복 방지를 위해 재전송 중단")
            record = {"scheduledAtKst": slot, "chatId": str(chat_id), "status": "sending",
                      "marketGeneratedAt": manifest["marketGeneratedAt"],
                      "updatedAtKst": datetime.now(KST).isoformat()}
            deliveries[key] = record
            write_delivery_state(path, state)
            try:
                messages = send_media_group(token, chat_id, card_paths, manifest["albumCaptionHtml"])
                if (not isinstance(messages, list) or len(messages) != len(card_paths)
                        or any(not item.get("message_id") or str(item.get("chat", {}).get("id")) != str(chat_id)
                               for item in messages)):
                    raise MediaDeliveryError("사진 발송 응답 불일치 · 결과 확인 필요", False)
            except Exception as error:
                record.update(status="failed" if isinstance(error, MediaDeliveryError) and error.known_unsent
                              else "unknown", errorType=type(error).__name__,
                              updatedAtKst=datetime.now(KST).isoformat())
                write_delivery_state(path, state)
                raise
            record.update(status="sent", messageIds=[item["message_id"] for item in messages],
                          updatedAtKst=datetime.now(KST).isoformat())
            write_delivery_state(path, state)
    return state


def render_dashboard_album(
    output_dir=DEFAULT_OUTPUT_DIR,
    dashboard_url=DEFAULT_DASHBOARD_URL,
    use_public_data=True,
):
    if use_public_data:
        with tempfile.TemporaryDirectory(prefix="market-lab-telegram-data-") as temp_dir:
            paths, _ = fetch_public_dashboard_bundle(dashboard_url, temp_dir)
            sentiment_path, els_path, direction_path, manifest_path = generate_cards(
                dashboard_path=paths["dashboard"],
                timeseries_path=paths["timeseries"],
                ml_risk_path=paths["ml"],
                els_risk_path=paths["els"],
                hmm_regime_path=paths["hmm"],
                market_indexes_path=paths["market_indexes"],
                output_dir=output_dir,
                dashboard_url=dashboard_url,
            )
    else:
        sentiment_path, els_path, direction_path, manifest_path = generate_cards(
            dashboard_path=ROOT / "data" / "risk-dashboard.json",
            timeseries_path=ROOT / "data" / "market-risk-timeseries.json",
            ml_risk_path=ROOT / "data" / "ml-risk-signal.json",
            els_risk_path=ROOT / "data" / "els-index-risk.json",
            hmm_regime_path=ROOT / "data" / "hmm-regime.json",
            market_indexes_path=ROOT / "data" / "naver-marketindex-history.json",
            output_dir=output_dir,
            dashboard_url=dashboard_url,
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return [sentiment_path, els_path, direction_path], manifest


def required_full_update_at(sent_at):
    raw_times = os.environ.get("LOCAL_MARKET_UPDATE_FULL_TIMES", "15:35")
    candidates = []
    for raw_time in raw_times.split(","):
        value = raw_time.strip()
        if not value:
            continue
        parts = value.split(":")
        if len(parts) != 2 or not all(part.isdigit() for part in parts):
            raise RuntimeError(f"LOCAL_MARKET_UPDATE_FULL_TIMES 값이 잘못되었습니다: {value}")
        hour, minute = (int(part) for part in parts)
        if hour > 23 or minute > 59:
            raise RuntimeError(f"LOCAL_MARKET_UPDATE_FULL_TIMES 값이 잘못되었습니다: {value}")
        required_at = sent_at.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if required_at <= sent_at:
            candidates.append(required_at)
    return max(candidates) if candidates else None


def validate_scheduled_briefing_manifest(manifest, sent_at):
    local_sent_at = sent_at.astimezone(KST) if sent_at.tzinfo else sent_at.replace(tzinfo=KST)
    try:
        as_of = datetime.strptime(str(manifest.get("asOf", "")), "%Y-%m-%d").date()
    except ValueError as error:
        raise RuntimeError("텔레그램 카드 데이터 기준일을 확인할 수 없습니다.") from error
    market_generated_at = parse_kst_datetime(manifest.get("marketGeneratedAt"))
    if not market_generated_at or market_generated_at.date() != local_sent_at.date():
        raise RuntimeError(
            "오늘 생성된 7:30 시장 배치를 확인하지 못해 텔레그램 사진 발송을 중단합니다."
        )
    required_update_at = required_full_update_at(local_sent_at)
    if required_update_at and market_generated_at < required_update_at:
        raise RuntimeError(
            f"{required_update_at.strftime('%H:%M')} 전체 갱신 결과가 공개되지 않아 "
            "이전 대시보드 앨범 발송을 중단합니다."
        )
    if local_sent_at.hour < 12:
        if as_of >= local_sent_at.date():
            raise RuntimeError(
                "아침 브리핑 기준일이 발송 당일보다 이전이 아니어서 사진 발송을 중단합니다."
            )
        if manifest.get("briefingType") != "morning-close":
            raise RuntimeError(
                "아침 브리핑이 전일 미국장 마감 기준으로 표시되지 않아 사진 발송을 중단합니다."
            )


def render_and_send_dashboard_album(
    token,
    chat_ids,
    output_dir=DEFAULT_OUTPUT_DIR,
    dashboard_url=DEFAULT_DASHBOARD_URL,
    briefing_time=None,
):
    card_paths, manifest = render_dashboard_album(output_dir=output_dir, dashboard_url=dashboard_url)
    if briefing_time is not None:
        send_scheduled_album(token, chat_ids, card_paths, manifest, briefing_time)
    else:
        for chat_id in chat_ids:
            send_media_group(token, chat_id, card_paths, manifest["albumCaptionHtml"])
    return card_paths, manifest


def parse_args():
    parser = argparse.ArgumentParser(description="Render and send dashboard summary cards as a Telegram album.")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--dashboard-url", default=None)
    parser.add_argument("--local-data", action="store_true", help="공개 배포본 대신 현재 작업 폴더 데이터를 사용")
    parser.add_argument("--dry-run", action="store_true", help="render cards and print the album plan without sending")
    parser.add_argument("--recover-scheduled-kst", metavar="YYYY-MM-DD HH:MM",
                        help="뉴스를 다시 보내지 않고 해당 예약의 미발송 사진만 복구")
    parser.add_argument(
        "--only-card",
        choices=("sentiment", "els-issuance", "market-direction"),
        help="정기 앨범 구성은 유지하고 지정한 카드 한 장만 전송",
    )
    return parser.parse_args()


def main():
    load_env_file()
    args = parse_args()
    briefing_time = None
    if args.recover_scheduled_kst:
        if args.only_card or args.local_data:
            raise SystemExit("정기 사진 복구는 공개 배포본의 전체 앨범만 지원합니다.")
        try:
            briefing_time = datetime.strptime(args.recover_scheduled_kst, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        except ValueError as error:
            raise SystemExit("복구 시각 형식: YYYY-MM-DD HH:MM") from error
        if briefing_time.date() != datetime.now(KST).date():
            raise SystemExit("정기 사진 복구는 오늘 예약만 지원합니다. 과거 기준일의 자료는 별도 확인이 필요합니다.")
    dashboard_url = args.dashboard_url or os.environ.get("RISK_DASHBOARD_URL", DEFAULT_DASHBOARD_URL)
    card_paths, manifest = render_dashboard_album(
        output_dir=args.output_dir,
        dashboard_url=dashboard_url,
        use_public_data=not args.local_data,
    )
    selected_paths = card_paths
    selected_caption = manifest["albumCaptionHtml"]
    if args.only_card:
        card_index = next(
            index for index, card in enumerate(manifest["cards"]) if card["id"] == args.only_card
        )
        selected_paths = [card_paths[card_index]]
        selected_card = manifest["cards"][card_index]
        generated_at_key = {
            "sentiment": "marketGeneratedAt",
            "els-issuance": "elsGeneratedAt",
            "market-direction": "directionGeneratedAt",
        }[args.only_card]
        selected_caption = (
            f"<b>{selected_card['title']}</b>\n"
            f"데이터 기준일: {manifest['asOf']}\n"
            f"갱신시각: {manifest[generated_at_key]}\n"
            f'<a href="{selected_card["detailUrl"]}">대시보드에서 자세히 보기</a>'
        )

    if args.dry_run:
        if briefing_time is not None:
            validate_scheduled_briefing_manifest(manifest, briefing_time)
        print("Telegram dashboard album dry-run (not sent)")
        for path in selected_paths:
            print(path)
        print(selected_caption)
        return

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_ids = telegram_chat_ids()
    if not token or not chat_ids:
        raise SystemExit("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required")
    if briefing_time is not None:
        state = send_scheduled_album(token, chat_ids, card_paths, manifest, briefing_time)
        slot = briefing_time.strftime("%Y-%m-%d %H:%M")
        receipts = [state["deliveries"][f"{slot}|{chat_id}"] for chat_id in chat_ids]
        print(json.dumps({"scheduledAtKst": slot, "receipts": receipts}, ensure_ascii=False))
        return
    for chat_id in chat_ids:
        if args.only_card:
            send_photo(token, chat_id, selected_paths[0], selected_caption)
        else:
            send_media_group(token, chat_id, card_paths, selected_caption)
    print(f"Sent {len(selected_paths)} dashboard cards to {len(chat_ids)} Telegram chat(s)")


if __name__ == "__main__":
    main()
