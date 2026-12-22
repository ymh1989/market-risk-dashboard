"""거래량의 시각 정합성, 게시 마감 대비 변화 및 이력 누락 시 동작을 검증한다."""

from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from scripts import market_publication_history as history
from scripts import update_market_risk as risk


NOW = datetime(2026, 12, 22, 12, 1, tzinfo=history.KST)
KEYS = risk.VOLUME_KEYS
ID = "trading_activity_heat"
DAYS = [(NOW - timedelta(days=n)).date().isoformat()
        for n in range(470, 0, -1) if (NOW - timedelta(days=n)).weekday() < 5]


def series(current=50):
    return {key: [{"date": day, "volume": 100 + idx % 17} for idx, day in enumerate(DAYS)]
            + [{"date": "2026-12-22", "volume": current}] for key in KEYS}


def snapshot(day, mode="live", hour=12, value=50):
    return {
        "generatedAt": f"{day} {hour:02d}:01:00 KST",
        "publication": {"mode": mode, "runId": f"{day}-{hour}-{mode}"},
        "yahooSymbols": {"kospi": {"lastDate": day}},
        "naverSymbols": {k: {"lastDate": day, "lastVolume": value} for k in KEYS},
        "indicators": [{"id": ID, "value": 43.1, "weight": 0.07, "contribution": 3.02},
                       {"id": "other", "value": 64, "weight": 0.93, "contribution": 59.52}],
    }


def context(monkeypatch, raw, samples, now=NOW):
    monkeypatch.setattr(history, "published_snapshots", lambda *args: iter(samples))
    return history.volume_context(None, raw, now, KEYS)


def test_matching_slot_excludes_partial_duplicate_stale_future_and_special_days(monkeypatch):
    raw = series()
    original = deepcopy(raw)
    stale = snapshot(DAYS[-23])
    stale["naverSymbols"]["samsung"]["lastDate"] = DAYS[-24]
    bad = [snapshot(DAYS[-1], value=999), snapshot(DAYS[-22], hour=11), stale,
           snapshot(DAYS[-24], value=0), snapshot("2026-11-19"), snapshot(DAYS[-61]),
           snapshot("2026-12-22"), snapshot("2026-12-23")]
    close, basis = context(monkeypatch, raw, [snapshot(day) for day in DAYS[-20:]] + bad)
    assert close is None
    assert basis["basis"] == "sameHour" and basis["sampleCount"] == 20
    assert basis["averages"] == dict.fromkeys(KEYS, 50)
    scored = risk.current_volume_pressure(raw, basis, close)
    assert scored["metrics"]["avgVolumeVs60dAvgPct"] == 0
    assert scored["score"] < risk.current_volume_pressure(raw, None, None)["score"]
    assert raw == original


@pytest.mark.parametrize("hour,minute,volume,count", [(9, 0, 0, 25), (12, 0, 50, 19),
                                                     (12, 7, 50, 25), (12, 0, 0, 25)])
def test_holds_published_score_until_data_is_ready(monkeypatch, hour, minute, volume, count):
    raw = series(volume)
    samples = [snapshot(DAYS[-1], "krx", 16)] + [snapshot(day) for day in DAYS[-count:]]
    close, basis = context(monkeypatch, raw, samples, NOW.replace(hour=hour, minute=minute))
    assert basis["basis"] == "priorClose"
    assert risk.current_volume_pressure(raw, basis, close)["score"] == 43.1


def test_shallow_history_only_uses_past_daily_and_full_is_unchanged(monkeypatch):
    raw = series(0)
    close, basis = context(monkeypatch, raw, [snapshot(DAYS[-2], "full", 16)])
    assert close is None and basis["basis"] == "priorDaily"
    daily = {k: rows[:-1] for k, rows in raw.items()}
    assert risk.current_volume_pressure(raw, basis, close)["score"] == risk.basket_volume_pressure_score(daily, KEYS)["score"]
    close, basis = context(monkeypatch, raw, [], NOW.replace(hour=15, minute=35))
    assert basis is None
    assert risk.current_volume_pressure(raw, basis, close)["score"] == risk.basket_volume_pressure_score(raw, KEYS)["score"]


def test_no_fictitious_observation_before_first_trade(monkeypatch):
    raw = {k: rows[:-1] for k, rows in series().items()}
    close, basis = context(monkeypatch, raw, [snapshot(DAYS[-1], "full", 16)], NOW.replace(hour=9))
    assert basis["date"] is None and basis["basis"] == "priorClose"
    points = [{"date": DAYS[-1], "value": 37.4}]
    payload = {"series": {ID: deepcopy(points)}}
    risk.attach_published_comparison(payload, [{"id": ID, "weight": 0.07, "value": 43.1, "volumeBasis": basis}], close)
    assert payload["series"][ID] == points


def test_close_comparison_uses_contributions_and_only_replaces_today():
    close = history.published_close(snapshot(DAYS[-1], "full", 16), DAYS[-1])
    current = [{"id": ID, "weight": 0.07, "value": 31.5, "group": "liquidity",
                "volumeBasis": {"date": "2026-12-22"}},
               {"id": "other", "weight": 0.93, "value": 64, "group": "macro"}]
    history_points = [{"date": DAYS[-1], "value": 37.4}, {"date": "2026-12-22", "value": 88}]
    payload = {"series": {ID: deepcopy(history_points)}}
    risk.attach_published_comparison(payload, current, close)
    assert payload["previousClose"]["score"] == 62.54
    assert payload["changeFromClose"] == round(round(31.5 * 0.07, 2) - 3.02, 2)
    assert [p["value"] for p in payload["series"][ID]] == [37.4, 31.5]
    current[0]["weight"] = 0.1
    payload = {"series": {ID: history_points}}
    risk.attach_published_comparison(payload, current, close)
    assert "previousClose" not in payload and "changeFromClose" not in payload
