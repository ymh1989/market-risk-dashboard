import json
import math
from datetime import date, datetime, timedelta, timezone

import pytest

import scripts.update_market_risk as market_risk
from scripts.update_market_risk import (
    NAVER_MARKET_INDEXES,
    NAVER_CRYPTO_DIRECTION_INDEXES,
    RATE_SPREAD_DIRECTION_INDEXES,
    _prepare_naver_crypto_direction_series,
    _weighted_asof_score_points,
    broad_reinflation_component_points,
    change_pressure_component_points,
    compare_series_quality,
    equity_stress_component_points,
    equity_stress_score_at,
    fetch_naver_market_index_latest_snapshot,
    fetch_naver_market_index_latest_snapshots,
    fetch_naver_market_index_series,
    build_rate_spread_live_snapshots,
    build_rate_spread_series,
    level_and_change_component_points,
    level_and_change_score_at,
    level_and_point_change_score,
    japan_us_rate_spread_component_points,
    make_difference_series,
    make_aligned_difference_series,
    make_product_series,
    rolling_negative_point_changes,
    shipping_cost_pressure_score,
    us_market_breadth_component_points,
    volatility_term_structure_component_points,
    supplement_yahoo_series_from_market_data,
    update_market_history_cache,
    yen_carry_unwind_component_points,
)


def test_naver_history_targets_cover_three_year_window():
    weekly_targets = [
        config["target_observations"]
        for config in NAVER_MARKET_INDEXES.values()
        if config["frequency"] == "weekly"
    ]
    daily_targets = [
        config["target_observations"]
        for config in NAVER_MARKET_INDEXES.values()
        if config["frequency"] == "daily"
    ]

    assert weekly_targets and min(weekly_targets) >= 160
    assert daily_targets and min(daily_targets) >= 760


@pytest.mark.parametrize("cache_kind", ["same_source", "other_source", "no_metadata", "empty"])
def test_naver_history_preserves_verified_boundary_without_overriding_new_values(monkeypatch, cache_kind):
    config = {**NAVER_MARKET_INDEXES["scfi"], "target_observations": 3}
    cached = [
        {"date": "2023-09-21", "close": 911.71},
        {"date": "2023-09-28", "close": 886.85},
        {"date": "2026-09-24", "close": 3600.0},
    ]
    fresh = [
        {"date": "2023-10-13", "close": 891.55},
        {"date": "2026-09-24", "close": 3686.62},
    ]
    payload = {"series": {"scfi": cached}, "metadata": {"scfi": dict(config)}}
    if cache_kind == "other_source":
        payload["metadata"]["scfi"]["symbol"] = "OTHER"
    elif cache_kind == "no_metadata":
        payload["metadata"] = {}
    elif cache_kind == "empty":
        payload = {}
    original = json.dumps(payload)
    written = {}
    monkeypatch.setattr(market_risk, "NAVER_MARKET_INDEXES", {"scfi": config})
    monkeypatch.setattr(market_risk, "load_naver_market_index_cache_payload", lambda: payload)
    monkeypatch.setattr(market_risk, "fetch_naver_market_index_series", lambda config: fresh)
    monkeypatch.setattr(market_risk, "fetch_naver_market_index_latest_snapshots", lambda *args: ({}, {}))
    monkeypatch.setattr(
        market_risk, "write_naver_market_index_cache",
        lambda series, *args: written.update(series),
    )

    result, statuses = market_risk.fetch_naver_market_indexes(max_workers=1)

    assert written == result
    assert json.dumps(payload) == original
    assert result["scfi"][-1]["close"] == 3686.62
    assert len(result["scfi"]) <= config["target_observations"]
    if cache_kind == "same_source":
        assert [point["date"] for point in result["scfi"]] == ["2023-09-28", "2023-10-13", "2026-09-24"]
        assert statuses["scfi"] == "live+history_preserved"
        three_year_start = date(2026, 9, 28) - timedelta(days=1096)
        assert date.fromisoformat(result["scfi"][0]["date"]) <= three_year_start + timedelta(days=10)
    else:
        assert result["scfi"] == fresh
        assert statuses["scfi"] == "live"


def test_naver_history_without_cache_does_not_invent_missing_dates(monkeypatch):
    config = NAVER_MARKET_INDEXES["scfi"]
    fresh = [{"date": "2023-10-13", "close": 891.55}, {"date": "2026-09-24", "close": 3686.62}]
    monkeypatch.setattr(market_risk, "NAVER_MARKET_INDEXES", {"scfi": config})
    monkeypatch.setattr(market_risk, "load_naver_market_index_cache_payload", lambda: {})
    monkeypatch.setattr(market_risk, "fetch_naver_market_index_series", lambda config: fresh)
    monkeypatch.setattr(market_risk, "fetch_naver_market_index_latest_snapshots", lambda *args: ({}, {}))
    monkeypatch.setattr(market_risk, "write_naver_market_index_cache", lambda *args: None)

    result, _ = market_risk.fetch_naver_market_indexes(max_workers=1)

    three_year_start = date(2026, 9, 28) - timedelta(days=1096)
    assert date.fromisoformat(result["scfi"][0]["date"]) > three_year_start + timedelta(days=10)
    assert result["scfi"] == fresh


@pytest.mark.parametrize("symbol,last_day,quote,provisional", [
    ("TIOc1", "2026-12-22T16:00:00-06:00", "89.00", False),
    ("HGcv1", "2026-12-23T15:05:00-06:00", "5.4945", True),
    ("GCcv1", "2026-12-23T15:05:00-06:00", "3,639.80", True),
])
def test_metal_history_uses_dated_previous_close_only(monkeypatch, tmp_path, symbol, last_day, quote, provisional):
    key = next(k for k, v in NAVER_MARKET_INDEXES.items() if v["symbol"] == symbol)
    config = {**NAVER_MARKET_INDEXES[key], "min_observations": 2, "target_observations": 3}
    previous = {"TIOc1": "89.00", "HGcv1": "5.4540", "GCcv1": "3,607.30"}[symbol]
    detail = {"reutersCode": symbol, "localTradedAt": last_day, "closePrice": quote,
              "marketIndexTotalInfos": [{"code": "lastClosePrice", "value": previous, "keyDesc": "2026.12.22."}]}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 24, 6, 40, tzinfo=market_risk.KST).astimezone(tz)

    def get(request, timeout):
        import io
        import urllib.error

        if "/prices?" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)
        return io.BytesIO(json.dumps(detail).encode())

    path = tmp_path / "history.json"
    cache = {"schemaVersion": 1, "metadata": {key: config}, "series": {key: [
        {"date": "2026-12-15", "close": 1}, {"date": "2026-12-16", "close": 2}]}}
    path.write_text(json.dumps(cache))
    monkeypatch.setattr(market_risk, "datetime", Clock)
    monkeypatch.setattr(market_risk, "NAVER_MARKET_INDEX_CACHE_FILE", path)
    monkeypatch.setattr(market_risk, "NAVER_MARKET_INDEXES", {key: config})
    monkeypatch.setattr(market_risk, "NAVER_LATEST_INDEX_IDS", (key,))
    monkeypatch.setattr(market_risk.urllib.request, "urlopen", get)
    for _ in range(2):
        results, statuses = market_risk.fetch_naver_market_indexes()
        assert statuses[key].startswith("detail_fallback")
        assert [row["date"] for row in results[key]] == ["2026-12-15", "2026-12-16", "2026-12-22"]
        assert results[key][-1]["close"] == float(previous.replace(",", ""))
        snap = json.loads(path.read_text())["liveSnapshots"][key]
        assert snap["confirmedDate"] == "2026-12-22" and snap["isProvisional"] is provisional

    for field, value in [("symbol", "OTHER"), ("frequency", "weekly")]:
        bad = json.loads(json.dumps(cache))
        bad["metadata"][key][field] = value
        path.write_text(json.dumps(bad))
        with pytest.raises(RuntimeError, match=symbol):
            market_risk.fetch_naver_market_indexes()
        assert json.loads(path.read_text()) == bad
    path.write_text(json.dumps(cache))
    detail["marketIndexTotalInfos"][0].pop("keyDesc")
    with pytest.raises(RuntimeError, match="2026-12-16"):
        market_risk.fetch_naver_market_indexes()
    assert json.loads(path.read_text()) == cache


@pytest.mark.parametrize("code,date_text,value", [
    ("OTHER", "2025.12.22.", "89"), ("TIOc1", "2025.12.23.", "89"),
    ("TIOc1", "2025.12.22.", "91"), ("TIOc1", "2025.12.21.", "NaN"),
    ("TIOc1", "어제", "89"), ("TIOc1", "2025.12.21.", "-"),
])
def test_metal_close_requires_direct_value_and_unambiguous_date(code, date_text, value):
    payload = {"reutersCode": code, "localTradedAt": "2025-12-22T16:00:00-06:00",
               "closePrice": "89", "fluctuations": "0",
               "marketIndexTotalInfos": [{"code": "lastClosePrice", "value": value, "keyDesc": date_text}]}
    assert market_risk._naver_metal_close_date(payload, "TIOc1", 89) is None


def test_rate_spreads_use_only_common_observation_dates():
    long_series = [
        {"date": "2026-08-20", "close": 4.6},
        {"date": "2026-08-22", "close": 4.5},
    ]
    short_series = [
        {"date": "2026-08-20", "close": 4.1},
        {"date": "2026-08-21", "close": 4.0},
        {"date": "2026-08-22", "close": 3.9},
    ]

    result = make_aligned_difference_series(long_series, short_series)

    assert [point["date"] for point in result] == ["2026-08-20", "2026-08-22"]
    assert [point["close"] for point in result] == [0.5, 0.6]


def test_rate_spread_series_and_live_snapshot_are_derived_from_source_yields():
    series_map = {
        "us10y_naver": [{"date": "2026-08-25", "close": 4.63}],
        "us2y_naver": [{"date": "2026-08-25", "close": 4.17}],
    }
    augmented = build_rate_spread_series(series_map)
    assert augmented["us_10y2y_spread"][-1]["close"] == 0.46

    snapshots = {
        "us10y_naver": {
            "date": "2026-08-26",
            "observedAt": "2026-08-26T14:00:00+09:00",
            "close": 4.60,
            "previousClose": 4.63,
            "marketStatus": "OPEN",
            "isProvisional": True,
        },
        "us2y_naver": {
            "date": "2026-08-26",
            "observedAt": "2026-08-26T14:01:00+09:00",
            "close": 4.10,
            "previousClose": 4.17,
            "marketStatus": "OPEN",
            "isProvisional": True,
        },
    }
    live, statuses = build_rate_spread_live_snapshots(
        augmented,
        snapshots,
        {"us10y_naver": "live", "us2y_naver": "live"},
    )

    assert set(RATE_SPREAD_DIRECTION_INDEXES).issuperset({"us_10y2y_spread"})
    assert live["us_10y2y_spread"]["close"] == 0.5
    assert live["us_10y2y_spread"]["changeBps"] == 4.0
    assert live["us_10y2y_spread"]["confirmedDate"] == "2026-08-25"
    assert live["us_10y2y_spread"]["isProvisional"] is True
    assert live["us_10y2y_spread"]["observedAt"] == "2026-08-26T14:00:00+09:00"
    assert statuses["us_10y2y_spread"].startswith("derived:")

    mismatched = json.loads(json.dumps(snapshots))
    mismatched["us2y_naver"]["date"] = "2026-08-25"
    unmatched_live, _ = build_rate_spread_live_snapshots(augmented, mismatched)
    assert "us_10y2y_spread" not in unmatched_live


def test_bitcoin_direction_series_separates_incomplete_utc_candle():
    start = date(2025, 7, 16)
    rows = [
        {
            "tradeBaseAt": f"{(start + timedelta(days=index)).isoformat()}T00:00:00Z",
            "lastTradeAt": f"{(start + timedelta(days=index)).isoformat()}T12:00:00Z",
            "closePrice": 100_000 + index * 10,
            "accumulatedTradingVolume": 1,
        }
        for index in range(400)
    ]
    now = datetime(2026, 8, 19, 22, 30, tzinfo=timezone.utc)

    confirmed, snapshot = _prepare_naver_crypto_direction_series(
        rows,
        NAVER_CRYPTO_DIRECTION_INDEXES["btc"],
        "naver-crypto",
        now=now,
    )

    assert rows[-1]["tradeBaseAt"].startswith("2026-08-19")
    assert confirmed[-1]["date"] == "2026-08-18"
    assert snapshot["date"] == "2026-08-19"
    assert snapshot["confirmedDate"] == "2026-08-18"
    assert snapshot["isProvisional"] is True
    assert snapshot["displayStatus"] == "24시간 거래"


def test_foreign_ownership_drop_uses_percentage_points():
    values = [50.0] * 20 + [49.0, 50.5]

    changes = rolling_negative_point_changes(values, periods=20)

    assert changes[19] is None
    assert changes[20] == 1.0
    assert changes[21] == 0.0


def test_point_change_score_handles_up_and_down_risk_directions():
    widening_series = [
        {"date": f"2026-01-{day:02d}", "close": 3.0 + day * 0.01, "volume": None}
        for day in range(1, 81)
    ]
    falling_curve_series = [
        {"date": f"2026-01-{day:02d}", "close": 1.0 - day * 0.01, "volume": None}
        for day in range(1, 81)
    ]

    spread_score = level_and_point_change_score(widening_series, change_periods=20, direction="up")
    curve_score = level_and_point_change_score(falling_curve_series, change_periods=20, direction="down")

    assert spread_score["metrics"]["changePoints"] > 0
    assert curve_score["metrics"]["changePoints"] < 0
    assert spread_score["score"] > 50
    assert curve_score["score"] > 50


def test_weighted_asof_score_points_uses_component_points():
    points = _weighted_asof_score_points(
        {
            "daily": {"weight": 0.7, "points": [{"date": "2026-01-01", "value": 40}, {"date": "2026-01-02", "value": 60}]},
            "weekly": {"weight": 0.3, "points": [{"date": "2026-01-01", "value": 80}]},
        },
        limit=10,
    )

    assert points[-1] == {"date": "2026-01-02", "value": 66.0}


def test_naver_market_index_parser_sorts_dates_and_removes_commas(monkeypatch):
    payload = [
        {
            "localTradedAt": "2026-07-17T15:00:00+08:00",
            "closePrice": "3,080.31",
            "openPrice": "3,000.00",
            "highPrice": "3,100.00",
            "lowPrice": "2,990.00",
        },
        {
            "localTradedAt": "2026-07-10T15:00:00+08:00",
            "closePrice": "2,980.00",
            "openPrice": "-",
            "highPrice": None,
            "lowPrice": "2,900.00",
        },
    ]

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(payload).encode("utf-8")

    def fake_urlopen(request, timeout):
        assert "transport" in request.full_url
        assert timeout == 20
        return FakeResponse()

    monkeypatch.setattr("scripts.update_market_risk.urllib.request.urlopen", fake_urlopen)

    series = fetch_naver_market_index_series(
        {
            "category": "transport",
            "symbol": ".SCFIDXSSE",
            "target_observations": 2,
            "min_observations": 2,
        }
    )

    assert [point["date"] for point in series] == ["2026-07-10", "2026-07-17"]
    assert series[-1]["close"] == 3080.31
    assert series[0]["observedAt"] == "2026-07-10T15:00:00+08:00"
    assert series[0]["open"] is None


def test_naver_live_bond_parser_separates_current_yield_from_previous_close(monkeypatch):
    payload = {
        "localTradedAt": "2026-07-24T16:01:40+09:00",
        "closePriceYield": 4.435,
        "yieldToLastClosePrice": 4.383,
        "yieldChange": 0.052,
        "delayTime": 0,
        "delayTimeName": "실시간",
        "marketStatus": "OPEN",
    }

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(payload).encode("utf-8")

    def fake_urlopen(request, timeout):
        assert "/economic/bond/KR10YT%3DRR" in request.full_url
        assert timeout == 20
        return FakeResponse()

    monkeypatch.setattr("scripts.update_market_risk.urllib.request.urlopen", fake_urlopen)

    snapshot = fetch_naver_market_index_latest_snapshot(
        {"category": "bond", "symbol": "KR10YT=RR"}
    )

    assert snapshot["date"] == "2026-07-24"
    assert snapshot["observedAt"] == "2026-07-24T16:01:40+09:00"
    assert snapshot["close"] == 4.435
    assert snapshot["previousClose"] == 4.383
    assert snapshot["changeBps"] == 5.2
    assert snapshot["delayTimeName"] == "실시간"
    assert snapshot["displayStatus"] == "실시간"


def test_naver_delayed_market_index_parser_preserves_delay_status(monkeypatch):
    payload = {
        "localTradedAt": "2026-07-24T08:32:37+01:00",
        "closePrice": "98.57",
        "fluctuations": "-2.12",
        "delayTime": 10,
        "delayTimeName": "10분 지연",
        "marketStatus": "OPEN",
        "priceDataType": "DELAYED_PRICE",
        "marketIndexTotalInfos": [
            {"code": "lastClosePrice", "key": "전일", "value": "100.69"}
        ],
    }

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(payload).encode("utf-8")

    monkeypatch.setattr(
        "scripts.update_market_risk.urllib.request.urlopen",
        lambda request, timeout: FakeResponse(),
    )

    snapshot = fetch_naver_market_index_latest_snapshot(
        {"category": "energy", "symbol": "LCOcv1"}
    )

    assert snapshot["close"] == 98.57
    assert snapshot["previousClose"] == 100.69
    assert snapshot["change"] == -2.12
    assert snapshot["changeBps"] is None
    assert snapshot["displayStatus"] == "10분 지연"


def test_latest_snapshot_is_appended_as_provisional_without_changing_eod(monkeypatch):
    series_map = {
        "kr3y": [{"date": "2026-07-23", "close": 3.907}],
        "kr10y": [{"date": "2026-07-23", "close": 4.383}],
    }
    original = json.loads(json.dumps(series_map))

    def fake_latest(config):
        previous_close = 3.907 if config["symbol"].startswith("KR3Y") else 4.383
        return {
            "date": "2026-07-24",
            "observedAt": "2026-07-24T16:00:00+09:00",
            "close": previous_close + 0.05,
            "previousClose": previous_close,
        }

    monkeypatch.setattr(
        "scripts.update_market_risk.NAVER_LATEST_INDEX_IDS",
        ("kr3y", "kr10y"),
    )
    monkeypatch.setattr(
        "scripts.update_market_risk.fetch_naver_market_index_latest_snapshot",
        fake_latest,
    )

    monkeypatch.setattr("scripts.update_market_risk._is_recent_live_snapshot", lambda snapshot: True)
    snapshots, statuses = fetch_naver_market_index_latest_snapshots(series_map)

    assert series_map == original
    assert statuses == {"kr3y": "live", "kr10y": "live"}
    assert all(snapshot["isProvisional"] for snapshot in snapshots.values())
    assert all(snapshot["confirmedDate"] == "2026-07-23" for snapshot in snapshots.values())


def test_same_day_later_quote_is_available_without_rewriting_confirmed_history(monkeypatch):
    from scripts import update_market_risk as risk

    confirmed = {"date": "2026-11-02", "close": 4.894, "observedAt": "2026-11-02T17:05:00-05:00"}
    series = {"us10y_naver": [confirmed]}
    snapshot = {"date": "2026-11-02", "close": 4.915, "observedAt": "2026-11-02T18:30:00-05:00"}
    monkeypatch.setattr(risk, "NAVER_LATEST_INDEX_IDS", ("us10y_naver",))
    monkeypatch.setattr(risk, "fetch_naver_market_index_latest_snapshot", lambda config: dict(snapshot))
    monkeypatch.setattr(risk, "_is_recent_live_snapshot", lambda value: True)
    actual, _ = risk.fetch_naver_market_index_latest_snapshots(series)
    assert actual["us10y_naver"]["isProvisional"]
    assert confirmed["close"] == 4.894
    assert len(series["us10y_naver"]) == 1

    for observed in ("2026-11-02T17:05:00-05:00", "2026-11-02T16:00:00-05:00", "2026-11-02T18:30:00", "invalid"):
        snapshot["observedAt"] = observed
        actual, _ = risk.fetch_naver_market_index_latest_snapshots(series)
        assert not actual["us10y_naver"]["isProvisional"]
    snapshot["observedAt"] = "2026-11-02T18:30:00-05:00"
    confirmed.pop("observedAt")
    actual, _ = risk.fetch_naver_market_index_latest_snapshots(series)
    assert not actual["us10y_naver"]["isProvisional"]


def test_same_day_spread_carries_latest_confirmed_component_time():
    series = build_rate_spread_series({
        "us10y_naver": [{"date": "2026-11-02", "close": 4.894, "observedAt": "2026-11-02T17:05:00-05:00"}],
        "us2y_naver": [{"date": "2026-11-02", "close": 4.583, "observedAt": "2026-11-02T17:06:00-05:00"}],
    })
    assert series["us_10y2y_spread"][-1]["observedAt"] == "2026-11-02T17:06:00-05:00"
    assert series["us_10y2y_spread"][-1]["close"] == 0.311


def test_shipping_cost_pressure_combines_weekly_and_daily_series_without_future_values():
    start = date(2024, 1, 1)
    scfi = [
        {"date": (start + timedelta(days=7 * index)).isoformat(), "close": 1000 * (1.01**index), "volume": None}
        for index in range(90)
    ]
    bdti = [
        {"date": (start + timedelta(days=index)).isoformat(), "close": 900 * (1.002**index), "volume": None}
        for index in range(500)
    ]
    bdi = [
        {"date": (start + timedelta(days=index)).isoformat(), "close": 1500 * (0.999**index), "volume": None}
        for index in range(500)
    ]

    result = shipping_cost_pressure_score({"scfi": scfi, "bdti": bdti, "bdi": bdi})

    assert result["score"] > 50
    assert result["metrics"]["scfiChange4ObsPct"] > 0
    assert result["metrics"]["bdtiChange20ObsPct"] > 0
    assert result["metrics"]["bdiChange20ObsPct"] < 0


def test_shipping_demand_strength_reduces_cost_divergence_risk():
    start = date(2024, 1, 1)
    scfi = [
        {"date": (start + timedelta(days=7 * index)).isoformat(), "close": 1000 * (1.01**index)}
        for index in range(90)
    ]
    bdti = [
        {"date": (start + timedelta(days=index)).isoformat(), "close": 900 * (1.002**index)}
        for index in range(500)
    ]
    weak_bdi = [
        {"date": (start + timedelta(days=index)).isoformat(), "close": 1500 * (0.999**index)}
        for index in range(500)
    ]
    strong_bdi = [
        {"date": (start + timedelta(days=index)).isoformat(), "close": 1500 * (1.003**index)}
        for index in range(500)
    ]

    weak_demand = shipping_cost_pressure_score({"scfi": scfi, "bdti": bdti, "bdi": weak_bdi})
    strong_demand = shipping_cost_pressure_score({"scfi": scfi, "bdti": bdti, "bdi": strong_bdi})

    assert weak_demand["score"] > strong_demand["score"]
    assert weak_demand["metrics"]["costDemandDivergence"] > strong_demand["metrics"]["costDemandDivergence"]


def test_product_series_uses_last_available_value_without_looking_ahead():
    first = [
        {"date": "2026-01-01", "close": 10.0},
        {"date": "2026-01-03", "close": 20.0},
    ]
    second = [
        {"date": "2026-01-02", "close": 2.0},
        {"date": "2026-01-04", "close": 3.0},
    ]

    products = make_product_series(first, second)

    assert products == [
        {"date": "2026-01-02", "close": 20.0, "volume": None},
        {"date": "2026-01-03", "close": 40.0, "volume": None},
        {"date": "2026-01-04", "close": 60.0, "volume": None},
    ]


def test_difference_series_uses_last_available_value_without_looking_ahead():
    first = [
        {"date": "2026-01-01", "close": 3.0},
        {"date": "2026-01-03", "close": 4.0},
    ]
    second = [
        {"date": "2026-01-02", "close": 5.0},
        {"date": "2026-01-04", "close": 6.0},
    ]

    differences = make_difference_series(first, second)

    assert differences == [
        {"date": "2026-01-02", "close": -2.0, "volume": None},
        {"date": "2026-01-03", "close": -1.0, "volume": None},
        {"date": "2026-01-04", "close": -2.0, "volume": None},
    ]


def test_change_only_pressure_is_zero_when_risk_direction_is_absent():
    start = date(2025, 1, 1)
    rising = [
        {"date": (start + timedelta(days=index)).isoformat(), "close": 100 + index}
        for index in range(100)
    ]

    downside_pressure = change_pressure_component_points(
        rising, change_periods=5, direction="down"
    )

    assert downside_pressure[-1]["value"] == 0.0


def test_yen_carry_watch_requires_actual_yen_strength():
    start = date(2025, 1, 1)
    dates = [(start + timedelta(days=index)).isoformat() for index in range(100)]
    series_map = {
        "vix": [{"date": day, "close": 10 + index} for index, day in enumerate(dates)],
        "spx": [{"date": day, "close": 300 - index} for index, day in enumerate(dates)],
    }
    market_index_map = {
        "usdjpy": [{"date": day, "close": 100 + index} for index, day in enumerate(dates)]
    }

    points = yen_carry_unwind_component_points(series_map, market_index_map)

    assert points[-1]["value"] == 0.0


def test_japan_us_rate_spread_watch_tracks_narrowing_without_future_data():
    start = date(2025, 1, 1)
    dates = [(start + timedelta(days=index)).isoformat() for index in range(100)]
    narrowing_map = {
        "us10y_naver": [{"date": day, "close": 4.5} for day in dates],
        "jp10y_naver": [
            {"date": day, "close": 0.8 + index * 0.02} for index, day in enumerate(dates)
        ],
    }
    widening_map = {
        "us10y_naver": [{"date": day, "close": 4.5} for day in dates],
        "jp10y_naver": [
            {"date": day, "close": 2.8 - index * 0.02} for index, day in enumerate(dates)
        ],
    }

    narrowing = japan_us_rate_spread_component_points(narrowing_map)
    widening = japan_us_rate_spread_component_points(widening_map)
    historical_score = narrowing[-1]["value"]
    narrowing_map["jp10y_naver"].append(
        {"date": (start + timedelta(days=100)).isoformat(), "close": 4.4}
    )
    extended = japan_us_rate_spread_component_points(narrowing_map)

    assert historical_score > 0
    assert widening[-1]["value"] == 0.0
    assert extended[-2]["value"] == historical_score


def test_volatility_term_structure_watch_detects_curve_and_vvix_stress_without_lookahead():
    start = date(2025, 1, 1)
    dates = [(start + timedelta(days=index)).isoformat() for index in range(180)]
    calm_map = {
        "vix": [{"date": day, "close": 18 + math.sin(index / 8)} for index, day in enumerate(dates)],
        "vix3m": [
            {"date": day, "close": 21 + math.sin(index / 8)} for index, day in enumerate(dates)
        ],
        "vvix": [
            {"date": day, "close": 85 + math.sin(index / 6) * 2}
            for index, day in enumerate(dates)
        ],
    }
    stressed_map = json.loads(json.dumps(calm_map))
    for index in range(160, 180):
        stressed_map["vix"][index]["close"] += (index - 159) * 1.3
        stressed_map["vix3m"][index]["close"] += (index - 159) * 0.25
        stressed_map["vvix"][index]["close"] += (index - 159) * 2.0

    calm = volatility_term_structure_component_points(calm_map, limit=504)
    stressed = volatility_term_structure_component_points(stressed_map, limit=504)
    historical_score = stressed[-1]["value"]
    next_day = (start + timedelta(days=180)).isoformat()
    for key, close in (("vix", 90), ("vix3m", 35), ("vvix", 180)):
        stressed_map[key].append({"date": next_day, "close": close})
    extended = volatility_term_structure_component_points(stressed_map, limit=504)

    assert stressed[-1]["value"] > calm[-1]["value"]
    assert extended[-2]["value"] == historical_score


def test_market_breadth_watch_only_rises_when_equal_weight_lags():
    start = date(2025, 1, 1)
    dates = [(start + timedelta(days=index)).isoformat() for index in range(120)]
    weakening = {
        "spy": [{"date": day, "close": 100.0} for day in dates],
        "qqq": [{"date": day, "close": 100.0} for day in dates],
        "rsp": [
            {"date": day, "close": 100.0 if index < 95 else 100 - (index - 94)}
            for index, day in enumerate(dates)
        ],
        "qqew": [
            {"date": day, "close": 100.0 if index < 95 else 100 - (index - 94) * 1.2}
            for index, day in enumerate(dates)
        ],
    }
    broadening = json.loads(json.dumps(weakening))
    broadening["rsp"] = [
        {"date": day, "close": 100.0 if index < 95 else 100 + (index - 94)}
        for index, day in enumerate(dates)
    ]
    broadening["qqew"] = [
        {"date": day, "close": 100.0 if index < 95 else 100 + (index - 94) * 1.2}
        for index, day in enumerate(dates)
    ]

    weakening_points = us_market_breadth_component_points(weakening)
    broadening_points = us_market_breadth_component_points(broadening)

    assert weakening_points[-1]["value"] > 50
    assert broadening_points[-1]["value"] == 0.0


def test_broad_reinflation_watch_separates_rising_and_falling_commodity_baskets():
    start = date(2025, 1, 1)
    dates = [(start + timedelta(days=index)).isoformat() for index in range(140)]

    def basket(direction):
        return {
            "dbc": [
                {
                    "date": day,
                    "close": 25 + math.sin(index / 6) + direction * max(0, index - 115) * 0.35,
                }
                for index, day in enumerate(dates)
            ],
            "dba": [
                {
                    "date": day,
                    "close": 20 + math.sin(index / 7) + direction * max(0, index - 115) * 0.22,
                }
                for index, day in enumerate(dates)
            ],
        }

    rising = broad_reinflation_component_points(basket(1))
    falling = broad_reinflation_component_points(basket(-1))

    assert rising[-1]["value"] > falling[-1]["value"]


def test_precomputed_rolling_scores_match_point_in_time_calculation():
    start = date(2025, 1, 1)
    series = [
        {
            "date": (start + timedelta(days=index)).isoformat(),
            "close": 100 + index * 0.15 + math.sin(index / 5) * 4,
            "volume": None,
        }
        for index in range(180)
    ]

    equity_points = {point["date"]: point["value"] for point in equity_stress_component_points(series)}
    level_points = {
        point["date"]: point["value"] for point in level_and_change_component_points(series)
    }

    for index in (60, 100, 179):
        current_date = series[index]["date"]
        assert equity_points[current_date] == equity_stress_score_at(series, index)
        assert level_points[current_date] == level_and_change_score_at(series, index)


def test_series_quality_reports_basis_point_difference():
    reference = [
        {"date": "2026-07-15", "close": 4.13},
        {"date": "2026-07-16", "close": 4.16},
    ]
    candidate = [
        {"date": "2026-07-15", "close": 4.128},
        {"date": "2026-07-16", "close": 4.156},
    ]

    quality = compare_series_quality(reference, candidate)

    assert quality["overlapCount"] == 2
    assert quality["meanAbsoluteDifferenceBp"] == 0.3
    assert quality["maxAbsoluteDifferenceBp"] == 0.4


def test_market_data_eod_supplements_yahoo_cache_and_updates_history(tmp_path):
    data_file = tmp_path / "market_data.csv"
    metadata_file = tmp_path / "market_data_sources.json"
    history_file = tmp_path / "market-history-cache.json"
    data_file.write_text(
        "date,SPX,SOX,VIX,US10Y\n"
        "2026-08-28,100,200,15,4.70\n"
        "2026-08-31,101,198,14,4.75\n",
        encoding="utf-8",
    )
    metadata_file.write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "column": column,
                        "status": "ok",
                        "lastDate": "2026-08-31",
                    }
                    for column in ("SPX", "SOX", "VIX", "US10Y")
                ]
            }
        ),
        encoding="utf-8",
    )
    stale = {
        "spx": [{"date": "2026-08-28", "close": 100.0, "volume": 1}],
        "sox": [{"date": "2026-08-28", "close": 200.0, "volume": 1}],
        "vix": [{"date": "2026-08-28", "close": 15.0, "volume": 1}],
        "us10y": [{"date": "2026-08-28", "close": 4.7, "volume": 1}],
    }

    supplemented, statuses = supplement_yahoo_series_from_market_data(
        stale,
        {key: "yahoo" for key in stale},
        data_file,
        metadata_file,
    )

    assert {key: points[-1]["date"] for key, points in supplemented.items()} == {
        key: "2026-08-31" for key in stale
    }
    assert all(status.endswith("+market-data") for status in statuses.values())

    history_file.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "yahoo": {"spx": [{"date": "2020-01-02", "close": 80.0}]},
                "naver": {},
                "fred": {},
            }
        ),
        encoding="utf-8",
    )
    update_market_history_cache(
        supplemented,
        {"samsung": [{"date": "2026-08-31", "close": 100000.0}]},
        {"us2y": [{"date": "2026-08-31", "close": 4.3}]},
        history_file,
    )
    history = json.loads(history_file.read_text(encoding="utf-8"))

    assert history["yahoo"]["spx"][0]["date"] == "2020-01-02"
    assert history["yahoo"]["spx"][-1]["date"] == "2026-08-31"
    assert history["generatedAt"].endswith("KST")
