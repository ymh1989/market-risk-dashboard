from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo

try:
    from retry_market_publication import retry_publication
    from market_session_schedule import original_time, shifted_time
    from send_operations_alert import (
        format_schedule_alert,
        load_env_file,
        operations_bot_token,
        operations_chat_ids,
        send_message,
    )
except ModuleNotFoundError:  # pytest에서 저장소 루트 패키지로 불러오는 경우
    from scripts.retry_market_publication import retry_publication
    from scripts.market_session_schedule import original_time, shifted_time
    from scripts.send_operations_alert import (
        format_schedule_alert,
        load_env_file,
        operations_bot_token,
        operations_chat_ids,
        send_message,
    )


ROOT = Path(__file__).resolve().parents[1]
KST = ZoneInfo("Asia/Seoul")
EXPECTED_MINUTES = {"live": 3, "fast": 5, "full": 25, "krx": 4}
# 후속 작업이 실제로 갱신하는 범위만 이전 실패를 보완할 수 있습니다.
RECOVERY_MODES = {
    "live": frozenset({"live", "fast", "full"}),
    "fast": frozenset({"fast", "full"}),
    "full": frozenset({"full"}),
    "krx": frozenset({"krx"}),
}


@dataclass(frozen=True)
class MonitorSettings:
    weekday_times: tuple[str, ...]
    monday_times: tuple[str, ...]
    saturday_times: tuple[str, ...]
    full_times: frozenset[str]
    live_times: frozenset[str]
    krx_times: frozenset[str]
    grace_minutes: int
    expected_minutes: dict[str, int]


@dataclass(frozen=True)
class ScheduleAlert:
    scheduled_at: datetime
    mode: str
    elapsed_minutes: int
    state: str
    marker: Path
    log_file: Path | None = None


def _times(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def settings_from_env(environ: Mapping[str, str] = os.environ) -> MonitorSettings:
    """예약 갱신 설정을 환경변수에서 읽는다."""

    weekday = _times(
        environ.get(
            "LOCAL_MARKET_UPDATE_TIMES",
            "07:30,09:00,10:00,11:00,12:00,13:00,14:00,15:00,15:35,18:30",
        )
    )
    monday = _times(
        environ.get(
            "LOCAL_MARKET_UPDATE_MONDAY_TIMES",
            "09:00,10:00,11:00,12:00,13:00,14:00,15:00,15:35,18:30",
        )
    )
    saturday = _times(environ.get("LOCAL_MARKET_UPDATE_SATURDAY_TIMES", "07:30"))
    expected = {
        mode: int(environ.get(f"LOCAL_MARKET_UPDATE_EXPECTED_{mode.upper()}_MINUTES", default))
        for mode, default in EXPECTED_MINUTES.items()
    }
    return MonitorSettings(
        weekday_times=weekday,
        monday_times=monday,
        saturday_times=saturday,
        full_times=frozenset(_times(environ.get("LOCAL_MARKET_UPDATE_FULL_TIMES", "15:35"))),
        live_times=frozenset(
            _times(
                environ.get(
                    "LOCAL_MARKET_UPDATE_LIVE_TIMES",
                    "09:00,10:00,11:00,12:00,13:00,14:00,15:00",
                )
            )
        ),
        krx_times=frozenset(_times(environ.get("LOCAL_MARKET_UPDATE_KRX_TIMES", "18:30"))),
        grace_minutes=int(environ.get("LOCAL_MARKET_UPDATE_SCHEDULE_GRACE_MINUTES", "10")),
        expected_minutes=expected,
    )


def _active_times(now: datetime, settings: MonitorSettings) -> tuple[str, ...]:
    if now.weekday() == 0:
        return settings.monday_times
    if 1 <= now.weekday() <= 4:
        return settings.weekday_times
    if now.weekday() == 5:
        return settings.saturday_times
    return ()


def _mode_for(slot_time: str, now: datetime, settings: MonitorSettings) -> str:
    slot_time = original_time(slot_time, now.date())
    if now.weekday() == 5:
        return "full"
    if slot_time in settings.full_times:
        return "full"
    if slot_time in settings.krx_times:
        return "krx"
    if slot_time in settings.live_times:
        return "live"
    return "fast"


def _read_state(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        key, separator, value = line.partition("=")
        if separator:
            values[key] = value
    return values


def _read_failure_state(path: Path) -> str | None:
    values = _read_state(path)
    if not values:
        return None
    stage = values.get("stage", "확인 불가")
    exit_code = values.get("exitCode", "?")
    return f"실행 실패 · 단계 {stage} · 종료코드 {exit_code}"


def _run_log(state_dir: Path, state_key: str) -> Path | None:
    """실패·실행 중 표식에 연결된 안전한 실행별 로그만 선택한다."""
    day, slot = state_key.rsplit("-", 1)
    date_stamp = day.replace("-", "")
    slot_stamp = slot.replace(":", "")
    for suffix in ("failed", "running"):
        run_id = _read_state(state_dir / f"{state_key}.{suffix}").get("runId", "")
        if not re.fullmatch(rf"{date_stamp}T\d{{6}}-{slot_stamp}-(?:fast|full|live|krx)", run_id):
            continue
        log = state_dir / f"{run_id}.err.log"
        if log.is_file() and log.resolve().parent == state_dir.resolve():
            return log
    return None


def find_schedule_alerts(
    *,
    now: datetime,
    settings: MonitorSettings,
    state_dir: Path,
    alert_dir: Path,
    lock_dir: Path,
) -> list[ScheduleAlert]:
    """완료 기준시간을 넘긴 오늘 예약 중 아직 복구되지 않은 항목을 찾는다."""

    current = now.astimezone(KST)
    slots: list[tuple[str, datetime, str, Path]] = []
    for slot_time in _active_times(current, settings):
        slot_time = shifted_time(slot_time, current.date())
        hour, minute = (int(value) for value in slot_time.split(":"))
        scheduled_at = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        mode = _mode_for(slot_time, current, settings)
        done = state_dir / f"{current.date().isoformat()}-{slot_time}.done"
        slots.append((slot_time, scheduled_at, mode, done))

    completed_slots = [slot for slot in slots if slot[3].exists()]
    alerts = []
    for slot_time, scheduled_at, mode, done in slots:
        deadline = scheduled_at + timedelta(
            minutes=settings.expected_minutes[mode] + settings.grace_minutes
        )
        if current < deadline or done.exists():
            continue
        if any(
            later_at > scheduled_at and later_mode in RECOVERY_MODES[mode]
            for _, later_at, later_mode, _ in completed_slots
        ):
            continue

        marker = alert_dir / f"{current.date().isoformat()}-{slot_time}.alerted"
        if marker.exists():
            continue
        failure = _read_failure_state(state_dir / f"{current.date().isoformat()}-{slot_time}.failed")
        if failure:
            state = failure
        elif lock_dir.exists():
            state = "실행 중 · 완료 기준시간 초과"
        else:
            state = "완료 표식 없음 · 미실행 또는 조기 종료"
        alerts.append(
            ScheduleAlert(
                scheduled_at=scheduled_at,
                mode=mode,
                elapsed_minutes=int((current - scheduled_at).total_seconds() // 60),
                state=state,
                marker=marker,
                log_file=_run_log(state_dir, f"{current.date().isoformat()}-{slot_time}"),
            )
        )
    return alerts


def _parse_now(value: str | None) -> datetime:
    if not value:
        return datetime.now(KST)
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=KST) if parsed.tzinfo is None else parsed.astimezone(KST)


def superseding_publication(root: Path, record: dict, now: datetime) -> dict | None:
    """같은 갱신 범위를 포함하는 후속 실행의 전체 게시 확인 영수증을 찾습니다."""
    pattern = r"(?P<stamp>\d{8}T\d{6})-(?P<slot>\d{4})-(?P<mode>fast|full|live|krx)"
    original = re.fullmatch(pattern, record["runId"])
    if not original:
        return None
    started = datetime.strptime(original["stamp"], "%Y%m%dT%H%M%S").replace(tzinfo=KST)
    state = root / "logs/local-market-update-state"
    for path in sorted((state / "delivery").glob(f"{started:%Y%m%d}T*.json"), reverse=True):
        candidate = re.fullmatch(pattern, path.stem)
        if not candidate or candidate["mode"] not in RECOVERY_MODES[original["mode"]]:
            continue
        try:
            later = datetime.strptime(candidate["stamp"], "%Y%m%dT%H%M%S").replace(tzinfo=KST)
            receipt = json.loads(path.read_text(encoding="utf-8"))
            confirmed = datetime.strptime(receipt["publishedAt"], "%Y-%m-%d %H:%M:%S KST").replace(tzinfo=KST)
            slot = candidate["slot"][:2] + ":" + candidate["slot"][2:]
            done = state / f"{later:%Y-%m-%d}-{slot}.done"
            if (started < later <= confirmed <= now and done.is_file()
                    and receipt.get("runId") == path.stem and receipt.get("publicationStatus") == "verified"
                    and type(receipt.get("artifactCount")) is int and receipt["artifactCount"] > 0):
                return receipt
        except (ValueError, KeyError, TypeError, OSError):
            continue
    return None


def reconcile_late_publication(root: Path, now: datetime, url: str) -> list[str]:
    """오늘의 최신 게시 실패를 한 번만 재검증하며 데이터 재계산·재게시를 하지 않습니다."""
    if (root / "logs/.local-market-update.lock").exists():
        return []
    directory = root / "logs/publication-recovery"
    today = now.astimezone(KST).strftime("%Y%m%d")
    for path in sorted(directory.glob(f"{today}T*.json"), reverse=True):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("status") != "pending" or record.get("stage") != "GitHub Pages 확인":
                continue
            if Path(record.get("runtimeRoot", "")).resolve() != root.resolve():
                continue
            if record.get("runId") != path.stem:
                continue
            replacement = superseding_publication(root, record, now)
            if replacement:
                lock = root / "logs/.local-market-update.lock"
                lock.mkdir()
                try:
                    if json.loads(path.read_text(encoding="utf-8")) != record:
                        return []
                    record.update(status="superseded", supersededBy=replacement["runId"],
                                  supersededAt=now.astimezone(KST).isoformat(),
                                  replacementPublishedAt=replacement["publishedAt"])
                    temporary = path.with_suffix(".tmp")
                    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    temporary.chmod(0o600)
                    temporary.replace(path)
                finally:
                    lock.rmdir()
                print(f"후속 정상 게시로 대체 확인: {record['runId']} → {replacement['runId']}")
                return [record["runId"]]
            # 한 감시 회차는 최신 후보 하나만 확인해 장애 시 외부 요청 누적을 제한합니다.
            retry_publication(path, verify_only=True, url=url, attempts=1, interval=0)
            print(f"늦은 게시 반영 확인·완료 기록 복구: {record['runId']}")
            return [record["runId"]]
        except Exception as error:
            print(f"게시 완료 재확인 보류: {path.stem} · {type(error).__name__}")
            return []
    return []


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="시장리스크 정기 갱신 지연을 감시합니다.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--now", help="테스트용 현재시각(ISO 8601)")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    root = args.root.resolve()
    load_env_file(root / ".env")
    state_dir = root / "logs" / "local-market-update-state"
    alert_dir = root / "logs" / "local-market-update-alert-state"
    now = _parse_now(args.now)
    if not args.dry_run:
        reconcile_late_publication(root, now, os.environ.get(
            "LOCAL_MARKET_UPDATE_PAGES_URL", "https://ymh1989.github.io/market-risk-dashboard"))
    alerts = find_schedule_alerts(
        now=now,
        settings=settings_from_env(),
        state_dir=state_dir,
        alert_dir=alert_dir,
        lock_dir=root / "logs" / ".local-market-update.lock",
    )
    if not alerts:
        print("정기 갱신 지연 없음")
        return

    token = operations_bot_token()
    chat_ids = operations_chat_ids()
    if not args.dry_run and (not token or not chat_ids):
        raise SystemExit("운영 알림 전용 봇 토큰과 금융공학뉴스 chat id가 필요합니다.")

    for alert in alerts:
        message = format_schedule_alert(
            scheduled_at=alert.scheduled_at,
            mode=alert.mode,
            elapsed_minutes=alert.elapsed_minutes,
            state=alert.state,
            log_file=str(alert.log_file) if alert.log_file else None,
        )
        if args.dry_run:
            print(message)
            continue
        for chat_id in chat_ids:
            send_message(message, token, chat_id)
        alert.marker.parent.mkdir(parents=True, exist_ok=True)
        alert.marker.write_text(
            json.dumps(
                {
                    "sentAt": datetime.now(KST).isoformat(timespec="seconds"),
                    "scheduledAt": alert.scheduled_at.isoformat(timespec="minutes"),
                    "mode": alert.mode,
                    "state": alert.state,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"정기 갱신 지연 알림 발송: {alert.scheduled_at:%Y-%m-%d %H:%M} {alert.mode}")


if __name__ == "__main__":
    main()
