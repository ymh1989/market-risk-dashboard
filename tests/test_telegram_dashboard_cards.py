import json
import struct
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "render_telegram_dashboard_cards.py"
sys.path.insert(0, str(ROOT / "scripts"))

import render_telegram_dashboard_cards as renderer
import send_risk_news_digest as news_digest
import send_telegram_dashboard_cards as album_sender


def png_dimensions(path):
    payload = path.read_bytes()
    assert payload[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", payload[16:24])


def test_telegram_dashboard_cards_render_with_deep_links(tmp_path):
    subprocess.run(
        [sys.executable, str(SCRIPT), "--output-dir", str(tmp_path)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    sentiment = tmp_path / "market-sentiment.png"
    els_map = tmp_path / "els-issuance-hedge-map.png"
    market_direction = tmp_path / "market-direction.png"
    manifest = json.loads((tmp_path / "dashboard-cards.json").read_text(encoding="utf-8"))

    assert png_dimensions(sentiment) == (1080, 1350)
    assert png_dimensions(els_map) == (1080, 1350)
    direction_width, direction_height = png_dimensions(market_direction)
    assert direction_width == 1080 and direction_height >= 1350
    assert [card["id"] for card in manifest["cards"]] == [
        "sentiment",
        "els-issuance",
        "market-direction",
    ]
    assert manifest["cards"][0]["detailUrl"].endswith("#sentiment")
    assert manifest["cards"][1]["detailUrl"].endswith("#els-issuance")
    assert manifest["cards"][2]["detailUrl"].endswith("#summary")
    assert "<a href=" in manifest["albumCaptionHtml"]
    assert manifest["briefingType"] in {"morning-close", "market-close", "general"}
    assert manifest["basisLabel"] in manifest["albumCaptionHtml"]
    assert f"데이터 기준일: {manifest['asOf']}" in manifest["albumCaptionHtml"]
    assert f"시장 {manifest['marketGeneratedAt']}" in manifest["albumCaptionHtml"]
    assert f"ELS {manifest['elsGeneratedAt']}" in manifest["albumCaptionHtml"]
    assert f"방향성 {manifest['directionGeneratedAt']}" in manifest["albumCaptionHtml"]


def test_morning_card_explicitly_labels_previous_us_close():
    context = renderer.build_briefing_context(
        "2026-07-30",
        "2026-07-31 07:30 KST",
    )

    assert context["type"] == "morning-close"
    assert context["title"] == "리스크 대시보드 아침 브리핑"
    assert context["basisLabel"] == "전일 미국장 마감 반영"
    assert "기준일 2026-07-30" in context["detailLabel"]


def test_long_direction_header_uses_compact_basis_line():
    source = SCRIPT.read_text(encoding="utf-8")

    assert "def add_header(fig, eyebrow, title, briefing, compact=False, tight=False):" in source
    assert 'compact=True,' in source
    assert 'briefing, tight=True)' in source
    assert "f\"{briefing['basisLabel']} · {briefing['detailLabel']}\"" in source


def test_els_trajectory_uses_dashboard_smoothing_curve():
    points = [(0.0, 0.0), (20.0, 80.0), (40.0, 0.0), (60.0, 80.0), (80.0, 0.0)]
    smoothed = renderer.smooth_trajectory_points(points)
    path = renderer.curved_trajectory_path(points)

    assert smoothed[0] == points[0]
    assert smoothed[-1] == points[-1]
    assert smoothed[2] != points[2]
    assert renderer.PlotPath.CURVE4 in path.codes


def test_sentiment_movers_rank_absolute_daily_and_weekly_changes():
    dashboard = json.loads((ROOT / "data" / "risk-dashboard.json").read_text(encoding="utf-8"))
    timeseries = json.loads((ROOT / "data" / "market-risk-timeseries.json").read_text(encoding="utf-8"))
    market = next(section for section in dashboard["sections"] if section["id"] == "market")

    daily = renderer.top_indicator_sentiment_moves(market, timeseries, 1)
    weekly = renderer.top_indicator_sentiment_moves(market, timeseries, 5)

    assert len(daily) == 3
    assert len(weekly) == 3
    assert [abs(item["change"]) for item in daily] == sorted(
        (abs(item["change"]) for item in daily), reverse=True
    )
    assert [abs(item["change"]) for item in weekly] == sorted(
        (abs(item["change"]) for item in weekly), reverse=True
    )
    assert all(item["name"] for item in daily + weekly)


def test_sentiment_uses_published_close_and_does_not_duplicate_today():
    market = {"indicators": [{"id": "a", "name": "가", "weight": 1, "value": 60}]}
    timeseries = {"series": {"a": [{"date": "2026-12-21", "value": 40}, {"date": "2026-12-22", "value": 80}]},
                  "previousClose": {"indicators": {"a": {"value": 65}}}}
    points = renderer.build_sentiment_series(market, timeseries, "2026-12-22")
    assert len(points) == 2 and points[-1]["value"] == 40
    assert renderer.top_indicator_sentiment_moves(market, timeseries, 1)[0]["change"] == 5


def test_sentiment_axis_zooms_with_padding_without_clipping():
    lower, upper = renderer.sentiment_axis_bounds([22.4, 31.0, 54.2])

    assert lower <= 22.4
    assert upper >= 54.2
    assert 30 <= upper - lower < 100
    assert renderer.sentiment_axis_bounds([]) == (0, 100)


def test_sentiment_context_reports_recent_range_and_percentile():
    context = renderer.sentiment_context([{"value": 20}, {"value": 50}, {"value": 30}])

    assert context == {"low": 20.0, "high": 50.0, "percentile": 67}


def test_els_card_uses_one_month_trajectory_window():
    els_risk = json.loads((ROOT / "data" / "els-index-risk.json").read_text(encoding="utf-8"))
    issuance_map = els_risk["issuanceHedgeMap"]
    point_count = issuance_map["trajectoryWindows"]["oneMonthPoints"]

    for item in issuance_map["items"]:
        history = renderer.recent_trajectory(item, point_count)
        changes = renderer.trajectory_change(item, point_count)
        assert len(history) == point_count
        assert history[-1] == item["trajectory"][-1]
        assert changes["burden"] == history[-1]["hedgeBurdenScore"] - history[0]["hedgeBurdenScore"]


def test_els_card_renders_compact_trajectory_map_with_valid_points_only():
    issuance_map = {
        "trajectoryWindows": {"oneMonthPoints": 3},
        "items": [
            {
                "id": "spx",
                "label": "SPX",
                "trajectory": [
                    {"date": "2026-09-11", "opportunityScore": 20, "hedgeBurdenScore": 30},
                    {"date": "2026-09-12", "opportunityScore": None, "hedgeBurdenScore": 35},
                    {"date": "2026-09-15", "opportunityScore": 25, "hedgeBurdenScore": 40},
                ],
            },
            {
                "id": "kospi200",
                "label": "KOSPI200",
                "trajectory": [
                    {"date": "2026-09-11", "opportunityScore": -1, "hedgeBurdenScore": 20},
                    {"date": "2026-09-15", "opportunityScore": 58, "hedgeBurdenScore": 66},
                ],
            },
        ],
    }

    series = renderer.els_trajectory_series(issuance_map)

    assert [item["id"] for item in series] == ["spx", "kospi200"]
    assert series[0]["points"] == [
        {"date": "2026-09-11", "opportunityScore": 20.0, "hedgeBurdenScore": 30.0},
        {"date": "2026-09-15", "opportunityScore": 25.0, "hedgeBurdenScore": 40.0},
    ]
    assert series[1]["points"] == [
        {"date": "2026-09-15", "opportunityScore": 58.0, "hedgeBurdenScore": 66.0}
    ]

    renderer.configure_font()
    fig = renderer.plt.figure(figsize=(renderer.WIDTH_PX / renderer.DPI, renderer.HEIGHT_PX / renderer.DPI))
    axis = renderer.render_compact_els_trajectory_map(fig, issuance_map)
    assert axis.get_xlim() == pytest.approx((0, 100))
    assert axis.get_ylim() == pytest.approx((0, 100))
    assert list(axis.get_xticks()) == [0, 50, 100]
    assert len(axis.patches) >= 2
    renderer.plt.close(fig)


def test_els_current_point_labels_spread_nearby_indices_and_stay_bounded():
    series = [
        {"id": "spx", "points": [{"opportunityScore": 9, "hedgeBurdenScore": 8}]},
        {"id": "sx5e", "points": [{"opportunityScore": 11, "hedgeBurdenScore": 10}]},
        {"id": "hscei", "points": [{"opportunityScore": 7, "hedgeBurdenScore": 12}]},
        {"id": "kospi200", "points": [{"opportunityScore": 95, "hedgeBurdenScore": 98}]},
    ]

    positions = renderer.els_current_label_positions(series)
    clustered = sorted(positions[item_id] for item_id in ("spx", "sx5e", "hscei"))

    assert all(right - left >= 6.5 for left, right in zip(clustered, clustered[1:]))
    assert all(3.5 <= value <= 96.5 for value in positions.values())


def test_els_card_reserves_separate_identity_sparkline_and_return_columns():
    source = SCRIPT.read_text(encoding="utf-8")

    assert "render_compact_els_trajectory_map(fig, issuance_map)" in source
    assert 'fig.add_axes([0.11, 0.535, 0.80, 0.189]' in source
    assert 'fig.add_axes([0.215, center_y - 0.020, 0.12, 0.040]' in source
    assert 'return_positions[column_index]' in source
    assert '고점 대비\\n252D 종가' in source
    assert 'f"{date_label} · {score_detail}"' in source


def test_els_index_rows_keep_requested_order_returns_and_volatility_sources():
    price_rows = [
        {
            "date": (datetime(2025, 12, 1) + timedelta(days=offset)).strftime("%Y-%m-%d"),
            "close": 100 + offset,
        }
        for offset in range(200)
    ]
    indices = []
    issuance_items = []
    for item_id, label in (
        ("kospi200", "KOSPI200"),
        ("hscei", "HSCEI"),
        ("nky", "NKY"),
        ("sx5e", "SX5E"),
        ("spx", "SPX"),
    ):
        indices.append(
            {
                "id": item_id,
                "label": label,
                "lastDate": price_rows[-1]["date"],
                "metrics": {
                    "return1dPct": 1.2,
                    "return1wPct": 2.3,
                    "returnMtdPct": 3.4,
                    "returnYtdPct": 4.5,
                    "return3mPct": 5.6,
                    "return6mPct": 6.7,
                    "realizedVol20dPct": 22.2,
                },
                "sixMonthPriceSeries": price_rows,
            }
        )
        issuance_items.append(
            {
                "id": item_id,
                "label": label,
                "stance": "선별발행",
                "tone": "watch",
                "opportunityScore": 55.0,
                "hedgeBurdenScore": 44.0,
                "metrics": {"return1dPct": 99.0},
            }
        )
    els_risk = {"indices": indices, "issuanceHedgeMap": {"items": issuance_items}}
    hmm_regime = {
        "indices": [
            {"id": "spx", "volSource": "VIX", "metrics": {"volProxy": 17.2}},
            {"id": "sx5e", "volSource": "VIX", "metrics": {"volProxy": 19.9}},
            {"id": "kospi200", "volSource": "VKOSPI", "metrics": {"volProxy": 45.63}},
        ]
    }

    rows = renderer.build_els_index_rows(els_risk, hmm_regime)

    assert [row["id"] for row in rows] == ["spx", "sx5e", "nky", "hscei", "kospi200"]
    assert rows[0]["returns"] == {
        "return1dPct": 1.2,
        "return1wPct": 2.3,
        "returnMtdPct": 3.4,
        "returnYtdPct": 4.5,
        "return3mPct": 5.6,
        "return6mPct": 6.7,
    }
    assert rows[0]["volatility"]["label"] == "VIX"
    assert rows[0]["volatility"]["value"] == pytest.approx(17.2)
    assert rows[1]["volatility"] == {
        "label": "실현 20D",
        "value": 22.2,
        "suffix": "%",
        "tone": "muted",
    }
    assert rows[-1]["volatility"]["label"] == "VKOSPI"
    assert rows[-1]["volatility"]["value"] == pytest.approx(45.63)


def test_els_period_returns_use_missing_marker_instead_of_zero():
    index = {
        "metrics": {},
        "series": [
            {"date": "2026-01-02", "close": 100.0},
            {"date": "2026-01-05", "close": 102.0},
        ],
    }

    returns = renderer.els_period_returns(index)

    assert returns["return1dPct"] == pytest.approx(2.0)
    assert returns["return1wPct"] is None
    assert returns["return6mPct"] is None
    assert renderer.format_els_return(None) == "–"


@pytest.mark.parametrize("drawdown, expected", [(-25.82, -25.82), (0.0, 0.0), (None, None), ("", None), (float("nan"), None)])
def test_els_drawdown_uses_published_metric_not_short_sparkline(drawdown, expected):
    payload = {"indices": [{
        "id": "spx", "label": "SPX", "lastDate": "2026-10-06",
        "metrics": {"drawdown252dPct": drawdown},
        "sixMonthPriceSeries": [{"date": "2026-10-05", "close": 100.0}, {"date": "2026-10-06", "close": 90.0}],
    }]}
    rows = renderer.build_els_index_rows(payload)
    assert rows[0]["drawdown252dPct"] == expected
    assert rows[0]["returns"]["return1dPct"] == pytest.approx(-10.0)


def test_market_direction_uses_yield_basis_points_and_persistence():
    rows = [{"date": f"2026-07-{day:02d}", "close": 3.0 + day * 0.01} for day in range(1, 22)]
    payload = {
        "metadata": {"rate": {"frequency": "daily"}},
        "series": {"rate": rows},
    }
    item = renderer.analyze_market_trend(
        {"id": "rate", "label": "테스트 금리", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
        payload,
    )

    assert item["one_day_change"] == pytest.approx(1.0)
    assert item["one_week_change"] == pytest.approx(5.0)
    assert item["one_month_change"] == pytest.approx(20.0)
    assert item["direction"] == "up"
    assert item["persistent"] is True
    assert item["direction_label"] == "금리 상승 지속"
    assert item["latest_label"] == "07.21 마감"


def test_market_direction_uses_fresh_live_snapshot_and_kst_observation_date():
    rows = [{"date": f"2026-07-{day:02d}", "close": 3.0 + day * 0.01} for day in range(1, 22)]
    payload = {
        "generatedAt": "2026-07-22 14:00:00 KST",
        "metadata": {"rate": {"frequency": "daily"}},
        "series": {"rate": rows},
        "liveSnapshots": {
            "rate": {
                "date": "2026-07-22",
                "observedAt": "2026-07-22T00:30:00-04:00",
                "close": 3.5,
                "previousClose": 3.21,
                "marketStatus": "OPEN",
                "isProvisional": True,
                "fetchStatus": "live",
            }
        },
    }

    item = renderer.analyze_market_trend(
        {"id": "rate", "label": "테스트 금리", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
        payload,
    )

    assert item["latest"]["close"] == pytest.approx(3.5)
    assert item["one_day_change"] == pytest.approx(29.0)
    assert item["one_week_change"] == pytest.approx(33.0)
    assert item["one_month_change"] == pytest.approx(48.0)
    assert item["latest_label"] == "07.22 장중"


def test_market_direction_does_not_present_cache_fallback_as_live():
    rows = [{"date": "2026-07-20", "close": 3.1}, {"date": "2026-07-21", "close": 3.2}]
    payload = {
        "metadata": {"rate": {"frequency": "daily"}},
        "series": {"rate": rows},
        "liveSnapshots": {
            "rate": {
                "date": "2026-07-22",
                "observedAt": "2026-07-22T15:30:00+09:00",
                "close": 3.5,
                "marketStatus": "OPEN",
                "isProvisional": True,
                "fetchStatus": "cache_fallback: timeout",
            }
        },
    }

    item = renderer.analyze_market_trend(
        {"id": "rate", "label": "테스트 금리", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
        payload,
    )

    assert item["latest"]["close"] == pytest.approx(3.2)
    assert item["latest_label"] == "07.21 마감"


def test_market_direction_keeps_confirmed_closes_for_morning_briefing():
    payload = {
        "metadata": {"rate": {"frequency": "daily"}},
        "series": {
            "rate": [
                {"date": "2026-07-20", "close": 3.1},
                {"date": "2026-07-21", "close": 3.2},
            ]
        },
        "liveSnapshots": {
            "rate": {
                "date": "2026-07-22",
                "observedAt": "2026-07-22T07:25:00+09:00",
                "close": 3.5,
                "marketStatus": "OPEN",
                "isProvisional": True,
                "fetchStatus": "live",
            }
        },
    }

    item = renderer.analyze_market_trend(
        {"id": "rate", "label": "테스트 금리", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
        payload,
        use_live_snapshots=False,
    )

    assert item["latest"]["close"] == pytest.approx(3.2)
    assert item["latest_label"] == "07.21 마감"


def test_market_direction_labels_weekly_series_as_publication():
    payload = {
        "metadata": {"scfi": {"frequency": "weekly"}},
        "series": {
            "scfi": [
                {"date": "2026-08-07", "close": 3200.0},
                {"date": "2026-08-14", "close": 3355.24},
            ]
        },
    }

    item = renderer.analyze_market_trend(
        {"id": "scfi", "label": "SCFI", "type": "index", "up": "운임 상승", "down": "운임 하락"},
        payload,
    )

    assert item["latest_label"] == "08.14 발표"
    assert item["one_day_change"] is None


def test_market_direction_includes_krw_and_japan_rate_rows():
    definitions = {
        item["id"]: item
        for group in renderer.MARKET_TREND_GROUPS
        for item in group["items"]
    }

    assert definitions["usdkrw_naver"]["label"] == "원/달러"
    assert definitions["usdkrw_naver"]["up"] == "원화 약세"
    assert definitions["jp10y_naver"]["label"] == "일본 10년"
    assert definitions["jp10y_naver"]["type"] == "yield"
    assert definitions["btc"]["label"] == "비트코인"
    assert definitions["btc"]["type"] == "krw_price"


def test_european_bond_spread_uses_bp_even_at_zero_or_negative_yields():
    definitions = {item["id"]: item for group in renderer.MARKET_TREND_GROUPS for item in group["items"]}
    assert definitions["fr10y_naver"]["type"] == "yield"
    assert definitions["de10y_naver"]["type"] == "yield"
    assert definitions["fr_de_10y_spread"]["type"] == "spread"
    assert renderer.format_market_trend_value(1.372, "spread") == "+137.2bp"
    assert renderer.format_market_trend_change(7.3, "spread") == "+7.3bp"
    for asset_type in ("yield", "spread"):
        assert renderer.market_trend_change([{"close": 0}, {"close": -0.05}], 1, asset_type) == pytest.approx(-5)
        assert renderer.market_one_day_change([
            {"close": 0}, {"close": 0.03, "previousClose": 0, "_usesLiveSnapshot": True}
        ], asset_type) == pytest.approx(3)


def test_market_direction_uses_bitcoin_live_snapshot_and_compact_krw_price():
    payload = {
        "generatedAt": "2026-08-20 18:05:00 KST",
        "metadata": {"btc": {"frequency": "daily"}},
        "series": {
            "btc": [
                {"date": "2026-08-18", "close": 90_933_000.0},
                {"date": "2026-08-19", "close": 95_347_000.0},
            ]
        },
        "liveSnapshots": {
            "btc": {
                "date": "2026-08-20",
                "observedAt": "2026-08-20T09:02:22.626Z",
                "close": 98_800_000.0,
                "previousClose": 95_347_000.0,
                "marketStatus": "OPEN",
                "priceDataType": "INDICATIVE",
                "displayStatus": "24시간 거래",
                "isProvisional": True,
                "fetchStatus": "naver-crypto",
            }
        },
    }

    item = renderer.analyze_market_trend(
        {
            "id": "btc",
            "label": "비트코인",
            "type": "krw_price",
            "up": "가격 상승",
            "down": "가격 하락",
        },
        payload,
    )

    assert item["latest"]["close"] == pytest.approx(98_800_000.0)
    assert item["one_day_change"] == pytest.approx(3.6215088)
    assert item["latest_label"] == "08.20 24시간"
    assert renderer.format_market_trend_value(item["latest"]["close"], item["type"]) == "9,880만원"


def test_market_direction_uses_one_shared_three_month_header():
    source = SCRIPT.read_text(encoding="utf-8")

    assert source.count('"최근 약 3개월 흐름"') == 1
    assert '("지표", 0.08, "left")' in source
    assert 'group["label"], 13.5, "blue", "bold"' in source


def test_market_direction_reserves_bottom_space_for_last_row_and_footer():
    group_item_counts = [len(group["items"]) for group in renderer.MARKET_TREND_GROUPS]
    layout_scale = renderer.market_direction_height(sum(group_item_counts), len(group_item_counts)) / renderer.HEIGHT_PX
    current_top = 0.700
    row_height = 0.031 / layout_scale
    group_header_height = 0.025 / layout_scale
    group_gap = 0.0015 / layout_scale

    for item_count in group_item_counts[:-1]:
        row_top = current_top - group_header_height
        current_top = row_top - item_count * row_height - group_gap
    last_row_y = current_top - group_header_height - (group_item_counts[-1] - 1) * row_height

    assert last_row_y - row_height >= 0.070


def test_group_band_uses_exact_bounds_without_panel_padding():
    fig = renderer.plt.figure()
    patch = renderer.add_band(fig, 0.1, 0.2, 0.6, 0.018)

    assert patch.get_y() == pytest.approx(0.2)
    assert patch.get_height() == pytest.approx(0.018)
    assert patch.get_boxstyle().pad == pytest.approx(0)
    renderer.plt.close(fig)


def test_signed_values_use_one_positive_green_negative_red_rule_across_cards():
    assert renderer.COLORS["quote_positive"] == "#00A651"
    assert renderer.COLORS["quote_negative"] == "#E53935"
    assert '"+ 초록 · - 빨강"' in SCRIPT.read_text(encoding="utf-8")
    assert renderer.signed_value_tone(2.5) == "quote_positive"
    assert renderer.signed_value_tone(-2.5) == "quote_negative"
    assert renderer.signed_value_tone(0.0) == "muted"
    assert renderer.market_quote_tone(4.2) == "quote_positive"
    assert renderer.market_quote_tone(-4.2) == "quote_negative"
    assert renderer.market_direction_visual({"one_month_change": 4.2}) == "quote_positive"
    assert renderer.market_direction_visual({"one_month_change": -4.2}) == "quote_negative"
    assert renderer.market_direction_label_tone({"direction": "up"}) == "quote_positive"
    assert renderer.market_direction_label_tone({"direction": "down"}) == "quote_negative"
    assert renderer.market_direction_label_tone({"direction": "flat"}) == "muted"


def test_els_returns_follow_web_colors_and_month_end_contract():
    assert renderer.els_return_tone(1) == "red"
    assert renderer.els_return_tone(-1) == "blue"
    assert renderer.els_return_tone(None) == "muted"
    assert renderer.format_els_return(1.23) == "+1.23%"
    assert renderer.format_els_return(0) == "0.00%"
    prices = [{"date": "2025-11-28", "close": 100}, {"date": "2025-12-31", "close": 110},
              {"date": "2026-02-27", "close": 120}, {"date": "2026-03-02", "close": 160},
              {"date": "2026-05-31", "close": 132}]
    result = renderer.els_period_returns({"sixMonthPriceSeries": prices})
    assert result["return3mPct"] == pytest.approx(10)
    assert result["return6mPct"] == pytest.approx(32)
    assert result["returnYtdPct"] == pytest.approx(20)
    assert renderer.els_period_returns({"sixMonthPriceSeries": prices[2:]})["returnYtdPct"] is None


def test_direction_never_overwrites_confirmed_close_with_old_snapshot():
    payload = {"generatedAt": "2026-10-13 09:00:00 KST",
               "series": {"us10y_naver": [{"date": "2026-10-09", "close": 5.244}]},
               "liveSnapshots": {"us10y_naver": {"date": "2026-10-09", "close": 5.242,
                   "observedAt": "2026-10-09T17:01:34-04:00", "isProvisional": True, "fetchStatus": "live"}}}
    rows = renderer.market_trend_rows({"id": "us10y_naver", "type": "yield"}, payload)
    assert rows[-1]["close"] == 5.244
    assert "_usesLiveSnapshot" not in rows[-1]


def test_sentiment_and_hedge_changes_use_color_and_non_color_symbols():
    assert renderer.sentiment_move_visual(2.5) == ("quote_positive", "개선")
    assert renderer.sentiment_move_visual(-2.5) == ("quote_negative", "악화")
    assert renderer.sentiment_move_visual(0.0) == ("muted", "보합")
    assert renderer.burden_change_visual(1.2) == ("quote_positive", "+1.2p")
    assert renderer.burden_change_visual(-1.2) == ("quote_negative", "-1.2p")


def test_sentiment_card_explains_rising_and_falling_values():
    source = SCRIPT.read_text(encoding="utf-8")

    assert '"값 상승", 12.5, "quote_positive"' in source
    assert '"= 시장 심리 개선(Risk-on)  ·"' in source
    assert '"값 하락", 12.5, "quote_negative"' in source
    assert '"= 시장 심리 악화(Risk-off)"' in source


def test_telegram_album_multipart_contains_three_attached_photos(tmp_path):
    card_paths = [tmp_path / "sentiment.png", tmp_path / "els.png", tmp_path / "direction.png"]
    card_paths[0].write_bytes(b"sentiment-card")
    card_paths[1].write_bytes(b"els-card")
    card_paths[2].write_bytes(b"direction-card")
    media = album_sender.build_media_payload(card_paths, "<b>요약</b>")
    body, content_type = album_sender.build_multipart_body(
        "-12345", media, card_paths, boundary="test-boundary"
    )

    assert content_type == "multipart/form-data; boundary=test-boundary"
    assert body.count(b"attach://card") == 3
    assert b'name="card0"' in body
    assert b'name="card1"' in body
    assert b'name="card2"' in body
    assert b"sentiment-card" in body
    assert b"els-card" in body
    assert b"direction-card" in body
    assert media[0]["parse_mode"] == "HTML"
    assert "caption" not in media[1]
    assert "caption" not in media[2]


def test_single_telegram_photo_multipart_contains_caption_and_image(tmp_path):
    card_path = tmp_path / "direction.png"
    card_path.write_bytes(b"direction-card")

    body, content_type = album_sender.build_photo_multipart_body(
        "-12345",
        card_path,
        "<b>방향성</b>",
        boundary="test-boundary",
    )

    assert content_type == "multipart/form-data; boundary=test-boundary"
    assert b'name="chat_id"' in body
    assert b'name="caption"' in body
    assert b'name="parse_mode"' in body
    assert b'name="photo"; filename="direction.png"' in body
    assert "<b>방향성</b>".encode() in body
    assert b"direction-card" in body


def test_public_dashboard_bundle_uses_deployed_data_and_cache_busting(tmp_path, monkeypatch):
    generated_at = "2026-07-21 15:35 KST"
    payloads = {
        "risk-dashboard.json": {"metadata": {"generatedAt": generated_at, "asOf": "2026-07-21"}},
        "market-risk-timeseries.json": {"generatedAt": "2026-07-21 15:35:20 KST"},
        "ml-risk-signal.json": {"generatedAt": "2026-07-21 15:53 KST"},
        "els-index-risk.json": {"generatedAt": "2026-07-21 15:37 KST"},
        "hmm-regime.json": {"generatedAt": "2026-07-21 15:37 KST"},
        "naver-marketindex-history.json": {
            "generatedAt": "2026-07-21 15:35:10 KST",
            "metadata": {},
            "series": {},
        },
        "pipeline-status.json": {
            "generatedAt": "2026-07-21 15:53:21 KST",
            "current": {
                "status": "success",
                "dashboardGeneratedAt": generated_at,
                "dataAsOf": "2026-07-21",
            },
            "artifacts": [
                {"id": "ml", "generatedAt": "2026-07-21 15:53 KST"},
                {"id": "els", "generatedAt": "2026-07-21 15:37 KST"},
                {"id": "hmm", "generatedAt": "2026-07-21 15:37 KST"},
            ],
        },
    }
    requested_urls = []

    def fake_fetch(url):
        requested_urls.append(url)
        return payloads[Path(urlsplit(url).path).name]

    monkeypatch.setattr(album_sender, "fetch_json_url", fake_fetch)
    paths, source = album_sender.fetch_public_dashboard_bundle(
        "https://example.com/dashboard/",
        tmp_path,
        attempts=1,
        retry_seconds=0,
    )

    assert json.loads(paths["dashboard"].read_text(encoding="utf-8"))["metadata"]["generatedAt"] == generated_at
    assert source["marketGeneratedAt"] == generated_at
    assert len(requested_urls) == len(album_sender.PUBLIC_DATA_FILES)
    assert all("telegram=" in url for url in requested_urls)


def test_public_dashboard_bundle_rejects_mixed_deployment_times():
    payloads = {
        "dashboard": {"metadata": {"generatedAt": "2026-07-21 08:30 KST"}},
        "pipeline": {
            "current": {
                "status": "success",
                "dashboardGeneratedAt": "2026-07-21 15:35 KST",
            },
            "artifacts": [],
        },
        "ml": {},
        "els": {},
        "hmm": {},
    }

    with pytest.raises(RuntimeError, match="시장 데이터 시각 불일치"):
        album_sender.validate_public_payloads(payloads)


def test_news_and_dashboard_album_use_configured_delivery_times(monkeypatch):
    monkeypatch.setenv("NEWS_DIGEST_TIMES", "08:30,12:30,16:10")
    monkeypatch.setenv("NEWS_DIGEST_DASHBOARD_CARDS_ENABLED", "true")
    monkeypatch.setenv("NEWS_DIGEST_DASHBOARD_CARD_TIMES", "08:30,16:10")

    assert news_digest.scheduled_times() == [(8, 30), (12, 30), (16, 10)]
    assert news_digest.should_send_dashboard_cards(datetime(2026, 7, 21, 8, 30, tzinfo=news_digest.KST))
    assert not news_digest.should_send_dashboard_cards(datetime(2026, 7, 21, 12, 30, tzinfo=news_digest.KST))
    assert news_digest.should_send_dashboard_cards(datetime(2026, 7, 21, 16, 10, tzinfo=news_digest.KST))



def test_afternoon_album_requires_completed_full_update(monkeypatch):
    monkeypatch.setenv("LOCAL_MARKET_UPDATE_FULL_TIMES", "15:35")
    sent_at = datetime(2026, 8, 19, 16, 10, tzinfo=news_digest.KST)

    with pytest.raises(RuntimeError, match="15:35 전체 갱신 결과"):
        album_sender.validate_scheduled_briefing_manifest(
            {
                "asOf": "2026-08-19",
                "marketGeneratedAt": "2026-08-19 12:32 KST",
                "briefingType": "intraday",
            },
            sent_at,
        )

    album_sender.validate_scheduled_briefing_manifest(
        {
            "asOf": "2026-08-19",
            "marketGeneratedAt": "2026-08-19 15:56 KST",
            "briefingType": "intraday",
        },
        sent_at,
    )


def test_morning_album_accepts_previous_close_from_same_day_batch():
    manifest = {
        "asOf": "2026-07-30",
        "marketGeneratedAt": "2026-07-31 07:30 KST",
        "briefingType": "morning-close",
    }

    album_sender.validate_scheduled_briefing_manifest(
        manifest,
        datetime(2026, 7, 31, 8, 30, tzinfo=news_digest.KST),
    )


def test_morning_album_rejects_same_day_market_basis():
    manifest = {
        "asOf": "2026-07-31",
        "marketGeneratedAt": "2026-07-31 07:30 KST",
        "briefingType": "general",
    }

    with pytest.raises(RuntimeError, match="발송 당일보다 이전"):
        album_sender.validate_scheduled_briefing_manifest(
            manifest,
            datetime(2026, 7, 31, 8, 30, tzinfo=news_digest.KST),
        )


def test_morning_album_rejects_stale_batch():
    manifest = {
        "asOf": "2026-07-29",
        "marketGeneratedAt": "2026-07-30 07:30 KST",
        "briefingType": "morning-close",
    }

    with pytest.raises(RuntimeError, match="오늘 생성된 7:30 시장 배치"):
        album_sender.validate_scheduled_briefing_manifest(
            manifest,
            datetime(2026, 7, 31, 8, 30, tzinfo=news_digest.KST),
        )
