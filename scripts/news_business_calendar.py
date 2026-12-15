import json
import os
from datetime import date, datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOLIDAY_CONFIG = ROOT / "config" / "korea_public_holidays.json"


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def holiday_config_path(config_path=None):
    return Path(
        config_path
        or os.environ.get("NEWS_DIGEST_HOLIDAY_CONFIG", str(DEFAULT_HOLIDAY_CONFIG))
    )


def load_public_holidays(config_path=None):
    path = holiday_config_path(config_path)
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = payload.get("holidays", []) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise ValueError("holiday config must contain a holidays list")

    holidays = {}
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("date"):
            raise ValueError("each holiday config entry needs date and name")
        holiday_date = date.fromisoformat(str(entry["date"]))
        holidays[holiday_date] = str(entry.get("name") or "공휴일")

    for raw_value in os.environ.get("NEWS_DIGEST_EXTRA_HOLIDAYS", "").split(","):
        value = raw_value.strip()
        if value:
            holidays[date.fromisoformat(value)] = "추가 휴무일"
    return holidays


def non_business_day_reason(value, config_path=None):
    target_date = _as_date(value)
    if target_date.weekday() >= 5:
        return "주말"
    return load_public_holidays(config_path).get(target_date, "")


def is_news_business_day(value, config_path=None):
    return not non_business_day_reason(value, config_path)
