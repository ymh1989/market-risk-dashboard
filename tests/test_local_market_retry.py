"""예약 실패 재시도가 다른 시각이나 미래 작업을 실행하지 않는지 검증합니다."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/run_local_market_update.sh"


def run_schedule_check(tmp_path, *, retry="18:30", now="19:00", marker="failed"):
    if marker:
        (tmp_path / f"2026-09-24-18:30.{marker}").write_text("원본 실패 기록\n", encoding="utf-8")
    source = SCRIPT.read_text(encoding="utf-8")
    function = "is_scheduled_now() {" + source.split("is_scheduled_now() {", 1)[1].split("\nmark_scheduled_done()", 1)[0]
    environment = {
        **os.environ,
        "STATE_DIR": str(tmp_path),
        "ROOT": str(SCRIPT.parents[1]),
        "PYTHON_BIN": sys.executable,
        "TIMES": "07:30,15:35,18:30",
        "MONDAY_TIMES": "15:35,18:30",
        "SATURDAY_TIMES": "07:30",
        "RETRY_SCHEDULED_KST": retry,
        "SCHEDULE_GRACE_MINUTES": "10",
        "TEST_NOW": now,
    }
    clock = '''
kst_now() {
  case "$1" in
    +%H:%M) printf '%s\n' "$TEST_NOW" ;;
    +%u) printf '4\n' ;;
    +%Y-%m-%d) printf '2026-09-24\n' ;;
    *) printf '2026-09-24 %s:00 KST\n' "$TEST_NOW" ;;
  esac
}
'''
    return subprocess.run(
        ["/bin/bash", "-c", "set -Eeuo pipefail\n" + clock + function +
         '\nis_scheduled_now\nprintf "slot=%s\\nstate=%s\\n" "$SCHEDULED_TIME" "$SCHEDULE_STATE_FILE"'],
        env=environment, text=True, capture_output=True, timeout=5,
    )


def test_retry_keeps_original_slot_outside_grace_window(tmp_path):
    result = run_schedule_check(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "slot=18:30" in result.stdout
    assert "2026-09-24-18:30.done" in result.stdout
    assert (tmp_path / "2026-09-24-18:30.failed").read_text() == "원본 실패 기록\n"


@pytest.mark.parametrize("kwargs", [
    {"marker": None},
    {"marker": "done"},
    {"now": "18:00"},
    {"retry": "17:00"},
    {"retry": ""},
])
def test_retry_rejects_unfailed_completed_future_or_unscheduled_slots(tmp_path, kwargs):
    result = run_schedule_check(tmp_path, **kwargs)
    assert result.returncode != 0


def test_regular_scheduled_run_is_unchanged(tmp_path):
    result = run_schedule_check(tmp_path, retry="", now="18:31", marker=None)
    assert result.returncode == 0, result.stderr
    assert "slot=18:30" in result.stdout


def test_duplicate_update_cannot_replace_active_run_state(tmp_path):
    source = SCRIPT.read_text(encoding="utf-8")
    snippet = source[source.index("record_schedule_failure() {"):source.index("LOCK_ACQUIRED=1\n")]
    lock = tmp_path / "lock"
    lock.mkdir()
    running = tmp_path / "slot.running"
    running.write_text("runId=existing\n")
    failure = tmp_path / "slot.failed"
    result = subprocess.run(
        ["/bin/bash", "-c", "set -Eeuo pipefail\nkst_now() { echo now; }\n" + snippet],
        env={**os.environ, "SCHEDULE_RUNNING_FILE": str(running), "SCHEDULE_FAILED_FILE": str(failure),
             "SCHEDULE_STATE_FILE": str(tmp_path / "slot.done"), "RUN_ID": "duplicate",
             "LOCK_DIR": str(lock), "LOCK_ACQUIRED": "0", "WORKTREE": ""},
        text=True, capture_output=True, timeout=5,
    )
    assert result.returncode == 1 and "다른 로컬" in result.stderr
    assert running.read_text() == "runId=existing\n"
    assert lock.is_dir() and not failure.exists()


def test_runtime_uses_calendar_before_query_and_keeps_failure_audit():
    source = SCRIPT.read_text(encoding="utf-8")
    krx = source.split('elif [[ "$UPDATE_MODE" == "krx" ]]; then', 1)[1]
    assert krx.index("--resolve-date") < krx.index('update_kospi_breadth_data "$BREADTH_END_DATE"')
    assert "--metadata data/quality/kospi_breadth_update.json" in krx
    assert '"${SCHEDULE_FAILED_FILE}.before-retry-$RUN_ID"' in source
    assert '--krx-session-date "${BREADTH_END_DATE:-}"' in source
    assert 'KRX_REFERENCE_DATE="${KRX_REFERENCE_DATE_OVERRIDE:-$(kst_now' in krx


@pytest.mark.parametrize("mode,reference,retry,scheduled,valid", [
    ("krx", "2026-11-11", "", "0", True),
    ("krx", "2026-11-12", "", "0", True),
    ("krx", "2026-11-13", "", "0", False),
    ("fast", "2026-11-11", "", "0", False),
    ("krx", "2026-11-11", "18:30", "0", False),
    ("krx", "2026-11-11", "", "1", False),
    ("fast", "", "", "0", True),
])
def test_krx_historical_recovery_is_manual_and_cannot_use_a_future_date(mode, reference, retry, scheduled, valid):
    source = SCRIPT.read_text(encoding="utf-8")
    function = "validate_krx_recovery_request() {" + source.split(
        "validate_krx_recovery_request() {", 1
    )[1].split('\nif [[ -n "$RETRY_SCHEDULED_KST" ]]; then', 1)[0]
    environment = {
        **os.environ, "UPDATE_MODE": mode, "KRX_REFERENCE_DATE_OVERRIDE": reference,
        "RETRY_SCHEDULED_KST": retry, "ONLY_AT_SCHEDULED_KST": scheduled,
    }
    result = subprocess.run(
        ["/bin/bash", "-c", "set -Eeuo pipefail\nkst_now() { printf '2026-11-12'; }\n"
         + function + "\nvalidate_krx_recovery_request"],
        env=environment, text=True, capture_output=True, timeout=5,
    )
    assert (result.returncode == 0) is valid, result.stderr


def test_live_refreshes_funds_without_kb_or_model_training_and_seals_new_output():
    source = SCRIPT.read_text(encoding="utf-8")
    stage = source.split('CURRENT_STAGE="시장데이터·지표"', 1)[1]
    live = stage.split('if [[ "$UPDATE_MODE" == "live" ]]; then', 1)[1].split('elif [[ "$UPDATE_MODE" == "krx" ]]', 1)[0]
    assert 'scripts/update_kb_market_funds.py --kofia-only' in live
    assert 'KOFIA_FREESIS_TIMEOUT_SECONDS=10 KOFIA_FREESIS_RETRY_COUNT=1' in live
    assert live.index('scripts/update_kb_market_funds.py') < live.index('make update-market-risk')
    assert 'train' not in live and 'update_kospi_breadth_data' not in live
    publication = source.split('ATOMIC_PUBLICATION_ARGS=(', 1)[1]
    live_files = publication.split('elif [[ "$UPDATE_MODE" == "live" ]]; then', 1)[1].split('elif [[ "$UPDATE_MODE" == "krx" ]]', 1)[0]
    assert '--reused-file data/kb-market-funds.json' not in live_files
    assert '--reused-file data/kospi-breadth.json' in live_files
