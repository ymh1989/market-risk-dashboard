from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.monitor_local_market_update import find_schedule_alerts, settings_from_env
from scripts import monitor_local_market_update as monitor
from scripts.send_operations_alert import (
    format_schedule_alert,
    operations_bot_token,
    operations_chat_ids,
    read_log_tail,
)


KST = ZoneInfo("Asia/Seoul")
ENV = {
    "LOCAL_MARKET_UPDATE_TIMES": "07:30,09:00,15:00,15:35,18:30",
    "LOCAL_MARKET_UPDATE_MONDAY_TIMES": "09:00,15:00,15:35,18:30",
    "LOCAL_MARKET_UPDATE_SATURDAY_TIMES": "07:30",
    "LOCAL_MARKET_UPDATE_FULL_TIMES": "15:35",
    "LOCAL_MARKET_UPDATE_LIVE_TIMES": "09:00,15:00",
    "LOCAL_MARKET_UPDATE_KRX_TIMES": "18:30",
    "LOCAL_MARKET_UPDATE_SCHEDULE_GRACE_MINUTES": "10",
}


def _alerts(tmp_path: Path, now: datetime):
    state_dir = tmp_path / "state"
    alert_dir = tmp_path / "alerts"
    state_dir.mkdir(exist_ok=True)
    for slot in ("07:30", "09:00", "15:00"):
        (state_dir / f"2026-08-27-{slot}.done").write_text("완료", encoding="utf-8")
    return find_schedule_alerts(
        now=now,
        settings=settings_from_env(ENV),
        state_dir=state_dir,
        alert_dir=alert_dir,
        lock_dir=tmp_path / "lock",
    )


def test_full_slot_waits_for_expected_duration_and_grace(tmp_path):
    assert _alerts(tmp_path, datetime(2026, 8, 27, 16, 9, tzinfo=KST)) == []

    alerts = _alerts(tmp_path, datetime(2026, 8, 27, 16, 10, tzinfo=KST))

    assert len(alerts) == 1
    assert alerts[0].mode == "full"
    assert alerts[0].elapsed_minutes == 35
    assert "완료 표식 없음" in alerts[0].state


def test_failure_marker_is_included_and_alert_is_sent_once(tmp_path):
    state_dir = tmp_path / "state"
    alert_dir = tmp_path / "alerts"
    state_dir.mkdir()
    alert_dir.mkdir()
    for slot in ("07:30", "09:00", "15:00"):
        (state_dir / f"2026-08-27-{slot}.done").write_text("완료", encoding="utf-8")
    (state_dir / "2026-08-27-15:35.failed").write_text(
        "status=failed\nexitCode=1\nstage=시장데이터·지표\n",
        encoding="utf-8",
    )
    settings = settings_from_env(ENV)
    kwargs = {
        "now": datetime(2026, 8, 27, 16, 15, tzinfo=KST),
        "settings": settings,
        "state_dir": state_dir,
        "alert_dir": alert_dir,
        "lock_dir": tmp_path / "lock",
    }

    alerts = find_schedule_alerts(**kwargs)
    assert "실행 실패" in alerts[0].state
    assert "시장데이터·지표" in alerts[0].state

    alerts[0].marker.write_text("발송", encoding="utf-8")
    assert find_schedule_alerts(**kwargs) == []


def test_later_live_success_does_not_hide_missing_fast_slot(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "2026-08-27-15:00.done").write_text("완료", encoding="utf-8")

    alerts = find_schedule_alerts(
        now=datetime(2026, 8, 27, 15, 20, tzinfo=KST),
        settings=settings_from_env(ENV),
        state_dir=state_dir,
        alert_dir=tmp_path / "alerts",
        lock_dir=tmp_path / "lock",
    )

    assert [(alert.mode, alert.scheduled_at.strftime("%H:%M")) for alert in alerts] == [("fast", "07:30")]


def test_krx_success_does_not_hide_failed_full_update(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    for slot in ("07:30", "09:00", "15:00", "18:30"):
        (state_dir / f"2026-08-27-{slot}.done").write_text("완료", encoding="utf-8")
    (state_dir / "2026-08-27-15:35.failed").write_text(
        "status=failed\nexitCode=1\nstage=게시 파일 준비\n", encoding="utf-8"
    )
    alerts = find_schedule_alerts(
        now=datetime(2026, 8, 27, 19, 0, tzinfo=KST), settings=settings_from_env(ENV),
        state_dir=state_dir, alert_dir=tmp_path / "alerts", lock_dir=tmp_path / "lock",
    )
    assert len(alerts) == 1
    assert alerts[0].mode == "full"
    assert "게시 파일 준비" in alerts[0].state


def test_full_success_covers_earlier_fast_and_live_slots(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "2026-08-27-15:35.done").write_text("완료", encoding="utf-8")
    alerts = find_schedule_alerts(
        now=datetime(2026, 8, 27, 17, 0, tzinfo=KST), settings=settings_from_env(ENV),
        state_dir=state_dir, alert_dir=tmp_path / "alerts", lock_dir=tmp_path / "lock",
    )
    assert alerts == []


def test_sunday_has_no_schedule_alert(tmp_path):
    alerts = find_schedule_alerts(
        now=datetime(2026, 8, 30, 20, 0, tzinfo=KST),
        settings=settings_from_env(ENV),
        state_dir=tmp_path / "state",
        alert_dir=tmp_path / "alerts",
        lock_dir=tmp_path / "lock",
    )

    assert alerts == []


def test_schedule_alert_message_is_codex_ready(tmp_path):
    log = tmp_path / "update.err.log"
    log.write_text("RuntimeError: ^KS200 관측치 1개", encoding="utf-8")

    message = format_schedule_alert(
        scheduled_at=datetime(2026, 8, 27, 15, 35, tzinfo=KST),
        mode="full",
        elapsed_minutes=95,
        state="실행 실패 · 단계 시장데이터·지표 · 종료코드 1",
        log_file=str(log),
    )

    assert "[운영 지연]" in message
    assert "Codex 붙여넣기" in message
    assert "^KS200 관측치 1개" in message
    assert len(message) < 3000


@pytest.mark.parametrize("suffix", ["failed", "running"])
def test_alert_selects_only_current_run_errors(tmp_path, suffix):
    state = tmp_path / "state"
    state.mkdir()
    run_id = "20260827T153500-1535-full"
    (state / f"2026-08-27-15:35.{suffix}").write_text(
        f"status={suffix}\nrunId={run_id}\nstage=GitHub 원격 동기화\nexitCode=128\n"
    )
    log = state / f"{run_id}.err.log"
    log.write_text("Permission denied (publickey).")
    (state / "20260826T153500-1535-full.err.log").write_text("old manifest mismatch")
    alert = _alerts(tmp_path, datetime(2026, 8, 27, 16, 10, tzinfo=KST))[0]
    assert alert.log_file == log
    message = format_schedule_alert(
        scheduled_at=alert.scheduled_at, mode=alert.mode, elapsed_minutes=alert.elapsed_minutes,
        state=alert.state, log_file=str(alert.log_file),
    )
    assert "Permission denied" in message
    assert "old manifest" not in message


@pytest.mark.parametrize("run_id", ["", "../../private", "20260827T153500-1535-full"])
def test_legacy_invalid_or_escaped_run_log_falls_back(tmp_path, run_id):
    state = tmp_path / "state"
    state.mkdir()
    (state / "2026-08-27-15:35.failed").write_text(f"exitCode=128\nrunId={run_id}\n")
    if run_id.endswith("-full"):
        outside = tmp_path / "outside.err.log"
        outside.write_text("private")
        (state / f"{run_id}.err.log").symlink_to(outside)
    alert = _alerts(tmp_path, datetime(2026, 8, 27, 16, 10, tzinfo=KST))[0]
    assert alert.log_file is None


def test_alert_copy_prompt_keeps_run_log_directory(tmp_path):
    log = tmp_path / "local-market-update-state" / "20260827T153500-1535-full.err.log"
    log.parent.mkdir()
    log.write_text("auth failed")
    message = format_schedule_alert(
        scheduled_at=datetime(2026, 8, 27, 15, 35, tzinfo=KST), mode="full",
        elapsed_minutes=35, state="실패", log_file=str(log),
    )
    assert f"logs/local-market-update-state/{log.name}" in message


def test_duplicate_deployment_errors_are_counted_without_hiding_later_messages(tmp_path, monkeypatch):
    log = tmp_path / "live.err.log"
    monkeypatch.setenv("FRED_API_KEY", "secret-key")
    log.write_text("조회 오류 secret-key\n" + "게시 검증 실패: manifest 불일치 · 기대 1200 · 현재 1100\n" * 60
                   + "시간 초과\n후보 보관\n")
    tail = read_log_tail(log)
    assert tail.count("manifest 불일치") == 1
    assert "총 60회" in tail
    assert "secret-key" not in tail
    assert tail.endswith("시간 초과\n후보 보관")
    assert read_log_tail(log, lines=2) == "시간 초과\n후보 보관"
    message = format_schedule_alert(scheduled_at=datetime(2026, 12, 10, 12, 0, tzinfo=KST),
                                    mode="live", elapsed_minutes=13,
                                    state="실행 실패 · 단계 GitHub Pages 확인 · 종료코드 1", log_file=str(log))
    assert "조회 오류" not in message
    assert "총 60회" in message and "시간 초과" in message


@pytest.mark.parametrize("run_id", ["20260826T153500-1535-full", "20260827T150000-1500-live", ""])
def test_missing_or_wrong_slot_log_never_exposes_unrelated_errors(tmp_path, monkeypatch, capsys, run_id):
    state = tmp_path / "logs/local-market-update-state"
    state.mkdir(parents=True)
    (state / "2026-08-27-15:35.failed").write_text(f"stage=게시 확인\nexitCode=1\nrunId={run_id}\n")
    (state / f"{run_id}.err.log").write_text("다른 예약의 오류")
    (tmp_path / "logs/local-market-update.err.log").write_text("이전 실행 오류")
    monkeypatch.setenv("LOCAL_MARKET_UPDATE_TIMES", "15:35")
    monkeypatch.setattr("sys.argv", ["monitor", "--root", str(tmp_path), "--now", "2026-08-27T16:20:00+09:00", "--dry-run"])
    monitor.main()
    text = capsys.readouterr().out
    assert "해당 예약의 실행 로그 없음" in text
    assert "다른 예약의 오류" not in text and "이전 실행 오류" not in text


def test_operations_alert_never_falls_back_to_risk_news_credentials():
    risk_news_only = {
        "TELEGRAM_BOT_TOKEN": "risk-news-token",
        "TELEGRAM_CHAT_ID": "risk-news-chat",
        "TELEGRAM_CHAT_IDS": "risk-news-chat,team-chat",
    }
    dedicated = {
        **risk_news_only,
        "MARKET_OPERATIONS_TELEGRAM_BOT_TOKEN": "finance-engineering-token",
        "MARKET_OPERATIONS_TELEGRAM_CHAT_IDS": "private-finance-chat",
    }

    assert operations_bot_token(risk_news_only) == ""
    assert operations_chat_ids(risk_news_only) == []
    assert operations_bot_token(dedicated) == "finance-engineering-token"
    assert operations_chat_ids(dedicated) == ["private-finance-chat"]


def recovery_record(root, *, run_id="20261204T100003-1000-live", **changes):
    directory = root / "logs/publication-recovery"
    directory.mkdir(parents=True, exist_ok=True)
    record = {"runId": run_id, "runtimeRoot": str(root), "status": "pending", "stage": "GitHub Pages 확인", **changes}
    path = directory / f"{run_id}.json"
    path.write_text(json.dumps(record))
    return path


def test_watchdog_reconciles_before_issuing_a_delay_alert(tmp_path, monkeypatch, capsys):
    record = recovery_record(tmp_path)
    calls = []
    state = tmp_path / "logs/local-market-update-state"
    state.mkdir()
    (state / "2026-12-04-10:00.failed").write_text("stage=GitHub Pages 확인\nexitCode=1\n")
    def verify(path, **kwargs):
        calls.append((path, kwargs))
        (state / "2026-12-04-10:00.done").write_text("검증 완료")
    monkeypatch.setattr(monitor, "retry_publication", verify)
    monkeypatch.setattr(monitor, "load_env_file", lambda path: None)
    monkeypatch.setattr(monitor, "operations_bot_token", lambda: pytest.fail("복구된 작업은 지연 알림 불필요"))
    monkeypatch.setenv("LOCAL_MARKET_UPDATE_TIMES", "10:00")
    monkeypatch.setattr("sys.argv", ["monitor", "--root", str(tmp_path), "--now", "2026-12-04T10:15:00+09:00"])
    monitor.main()
    assert calls[0][0] == record and calls[0][1] == {
        "verify_only": True, "url": "https://ymh1989.github.io/market-risk-dashboard", "attempts": 1, "interval": 0}
    assert "정기 갱신 지연 없음" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["locked", "yesterday", "recovered", "different-root", "calculation", "wrong-id"])
def test_watchdog_does_not_reconcile_unrelated_or_active_runs(tmp_path, monkeypatch, kind):
    changes = {}
    if kind == "yesterday": changes["run_id"] = "20261203T100003-1000-live"
    if kind == "recovered": changes["status"] = "recovered"
    if kind == "different-root": changes["runtimeRoot"] = str(tmp_path / "another")
    if kind == "calculation": changes["stage"] = "시장데이터·지표"
    if kind == "wrong-id": changes["runId"] = "different"
    recovery_record(tmp_path, **changes)
    if kind == "locked": (tmp_path / "logs/.local-market-update.lock").mkdir()
    monkeypatch.setattr(monitor, "retry_publication", lambda *a, **k: pytest.fail("잘못된 복구 대상"))
    assert monitor.reconcile_late_publication(tmp_path, datetime(2026, 12, 4, 10, 15, tzinfo=KST), "test") == []


def test_watchdog_limits_network_recovery_to_latest_one_per_tick(tmp_path, monkeypatch):
    recovery_record(tmp_path, run_id="20261204T090003-0900-live")
    newest = recovery_record(tmp_path)
    calls = []
    def unavailable(path, **kwargs):
        calls.append(path)
        raise TimeoutError("network")
    monkeypatch.setattr(monitor, "retry_publication", unavailable)
    assert monitor.reconcile_late_publication(tmp_path, datetime(2026, 12, 4, 10, 15, tzinfo=KST), "test") == []
    assert calls == [newest]


def test_watchdog_dry_run_does_not_contact_site_or_mutate_recovery(tmp_path, monkeypatch):
    record = recovery_record(tmp_path)
    before = record.read_bytes()
    monkeypatch.setattr(monitor, "reconcile_late_publication", lambda *a: pytest.fail("dry-run은 읽기 전용"))
    monkeypatch.setattr(monitor, "load_env_file", lambda path: None)
    monkeypatch.setattr("sys.argv", ["monitor", "--root", str(tmp_path), "--now", "2026-12-04T10:15:00+09:00", "--dry-run"])
    monitor.main()
    assert record.read_bytes() == before


def make_later_receipt(root, *, run_id="20261204T110003-1100-live", **values):
    state = root / "logs/local-market-update-state"
    directory = state / "delivery"
    directory.mkdir(parents=True, exist_ok=True)
    receipt = {"runId": run_id, "publicationStatus": "verified", "artifactCount": 17,
               "publishedAt": "2026-12-04 11:02:30 KST", **values}
    path = directory / f"{run_id}.json"
    path.write_text(json.dumps(receipt))
    (state / "2026-12-04-11:00.done").write_text("2026-12-04 11:02:30 KST")
    return path


def test_superseded_record_keeps_failure_without_fabricating_success(tmp_path, monkeypatch):
    record = recovery_record(tmp_path)
    receipt = make_later_receipt(tmp_path)
    state = tmp_path / "logs/local-market-update-state"
    failure = state / "2026-12-04-10:00.failed"
    failure.write_text("stage=GitHub Pages 확인\nexitCode=1\n")
    monkeypatch.setattr(monitor, "retry_publication", lambda *a, **k: pytest.fail("대체된 과거 파일은 재조회하지 않음"))
    now = datetime(2026, 12, 4, 11, 5, tzinfo=KST)
    assert monitor.reconcile_late_publication(tmp_path, now, "test") == [record.stem]
    value = json.loads(record.read_text())
    assert value["status"] == "superseded"
    assert value["supersededBy"] == receipt.stem
    assert failure.read_text() == "stage=GitHub Pages 확인\nexitCode=1\n"
    assert not (state / "2026-12-04-10:00.done").exists()
    assert not (state / "delivery" / f"{record.stem}.json").exists()
    assert not (tmp_path / "logs/.local-market-update.lock").exists()
    assert monitor.reconcile_late_publication(tmp_path, now, "test") == []


@pytest.mark.parametrize("kind", ["unverified", "mismatched-id", "missing-done", "older", "future", "malformed", "krx", "fast-cannot-cover-full"])
def test_superseding_requires_valid_later_receipt_and_matching_scope(tmp_path, kind):
    record_path = recovery_record(tmp_path, run_id="20261204T100003-1000-full" if kind == "fast-cannot-cover-full" else "20261204T100003-1000-live")
    changes = {}
    if kind == "unverified": changes["publicationStatus"] = "pending"
    if kind == "mismatched-id": changes["runId"] = "different"
    if kind == "older": changes["run_id"] = "20261204T090003-0900-live"
    if kind == "future": changes["publishedAt"] = "2026-12-04 12:00:00 KST"
    if kind == "krx": changes["run_id"] = "20261204T110003-1100-krx"
    if kind == "fast-cannot-cover-full": changes["run_id"] = "20261204T110003-1100-fast"
    receipt = make_later_receipt(tmp_path, **changes)
    if kind == "missing-done": (tmp_path / "logs/local-market-update-state/2026-12-04-11:00.done").unlink()
    if kind == "malformed": receipt.write_text("not json")
    record = json.loads(record_path.read_text())
    assert monitor.superseding_publication(tmp_path, record, datetime(2026, 12, 4, 11, 5, tzinfo=KST)) is None
