import sys
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import news_business_calendar as calendar
import send_risk_news_digest as digest


def kst(year, month, day, hour=0, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=digest.KST)


def test_weekends_and_official_holidays_are_non_business_days():
    assert calendar.non_business_day_reason(kst(2026, 9, 27)) == "주말"
    assert calendar.non_business_day_reason(kst(2026, 10, 5)) == "개천절 대체공휴일"
    assert calendar.is_news_business_day(kst(2026, 9, 28)) is True


def test_extra_holiday_can_be_added_without_code_change(monkeypatch):
    monkeypatch.setenv("NEWS_DIGEST_EXTRA_HOLIDAYS", "2026-11-12")

    assert calendar.non_business_day_reason(kst(2026, 11, 12)) == "추가 휴무일"


def test_next_business_morning_catches_up_from_last_delivery(monkeypatch):
    monkeypatch.setenv("NEWS_DIGEST_TIMES", "08:30,12:30,16:10")
    monkeypatch.setenv("NEWS_DIGEST_CATCHUP_OVERLAP_MINUTES", "15")
    state = {
        "lastSentDateKst": "2026-09-26",
        "lastSentTimeKst": "16:10",
        "lastSentAtKst": "2026-09-26 16:10:05 KST",
    }

    start = digest.scheduled_catchup_start(
        kst(2026, 9, 28, 8, 30),
        24,
        state=state,
    )

    assert start == kst(2026, 9, 26, 15, 55, 5)


def test_catchup_is_only_used_for_first_batch(monkeypatch):
    monkeypatch.setenv("NEWS_DIGEST_TIMES", "08:30,12:30,16:10")
    state = {"lastSentAtKst": "2026-09-25 16:10:00 KST"}

    assert digest.scheduled_catchup_start(
        kst(2026, 9, 28, 12, 30), 24, state=state
    ) is None


def test_catchup_expands_google_news_query_and_candidate_limits(monkeypatch):
    monkeypatch.setenv("NEWS_DIGEST_TIMES", "08:30,12:30,16:10")
    monkeypatch.setenv("NEWS_DIGEST_TOP_PER_TOPIC", "2")
    monkeypatch.setenv("NEWS_DIGEST_MAX_ITEMS", "42")
    monkeypatch.setenv("NEWS_DIGEST_CATCHUP_TOP_PER_TOPIC", "6")
    monkeypatch.setenv("NEWS_DIGEST_CATCHUP_MAX_ITEMS", "84")
    state = {"lastSentAtKst": "2026-09-25 16:10:00 KST"}

    options = digest.scheduled_digest_options(
        kst(2026, 9, 28, 8, 30),
        state=state,
    )
    url = digest.build_rss_url("시장리스크", lookback_hours=options["lookback_hours"])

    assert options["lookback_hours"] == 65
    assert options["top_per_topic"] == 6
    assert options["max_items"] == 84
    assert "when%3A3d" in url


def test_accumulated_digest_header_shows_exact_window_start():
    message = digest.format_digest(
        [],
        [],
        41,
        briefing_time=kst(2026, 9, 28, 8, 30),
        published_after=kst(2026, 9, 26, 15, 55),
    )

    assert "휴일 누적 · 09-26 15:55 이후" in message


def test_scheduled_send_is_skipped_on_public_holiday(monkeypatch):
    class HolidayDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            value = kst(2026, 10, 5, 8, 30)
            return value if tz is None else value.astimezone(tz)

    monkeypatch.setattr(digest, "datetime", HolidayDatetime)

    should_send, _, reason = digest.should_send_scheduled_now([(8, 30)])

    assert should_send is False
    assert reason == "non-business day (개천절 대체공휴일)"
