import json
import math
import pathlib
import re
from datetime import date, timedelta


ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "data" / "risk-dashboard.json"
INDEX_FILE = ROOT / "index.html"
TIMESERIES_FILE = ROOT / "data" / "market-risk-timeseries.json"
MARKET_INDEX_CACHE_FILE = ROOT / "data" / "naver-marketindex-history.json"
BACKTEST_FILE = ROOT / "data" / "market-risk-backtest.json"
STRESS_FILE = ROOT / "data" / "market-stress-episodes.json"
ELS_FILE = ROOT / "data" / "els-index-risk.json"
BREADTH_FILE = ROOT / "data" / "kospi-breadth.json"
KB_MARKET_FUNDS_FILE = ROOT / "data" / "kb-market-funds.json"
DRAM_SPOT_FILE = ROOT / "data" / "dram-spot-prices.json"
STYLES_FILE = ROOT / "src" / "styles.css"
APP_FILE = ROOT / "src" / "app.js"
TARGETS_FILE = ROOT / "src" / "kospi_risk" / "targets.py"
PIPELINE_STATUS_FILE = ROOT / "data" / "pipeline-status.json"
DATA_QUALITY_FILE = ROOT / "data" / "data-quality.json"
SNOW_LAB_FILE = ROOT / "snow-lab.html"
SNOW_LAB_STYLE_FILE = ROOT / "src" / "snow-lab.css"
SNOW_LAB_SCRIPT_FILE = ROOT / "src" / "snow-lab.js"
OCEAN_LAB_SCRIPT_FILE = ROOT / "src" / "ocean-lab.js"
OBSTACLE_WAVE_SCRIPT_FILE = ROOT / "src" / "obstacle-wave-lab.js"
FOREST_LAB_SCRIPT_FILE = ROOT / "src" / "forest-lab.js"
WEBGL_FLUID_FILE = ROOT / "src" / "vendor" / "webgl-fluid.mjs"
WEBGL_FLUID_LICENSE_FILE = ROOT / "src" / "vendor" / "webgl-fluid.LICENSE"
WEBGL_FLUID_ORIGIN_LICENSE_FILE = ROOT / "src" / "vendor" / "webgl-fluid-origin.LICENSE"
THREE_MODULE_FILE = ROOT / "src" / "vendor" / "three.module.min.js"
THREE_CORE_FILE = ROOT / "src" / "vendor" / "three.core.min.js"
THREE_LICENSE_FILE = ROOT / "src" / "vendor" / "three.LICENSE"


def clamp_score(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return min(100, max(0, number))


def weighted_score(indicators):
    active = [indicator for indicator in indicators if float(indicator.get("weight", 0)) > 0]
    weight_total = sum(float(indicator["weight"]) for indicator in active)
    if not active or weight_total <= 0:
        return 0
    weighted_total = sum(clamp_score(indicator["value"]) * float(indicator["weight"]) for indicator in active)
    return round((weighted_total / weight_total) * 10) / 10


def pick_level(score, thresholds):
    safe_score = clamp_score(score)
    for threshold in thresholds:
        if safe_score >= threshold["min"] and safe_score < threshold["max"]:
            return threshold
    return thresholds[-1]


def assert_observation_journal_scores(item, indicators_by_id):
    """표시 기여도의 반올림 오차와 실제 점수 계산 오류를 구분합니다."""
    context = f"관찰일지 {item['id']}"
    components = item["components"]
    assert components, f"{context}: 구성항목이 없습니다"
    ids = [component["id"] for component in components]
    assert len(ids) == len(set(ids)), f"{context}: 구성항목이 중복됩니다"
    weighted_values = []
    weights = []
    for component in components:
        component_id = component["id"]
        detail = f"{context} / {component_id}"
        assert component_id in indicators_by_id, f"{detail}: 원천 지표가 없습니다"
        value = float(indicators_by_id[component_id]["value"])
        weight = float(component["weight"])
        assert math.isfinite(value) and 0 <= value <= 100, f"{detail}: 원점수 범위 오류"
        assert math.isfinite(weight) and 0 < weight <= 1, f"{detail}: 가중치 범위 오류"
        expected_value = round(value, 1)
        assert math.isclose(float(component["value"]), expected_value, rel_tol=0, abs_tol=1e-9), (
            f"{detail}: 원점수 불일치 · 표시 {component['value']} · 기대 {expected_value}"
        )
        expected_contribution = round(value * weight, 2)
        assert math.isclose(
            float(component["contribution"]), expected_contribution, rel_tol=0, abs_tol=1e-9
        ), f"{detail}: 기여도 불일치 · 표시 {component['contribution']} · 기대 {expected_contribution}"
        weights.append(weight)
        weighted_values.append(value * weight)
    assert math.isclose(math.fsum(weights), 1.0, rel_tol=0, abs_tol=1e-9), (
        f"{context}: 가중치 합계 오류 · {math.fsum(weights)}"
    )
    score = float(item["score"])
    assert math.isfinite(score) and 0 <= score <= 100, f"{context}: 합계 점수 범위 오류"
    assert math.isclose(score, round(score, 1), rel_tol=0, abs_tol=1e-9), (
        f"{context}: 합계 점수는 소수 첫째 자리까지 표시해야 합니다"
    )
    # 기여도 표시값을 재합산하지 않습니다. 합계의 0.1점 반올림과 부동소수점 오차만 허용합니다.
    expected_total = math.fsum(weighted_values)
    assert abs(expected_total - score) <= 0.05 + 1e-9, (
        f"{context}: 합계 점수 불일치 · 표시 {score} · 원점수 가중합 {expected_total:.10f}"
    )


def test_dashboard_contract():
    dashboard = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    timeseries = json.loads(TIMESERIES_FILE.read_text(encoding="utf-8"))
    market_index_cache = json.loads(MARKET_INDEX_CACHE_FILE.read_text(encoding="utf-8"))
    backtest = json.loads(BACKTEST_FILE.read_text(encoding="utf-8"))
    stress = json.loads(STRESS_FILE.read_text(encoding="utf-8"))
    els_risk = json.loads(ELS_FILE.read_text(encoding="utf-8"))
    dram_spot = json.loads(DRAM_SPOT_FILE.read_text(encoding="utf-8"))
    assert dashboard["metadata"]["title"] == "통합 리스크 모니터링 대시보드"
    assert any(section["id"] == "market" and section["status"] == "active" for section in dashboard["sections"])
    assert any(section["id"] == "credit" and section["status"] == "planned" for section in dashboard["sections"])
    assert any(section["id"] == "liquidity" and section["status"] == "planned" for section in dashboard["sections"])

    for section in dashboard["sections"]:
        assert len(section["model"]["thresholds"]) >= 4, f"{section['id']} should define risk thresholds"
        assert isinstance(section["indicators"], list), f"{section['id']} should expose indicators array"

    market = next(section for section in dashboard["sections"] if section["id"] == "market")
    market_score = weighted_score(market["indicators"])
    market_level = pick_level(market_score, market["model"]["thresholds"])
    market_weights = sum(float(indicator["weight"]) for indicator in market["indicators"])

    assert len(market["indicators"]) >= 12
    assert abs(market_weights - 1.0) < 0.001
    assert market["model"]["aggregation"] == "weightedAverage"
    assert market["model"]["normalization"]["zScoreMapping"] == "normalCDF"
    assert market["model"]["normalization"]["robustZScore"] == "median/MAD"
    assert any(
        reference["url"].startswith("https://www.bok.or.kr/")
        and "FSI/FVI" in reference["label"]
        for reference in market["model"]["references"]
    )
    assert len(market.get("groupScores", [])) >= 5
    assert market_level["label"] in {"정상", "관심", "주의", "경고"}
    assert len(sorted(market["indicators"], key=lambda indicator: indicator["value"], reverse=True)[:3]) == 3
    assert any(indicator["id"] == "global_ai_semiconductor_stress" for indicator in market["indicators"])
    assert any(indicator["id"] == "korea_ai_semiconductor_concentration" for indicator in market["indicators"])
    assert any(indicator["id"] == "foreign_ownership_pressure" for indicator in market["indicators"])
    assert any(indicator["id"] == "trading_activity_heat" for indicator in market["indicators"])
    assert any(indicator["id"] == "global_credit_proxy_stress" for indicator in market["indicators"])
    assert any(indicator["id"] == "shipping_cost_pressure" for indicator in market["indicators"])
    assert any(indicator["id"] == "china_demand_fx_stress" for indicator in market["indicators"])
    assert any(indicator["id"] == "energy_import_cost_pressure" for indicator in market["indicators"])
    observations = [indicator for indicator in market["indicators"] if indicator.get("role") == "observation"]
    expected_observations = {
        "yen_carry_unwind_watch",
        "korea_us_rate_fx_watch",
        "japan_us_rate_spread_watch",
        "france_germany_spread_watch",
        "volatility_term_structure_watch",
        "us_market_breadth_watch",
        "broad_reinflation_watch",
        "m7_credit_stress_proxy",
        "kb_domestic_funding_watch",
    }
    if dram_spot["qualityChecks"]["scoreStatus"] == "ready":
        expected_observations.add("dram_spot_cycle_watch")
    optional_watch_ids = {"domestic_corporate_funding_watch", "us_real_yield_watch", "usd_short_funding_watch"}
    # 코드 배포 직후 첫 갱신 전에는 직전 게시본에 원유 원장이 없습니다.
    snapshot = json.loads((ROOT / "data/market-risk-snapshot.json").read_text(encoding="utf-8"))
    if "brent_future" in snapshot.get("marketWatchSources", {}):
        optional_watch_ids.add("brent_wti_spread_watch")
    raw_watch = market.get("rawObservationCards", [])
    raw_watch_ids = {item["id"] for item in raw_watch}
    assert raw_watch_ids <= optional_watch_ids
    assert all(item["value"] is None and item["weight"] == 0 for item in raw_watch)
    expected_observations.update(optional_watch_ids - raw_watch_ids)
    assert {indicator["id"] for indicator in observations} == expected_observations
    assert all(float(indicator["weight"]) == 0 for indicator in observations)
    assert len(market["observationJournal"]) == 6
    assert {item["id"] for item in market["observationJournal"]} == {
        "ai-roi",
        "geopolitics-reinflation",
        "macro-rates",
        "flow-deleveraging",
        "domestic-funding-leverage",
        "china-memory-capex",
    }
    assert next(
        item for item in market["observationJournal"] if item["id"] == "china-memory-capex"
    )["score"] is None
    timeseries_ids = set(timeseries["series"])
    scored_journal_items = [
        item for item in market["observationJournal"] if item["score"] is not None
    ]
    indicators_by_id = {indicator["id"]: indicator for indicator in market["indicators"]}
    if "previousClose" in timeseries:
        previous = timeseries["previousClose"]
        weighted = {key: row for key, row in indicators_by_id.items() if row["weight"] > 0}
        assert weighted.keys() == previous["indicators"].keys()
        assert previous["date"] < dashboard["metadata"]["generatedAt"][:10]
        delta = sum(row["contribution"] - previous["indicators"][key]["contribution"]
                    for key, row in weighted.items())
        assert round(delta, 2) == timeseries["changeFromClose"]
    activity = indicators_by_id["trading_activity_heat"]
    if activity.get("volumeBasis", {}).get("date"):
        assert timeseries["series"]["trading_activity_heat"][-1] == {
            "date": activity["volumeBasis"]["date"], "value": activity["value"]
        }
    for item in scored_journal_items:
        assert_observation_journal_scores(item, indicators_by_id)
        assert all(component["id"] in timeseries_ids for component in item["components"])
        assert all(
            len(timeseries["series"][component["id"]])
            >= 60
            for component in item["components"]
        )
    china_capex = next(
        item for item in market["observationJournal"] if item["id"] == "china-memory-capex"
    )
    assert china_capex["components"] == []
    assert market_index_cache["schemaVersion"] == 1
    market_series_ids = set(market_index_cache["series"])
    live_snapshot_ids = set(market_index_cache.get("liveSnapshots") or {})
    live_status_ids = set(market_index_cache.get("liveSnapshotStatuses") or {})
    assert live_snapshot_ids <= live_status_ids <= market_series_ids
    assert all(
        isinstance(status, str) and status
        for status in market_index_cache.get("liveSnapshotStatuses", {}).values()
    )
    assert all(
        isinstance(snapshot.get("isProvisional"), bool)
        and snapshot.get("observedAt")
        and isinstance(snapshot.get("previousClose"), (int, float))
        for snapshot in market_index_cache["liveSnapshots"].values()
    )
    required_market_series = {
        "scfi",
        "bdti",
        "bdi",
        "iron_ore",
        "copper",
        "gold",
        "brent",
        "usdcny",
        "usdjpy",
        "eurusd",
        "usdkrw_naver",
        "us2y_naver",
        "us10y_naver",
        "fr10y_naver",
        "de10y_naver",
        "fr_de_10y_spread",
        "jp2y_naver",
        "jp10y_naver",
        "jp30y_naver",
        "kr3y",
        "kr10y",
        "kr30y",
        "us_10y2y_spread",
        "kr_10y3y_spread",
        "kr_30y10y_spread",
        "jp_10y2y_spread",
        "jp_30y10y_spread",
    }
    assert required_market_series <= set(market_index_cache["series"])
    assert set(market_index_cache["series"]) <= required_market_series | {"btc"}
    if "btc" in market_index_cache["series"]:
        assert market_index_cache["metadata"]["btc"]["provider"] == "naver-crypto"
        assert market_index_cache["metadata"]["btc"]["symbol"] == "BTC/KRW"
    assert all(len(points) >= 60 for points in market_index_cache["series"].values())
    latest_market_date = max(
        date.fromisoformat(points[-1]["date"])
        for points in market_index_cache["series"].values()
    )
    three_year_start = latest_market_date - timedelta(days=1096)
    for key, points in market_index_cache["series"].items():
        tolerance_days = 10 if market_index_cache["metadata"][key]["frequency"] == "weekly" else 7
        assert date.fromisoformat(points[0]["date"]) <= three_year_start + timedelta(
            days=tolerance_days
        ), f"{key} should cover the 3Y dashboard range"

    for indicator in market["indicators"]:
        assert 0 <= indicator["value"] <= 100, f"{indicator['id']} score must be 0~100"
        assert indicator["group"], f"{indicator['id']} should include risk group"
        assert indicator["contribution"] >= 0, f"{indicator['id']} should include contribution"
        assert indicator["source"], f"{indicator['id']} should include a source"
        points = timeseries["series"].get(indicator["id"], [])
        minimum_points = 60
        if indicator["id"] in optional_watch_ids:
            minimum_points = 1
            assert indicator["role"] == "observation" and indicator["weight"] == 0
            assert all(len(item["points"]) >= 120 for item in indicator["observationCharts"])
        if indicator["id"] == "brent_wti_spread_watch":
            oil_chart, = indicator["observationCharts"]
            assert oil_chart["unit"] == "USD/bbl"
            assert points[-1]["date"] == indicator["asOf"] == oil_chart["points"][-1]["date"]
            assert points[-1]["value"] == indicator["value"]
            assert all(round(row["brent"] - row["wti"], 2) == row["close"] for row in oil_chart["points"])
        if indicator["id"] == "dram_spot_cycle_watch":
            # 첫 공식 점수는 가격 21개부터 생성되며, 차트 전용 복원 이력은 제외합니다.
            minimum_points = max(1, len(dram_spot["history"]) - 20)
            assert indicator["role"] == "observation" and indicator["weight"] == 0
            assert points == [
                {"date": row["date"], "value": row["score"]} for row in dram_spot["series"]
            ]
            assert points[0]["date"] == dram_spot["history"][20]["date"]
            assert points[-1]["date"] == indicator["asOf"] == dram_spot["latest"]["date"]
            assert points[-1]["value"] == indicator["value"] == dram_spot["latest"]["score"]
        assert len(points) >= minimum_points, f"{indicator['id']} should expose enough trend points"
        assert all(0 <= point["value"] <= 100 for point in points), f"{indicator['id']} trend scores must be 0~100"

    assert backtest["sampleCount"] >= 60
    assert "byBucket" in backtest
    assert stress["sampleStart"] >= "2020-01-01"
    assert stress["sampleCount"] >= 120
    assert stress["episodeCount"] >= 1
    for episode in stress["episodes"]:
        assert episode["startDate"] <= episode["endDate"]
        assert episode["peakScore"] >= 0
        assert "topContributors" in episode

    issuance_map = els_risk["issuanceHedgeMap"]
    assert len(issuance_map["items"]) == 5
    assert {item["id"] for item in issuance_map["items"]} == {
        "spx",
        "sx5e",
        "nky",
        "hscei",
        "kospi200",
    }
    assert issuance_map["basket"]["stance"] in {"발행기회", "선별발행", "헤지주의", "발행부담"}
    assert 0 <= issuance_map["basket"]["opportunityScore"] <= 100
    assert 0 <= issuance_map["basket"]["hedgeBurdenScore"] <= 100
    assert len(issuance_map["singleStocks"]) == 2
    assert {item["id"] for item in issuance_map["singleStocks"]} == {"samsung", "hynix"}
    performance_assets = [*els_risk["indices"], *els_risk["singleStocks"]]
    assert len(performance_assets) == 7
    for item in performance_assets:
        assert item["metrics"]["returnYtdPct"] is not None
        price_series = item.get("sixMonthPriceSeries") or item["ytdPriceSeries"]
        assert len(price_series) >= 60
        assert [point["date"] for point in price_series] == sorted(
            point["date"] for point in price_series
        )
    for item in issuance_map["items"]:
        assert item["stance"] in {"발행기회", "선별발행", "헤지주의", "발행부담"}
        assert 0 <= item["opportunityScore"] <= 100
        assert 0 <= item["hedgeBurdenScore"] <= 100
        assert item["interpretation"]
        assert 22 <= len(item["trajectory"]) <= 66
        assert [point["date"] for point in item["trajectory"]] == sorted(
            point["date"] for point in item["trajectory"]
        )
        assert item["trajectory"][-1]["opportunityScore"] == item["opportunityScore"]
        assert item["trajectory"][-1]["hedgeBurdenScore"] == item["hedgeBurdenScore"]
    for item in issuance_map["singleStocks"]:
        assert item["assetType"] == "single-stock"
        assert item["includedInBasket"] is False
        assert item["includedInStressEpisodes"] is False
        assert 22 <= len(item["trajectory"]) <= 66

    stress_replay = issuance_map["stressEpisodes"]
    assert stress_replay["defaultEpisodeId"]
    assert len(stress_replay["items"]) >= 4
    for episode in stress_replay["items"]:
        assert episode["startDate"] <= episode["peakDate"] <= episode["endDate"]
        assert len(episode["items"]) == 5
        for item in episode["items"]:
            assert len(item["trajectory"]) >= 2
            assert item["trajectory"][0]["date"] >= episode["startDate"]
            assert item["trajectory"][-1]["date"] <= episode["endDate"]
            assert all(
                0 <= point["opportunityScore"] <= 100 and 0 <= point["hedgeBurdenScore"] <= 100
                for point in item["trajectory"]
            )


def test_watch_badge_keeps_readable_contrast():
    styles = STYLES_FILE.read_text(encoding="utf-8")
    assert styles.count(".status-pill--watch") == 1
    status_rule = styles.split(".status-pill {", 1)[1].split("}", 1)[0]
    watch_rule = styles.split(".status-pill--watch", 1)[1].split("}", 1)[0]
    assert styles.count("--status-ink:") == 2
    assert "color: var(--status-ink);" in status_rule
    assert "background: var(--blue);" in watch_rule


def test_ui_hierarchy_and_accessibility_contract():
    html = INDEX_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")
    app_source = APP_FILE.read_text(encoding="utf-8")
    dashboard = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    market = next(section for section in dashboard["sections"] if section["id"] == "market")
    eyebrow_rule = styles.split(".eyebrow {", 1)[1].split("}", 1)[0]
    source_chip_rule = styles.split(".source-chips span {", 1)[1].split("}", 1)[0]
    sparkline_rule = styles.split(".sparkline {", 1)[1].split("}", 1)[0]

    assert '<a class="skip-link" href="#app">대시보드 본문으로 이동</a>' in html
    asset_version = re.search(r'const ASSET_VERSION = "([^"]+)";', app_source)
    assert asset_version, "화면 자산 캐시 버전이 필요합니다."
    assert f"styles.css?v={asset_version.group(1)}" in html
    assert f"app.js?v={asset_version.group(1)}" in html
    assert 'role="tablist"' in app_source
    assert 'role="tab"' in app_source
    assert 'role="tabpanel"' in app_source
    assert 'const visibleBaseTabs = data.tabs.filter(' in app_source
    assert '!["credit", "liquidity"].includes(tab.id)' in app_source
    assert "const visibleSections = data.sections.filter" in app_source
    assert "${visibleSections" in app_source
    assert 'tab.setAttribute("aria-selected"' in app_source
    assert 'history.replaceState(null, "", `#${target}`)' in app_source
    assert 'id: "model-monitoring"' in app_source
    assert 'id: "replay"' in app_source
    assert "function renderModelMonitoringPage" in app_source
    assert "function renderReplayPage" in app_source
    assert "const IS_OFFLINE_SNAPSHOT" in app_source
    assert 'new Set(["operations", "model-monitoring"])' in app_source
    assert "!OFFLINE_ADMIN_TAB_IDS.has(tab.id)" in app_source
    assert 'IS_OFFLINE_SNAPSHOT ? "" : renderOperationStatusStrip(pipelineStatus)' in app_source
    assert "selectedTab.scrollIntoView" in app_source
    assert "function effectiveChartZoom" in app_source
    assert "element.currentCSSZoom" in app_source
    assert "rect.width / layoutWidth" in app_source
    assert "tooltipPointerX = (event.clientX - chartRect.left) / cssZoom" in app_source
    assert "function chartPointerInViewBox" in app_source
    assert "chartPointerInViewBox(svg, event, viewBoxWidth)" in app_source
    assert "(event.clientY - chartRect.top) / cssZoom" in app_source
    assert "scroll-snap-type: x proximity;" in styles
    assert "--desktop-ui-scale: 0.85;" in styles
    desktop_scale_rule = styles.split("@media (min-width: 901px)", 1)[1].split("}", 2)
    assert "zoom: var(--desktop-ui-scale);" in "}".join(desktop_scale_rule[:2])
    assert "data-source-detail-toggle" in app_source
    assert "const indicatorDirectionMeanings" in app_source
    assert "function indicatorDirectionMeaning" in app_source
    assert "function renderIndicatorDirectionMeaning" in app_source
    assert "${renderIndicatorDirectionMeaning(indicator)}" in app_source
    assert "0~100 위험점수 기준" in app_source
    assert "점수 상승 시" not in app_source
    assert "점수 하락 시" not in app_source
    assert "현재 원점수 구성" not in app_source
    assert "<dt>원천·티커</dt>" not in app_source
    assert "<dt>가중·기여</dt>" not in app_source
    assert ".indicator-direction__item--up" in styles
    assert ".indicator-direction__item--down" in styles
    assert ".source-detail__directions" not in styles
    for indicator in market["indicators"]:
        assert f"  {indicator['id']}: {{" in app_source, f"{indicator['id']} direction meaning is missing"
    assert "font-weight: 800;" not in styles
    assert "font-weight: 900;" not in styles
    assert "text-transform: uppercase;" not in styles
    assert "font-size: clamp(" not in styles
    assert "letter-spacing: 0;" in eyebrow_rule
    assert "border: 0;" in source_chip_rule
    assert "border: 0;" in sparkline_rule
    assert "@media (prefers-reduced-motion: reduce)" in styles


def test_korean_copy_uses_structured_lists_and_contextual_wrapping():
    styles = STYLES_FILE.read_text(encoding="utf-8")
    app_source = APP_FILE.read_text(encoding="utf-8")

    assert "function renderNarrativeList" in app_source
    assert 'class="decision-cockpit"' in app_source
    assert 'class="attribution-list attribution-list--${direction}"' in app_source
    assert "formatAttributionDelta(totalChange)" in app_source
    assert 'const periodLabel = id === "1w" ? "1W 종합점수 변화" : "1D 종합점수 변화";' in app_source
    assert ".attribution-period[hidden]" in styles
    assert 'narrative-list--compact indicator-detail-list' in app_source
    assert "현재 시장리스크는 ${market.level.label} 단계입니다." not in app_source
    assert ".narrative-list {" in styles
    assert '.replace(/입니다$/, "")' in app_source
    assert '.replace(/입니다$/, "임")' not in app_source
    assert "const labeledItem = item.match" in app_source
    assert "상승형 고변동성과 위험회피 분리" in app_source
    assert "${basket.worstIndex} 주도 · ${basket.bucket}" in app_source
    assert "group-card__description" in app_source
    assert "관측창: 최대 2년" in app_source
    assert "핵심: 주가지수 · 환율 · 변동성 · 금리 · 크레딧 · 수급" in app_source
    assert ".attribution-panel {" in styles
    assert "word-break: keep-all;" in styles
    assert "text-wrap: pretty;" in styles
    assert "text-wrap: balance;" in styles


def test_summary_exposes_zero_weight_market_shock_decomposition():
    app_source = APP_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")

    assert "function renderShockDecomposition" in app_source
    assert "function breadthCollapseScore" in app_source
    assert "function stressAcceleration" in app_source
    assert "function classifyMarketShock" in app_source
    assert "function buildMarketParticipationContext" in app_source
    assert "function marketParticipationState" in app_source
    assert "function renderSimilarStressContext" in app_source
    assert "if (latest.date === currentDate)" in app_source
    assert "시장 충격 분해" in app_source
    assert "같은 점수, 다른 시장 반응" in app_source
    assert "종합점수는 관측 부담 · 상승률 전망 아님" in app_source
    assert 'label: "상승 참여"' in app_source
    assert "기존 종합점수·가중치·경보단계 변경 없음" in app_source
    assert "선행 EPS·실적 수정폭 미연결" not in app_source
    assert '"자료 부족"' not in app_source
    assert '"점수 보류"' not in app_source
    assert "시장확산 45% · KRX 직접 수급 30% · 기존 Liquidity 25%" in app_source
    assert "외국인 45% · 기관 35% · 프로그램 20%" in app_source
    assert "직접 순매수 누락 · 기존 외국인 보유비중 Flow proxy로 대체" in app_source
    assert "${renderShockDecomposition(market, timeseries, breadthData, participation)}" in app_source
    assert ".shock-decomposition {" in styles
    assert ".shock-grid {" in styles
    assert "grid-template-columns: repeat(3, minmax(0, 1fr));" in styles
    assert ".shock-diagnosis" in styles
    assert ".stress-context {" in styles
    assert ".stress-context__metrics" in styles


def test_operation_mode_distinguishes_active_and_completed_runs():
    app_source = APP_FILE.read_text(encoding="utf-8")

    assert 'if (mode === "full") return "전체 갱신";' in app_source
    assert 'if (mode === "fast") return "빠른 갱신";' in app_source
    assert 'if (mode === "live") return "장중 갱신";' in app_source
    assert 'if (mode === "krx") return "KRX 확정 갱신";' in app_source
    assert "activeRun: null" in app_source
    assert "elapsedSeconds: Math.floor(elapsedMinutes * 60)" in app_source
    assert "state.activeRun.mode" in app_source
    assert "최근 계산 · ${pipelineModeLabel(current.mode)}" in app_source
    assert "<span>${current.mode}" not in app_source


def test_operations_page_exposes_daily_schedule_overview():
    app_source = APP_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")
    run_script = (ROOT / "scripts" / "run_local_market_update.sh").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "update-market-risk.yml").read_text(
        encoding="utf-8"
    )
    installer = (ROOT / "scripts" / "install_local_market_update_launchd.sh").read_text(
        encoding="utf-8"
    )
    overnight_run = (ROOT / "scripts" / "run_overnight_market_prepare.sh").read_text(
        encoding="utf-8"
    )
    overnight_installer = (
        ROOT / "scripts" / "install_overnight_market_prepare_launchd.sh"
    ).read_text(encoding="utf-8")
    overnight_helper = (ROOT / "scripts" / "overnight_market_prepare.py").read_text(
        encoding="utf-8"
    )
    operations_alert = (ROOT / "scripts" / "send_operations_alert.py").read_text(
        encoding="utf-8"
    )
    index_history_cache = (ROOT / "scripts" / "index_history_cache.py").read_text(
        encoding="utf-8"
    )
    pipeline_status_writer = (ROOT / "scripts" / "write_pipeline_status.py").read_text(
        encoding="utf-8"
    )
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")

    assert "function buildScheduleOverview" in app_source
    assert "function findSuccessfulRunForSchedule" in app_source
    assert "candidate.completedTimestamp >= scheduleItem.timestamp" in app_source
    assert 'scheduleItem.mode === "full"' in app_source
    assert "function medianRunDuration" in app_source
    assert "formatCountdownSeconds((item.timestamp - now) / 1000)" in app_source
    assert "formatCountdownSeconds(item.timestamp - now)" not in app_source
    assert "오늘의 예약 실행" in app_source
    assert "다음 예약" in app_source
    assert "schedule.saturdayTimes ?? []" in app_source
    assert "schedule.mondayTimes ?? schedule.times" in app_source
    assert "토 ${saturdayScheduleText}" in app_source
    assert 'statusLabel: matched.replacement ? "보완 완료" : "완료"' in app_source
    assert 'statusLabel: delayed ? "지연" : "진행 중"' in app_source
    assert "최근 계산 중앙 소요시간" in app_source
    assert "${renderScheduleOverview(pipelineStatus)}" in app_source
    assert "function renderResearchOperationsLog" not in app_source
    assert "관찰지표 운영일지" not in app_source
    assert ".research-operations-log__item" not in styles
    assert ".operations-schedule-list" in styles
    assert ".operations-schedule-item--caution" in styles
    assert 'SATURDAY_TIMES="${LOCAL_MARKET_UPDATE_SATURDAY_TIMES:-07:30}"' in run_script
    assert 'TIMES="${LOCAL_MARKET_UPDATE_TIMES:-07:30,09:00,10:00,11:00,12:00,13:00,14:00,15:00,15:35,18:30}"' in run_script
    assert 'MONDAY_TIMES="${LOCAL_MARKET_UPDATE_MONDAY_TIMES:-09:00,10:00,11:00,12:00,13:00,14:00,15:00,15:35,18:30}"' in run_script
    assert 'LIVE_TIMES="${LOCAL_MARKET_UPDATE_LIVE_TIMES:-09:00,10:00,11:00,12:00,13:00,14:00,15:00}"' in run_script
    assert 'KRX_TIMES="${LOCAL_MARKET_UPDATE_KRX_TIMES:-18:30}"' in run_script
    assert '--live|--mode=live)' in run_script
    assert 'if [[ "$UPDATE_MODE" == "live" ]]' in run_script
    assert 'elif [[ "$UPDATE_MODE" == "krx" ]]' in run_script
    assert "KRX 확정치 갱신" in run_script
    assert '--date "$KRX_REFERENCE_DATE" --resolve-date' in run_script
    assert "최근 거래일 ${BREADTH_END_DATE} 확정치 점검" in run_script
    assert "--retry-scheduled-kst=*)" in run_script
    assert "scripts/verify_kospi_flow_final.py" in run_script
    assert "장중 경량 갱신" in run_script
    assert 'SCHEDULED_DAY_TYPE="saturday"' in run_script
    assert 'if [[ "$SCHEDULED_DAY_TYPE" == "saturday" ]]' in run_script
    assert '--saturday-times "$SATURDAY_TIMES"' in run_script
    assert '--live-times "$LIVE_TIMES"' in run_script
    assert '--krx-times "$KRX_TIMES"' in run_script
    assert '"history": history[:30]' in pipeline_status_writer
    assert 'EOD ${end_date}까지' in run_script
    assert 'EOD $BREADTH_END_DATE까지' not in run_script
    assert "push_update_commit()" in run_script
    assert 'git rebase -X theirs' not in run_script
    assert 'scripts/publication_delivery.py check-rebase' in run_script
    assert "재배치된 코드 기준으로 오프라인 HTML과 스모크 테스트를 다시 검증합니다." in run_script
    assert "refresh_runtime_entrypoint()" in run_script
    assert 'git -C "$ROOT" show "$remote_path" > "$candidate_path"' in run_script
    assert "LOCAL_MARKET_UPDATE_RUNTIME_SELF_UPDATE=0" in run_script
    assert "LOCAL_MARKET_UPDATE_RUNTIME_SELF_UPDATE" in installer
    assert '"$PYTHON_BIN" scripts/update_dram_spot_prices.py' in run_script
    assert "DRAM 현물가격 관찰지표를 갱신합니다." in run_script
    assert 'export MARKET_UPDATE_RUN_ID="$RUN_ID"' in run_script
    assert "prepare_atomic_publication()" in run_script
    assert "scripts/prepare_atomic_publication.py" in run_script
    assert "ATOMIC_PUBLICATION_ARGS=(" in run_script
    assert "ATOMIC_REUSE_ARGS=()" not in run_script
    assert "--reused-file data/market-stress-episodes.json" in run_script
    assert "--reused-file data/market-history-cache.json" in run_script
    assert "--reused-file data/kospi-breadth.json" in run_script
    assert "--reused-file data/kb-market-funds.json" in run_script
    assert "scripts/publication_delivery.py verify-remote" in run_script
    assert "pages_publication_run_id()" not in run_script
    assert "PUBLISH_FILES=(" in run_script
    assert 'git add -- "${PUBLISH_FILES[@]}"' in run_script
    assert "scripts/publication_delivery.py files" in run_script
    assert "scripts/publication_delivery.py verify-staged" in run_script
    assert "MARKET_UPDATE_RUN_ID=gha-${{ github.run_id }}-${{ github.run_attempt }}" in workflow
    assert "scripts/prepare_atomic_publication.py" in workflow
    assert "--reused-file data/kospi-breadth.json" in workflow
    assert "scripts/update_kb_market_funds.py --kofia-only --strict" in workflow
    assert "scripts/update_vkospi.py" in workflow
    assert "scripts/update_vkospi.py" in run_script
    assert "--vkospi data/raw/vkospi/stockplus_vkospi.csv" in run_script
    assert "--reused-file data/kb-market-funds.json" not in workflow
    assert "scripts/publication_delivery.py files" in workflow
    assert "scripts/publication_delivery.py verify-staged" in workflow
    assert "scripts/update_dram_spot_prices.py" in workflow
    assert 'SATURDAY_TIMES="${LOCAL_MARKET_UPDATE_SATURDAY_TIMES:-07:30}"' in installer
    assert 'TIMES="${LOCAL_MARKET_UPDATE_TIMES:-07:30,09:00,10:00,11:00,12:00,13:00,14:00,15:00,15:35,18:30}"' in installer
    assert 'append_calendar_intervals "$MONDAY_TIMES" 1' in installer
    assert 'append_calendar_intervals "$TIMES" 2 3 4 5' in installer
    assert "America/New_York" in overnight_helper
    assert '"05:40" if daylight_saving else "06:40"' in overnight_helper
    assert "for weekday in 2 3 4 5 6" in overnight_installer
    assert 'append_interval "$weekday" 5 40' in overnight_installer
    assert 'append_interval "$weekday" 6 40' in overnight_installer
    assert "--only-at-scheduled-kst" in overnight_installer
    assert 'CURRENT_STAGE="미국장 EOD 수집"' in overnight_run
    assert 'CURRENT_STAGE="원천 품질·과거값 대조"' in overnight_run
    assert "send_operations_alert.py" in overnight_run
    assert 'export INDEX_HISTORY_CACHE_DIR="${INDEX_HISTORY_CACHE_DIR:-$ROOT/data/raw/index_history}"' in overnight_run
    assert "MARKET_OPERATIONS_TELEGRAM_BOT_TOKEN" in operations_alert
    assert 'or os.environ.get("TELEGRAM_CHAT_ID")' not in operations_alert
    assert "Codex 붙여넣기" in operations_alert
    assert 'export INDEX_HISTORY_CACHE_DIR="${INDEX_HISTORY_CACHE_DIR:-$ROOT/data/raw/index_history}"' in run_script
    assert "incremental_start_date" in index_history_cache
    assert "os.replace(temp_path, path)" in index_history_cache
    assert "data/raw/index_history" in workflow
    assert "actions/cache@v4" in workflow
    assert 'if [[ "$SCHEDULED_TIME" != "07:30"' in run_script
    assert '"$CURRENT_MARKET_DATA_SHA" == "$OVERNIGHT_MARKET_DATA_SHA"' in run_script
    assert "install-overnight-market-prepare:" in makefile


def test_dashboard_data_requests_bypass_stale_cache():
    app_source = APP_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")
    assert "DATA_REQUEST_VERSION = Date.now()" in app_source
    assert "request=${DATA_REQUEST_VERSION}" in app_source
    assert 'cache: "no-store"' in app_source
    assert 'loadJson("./data/publication-manifest.json", false, true)' in app_source
    assert "allowLegacyMissing && response.status === 404" in app_source
    assert "validatePublicationBundle(publicationManifest" in app_source
    assert "payload?.publication?.runId !== activePublicationRunId" in app_source
    assert 'id: "operations", label: "운영현황"' in app_source
    assert 'id: "els-issuance", label: "ELS 발행·헤지"' in app_source
    assert "renderElsIssuanceHedgePage" in app_source
    assert "renderElsPerformancePanel" in app_source
    assert "기초자산 수익률" in app_source
    assert 'data-els-drawdown="${item.id}"' in app_source
    assert "renderElsReturn(item.metrics?.drawdown252dPct)" in app_source
    assert "252D 종가" in app_source
    assert 'const stocks = elsRisk?.singleStocks' in app_source
    assert '["1D", "return1dPct"]' in app_source
    assert '["6M", "return6mPct"]' in app_source
    assert "renderElsPriceSparkline" in app_source
    assert 'data-els-performance-range="${option.id}"' in app_source
    assert 'data-els-performance-range-layer="${rangeId}"' in app_source
    assert "function activateElsPerformanceRange" in app_source
    assert "initializeElsPerformanceRangeControls(app)" in app_source
    assert '{ id: "6m", label: "6M", calendarDays: 186 }' in app_source
    assert 'data-chart-domain-start="${timeline.start}"' in app_source
    assert 'data-timeseries-chart="${chartId}" aria-labelledby="els-performance-title"' in app_source
    assert 'data-chart-series-index="${seriesIndex}"' in app_source
    assert "const svgDomainStart = Number(svg.dataset.chartDomainStart)" in app_source
    assert 'svg.querySelectorAll("[data-chart-cursor-line]")' in app_source
    assert "elsDerivedPeriodReturns" in app_source
    assert "VIX" in app_source and "VKOSPI" in app_source
    assert 'return number > 0 ? "up" : "down"' in app_source
    assert 'els-return els-return--${tone}' in app_source
    assert ".els-performance-table" in styles
    assert ".els-performance-sparkline--up" in styles
    assert ".els-performance-sparkline--down" in styles
    assert 'class="els-index-card__asof"' in app_source
    assert '${item.label}<small>${item.lastDate ?? "-"}</small>' in app_source
    assert 'data-els-window="${window.id}"' in app_source
    assert 'data-els-trajectory="${window.id}"' in app_source
    assert "curvedTrajectoryPath(coordinates)" in app_source
    assert 'id: "1w"' in app_source
    assert 'marker-end="url(#els-map-arrow-${item.id})"' in app_source
    assert "1주 방향" in app_source
    assert "renderElsStressEpisodeReview" in app_source
    assert "renderElsSingleStockSection" in app_source
    assert "map.singleStocks" in app_source
    assert "개별종목 참고" in app_source
    assert "els-map-point--single-stock" in app_source
    assert "els-map-trajectory-series--single-stock" in app_source
    assert "const mapItems = [...singleStockItems, ...map.items]" in app_source
    assert "data-els-stock-toggle" in app_source
    assert "data-els-stock-state" in app_source
    assert "syncStockVisibility" in app_source
    assert "is-showing-single-stocks" in app_source
    assert ".els-stock-visibility-toggle" in styles
    assert ".els-map-point--single-stock" in styles
    assert 'data-els-episode="${episode.id}"' in app_source
    assert "스트레스 에피소드 리플레이" in app_source
    assert "keyTrajectoryPath(keyCoordinates)" in app_source
    assert "현재 기초자산 포지셔닝" in app_source
    assert app_source.index('<aside class="els-limitations">') < app_source.index(
        "${renderElsSingleStockSection(singleStockItems, map.singleStockMethodology)}"
    )
    assert app_source.index(
        "${renderElsSingleStockSection(singleStockItems, map.singleStockMethodology)}"
    ) < app_source.index(
        "${renderElsStressEpisodeReview(map.stressEpisodes, plot)}"
    )
    assert "변동성↑ 쿠폰↑" in app_source
    assert "하락위험↑ 부담↑" in app_source
    assert "methodologyReference" in app_source
    assert "한국은행 FSI·FVI 설명" in app_source
    assert 'target="_blank" rel="noopener noreferrer"' in app_source
    assert ".model-reference" in styles
    assert 'loadJson("./data/pipeline-status.json")' in app_source
    assert 'loadJson("./data/naver-marketindex-history.json")' in app_source
    assert 'loadJson("./data/dram-spot-prices.json")' in app_source
    assert "renderMarketIndexTrendPanel" in app_source
    assert "금리·스프레드·환율·원자재·메모리·운임 방향성" in app_source
    assert 'id: "spreads"' in app_source
    assert '{ id: "us_10y2y_spread", label: "미국 10Y-2Y", type: "spread"' in app_source
    assert '{ id: "kr_30y10y_spread", label: "한국 30Y-10Y", type: "spread"' in app_source
    assert '{ id: "jp_10y2y_spread", label: "일본 10Y-2Y", type: "spread"' in app_source
    assert 'if (type === "spread") return `${number > 0 ? "+" : ""}${(number * 100).toFixed(1)}bp`' in app_source
    assert 'id: "digital"' in app_source
    assert '{ id: "btc", label: "비트코인 · 원화", type: "crypto"' in app_source
    assert 'if (type === "crypto") return `₩${formatNumber(number, 0)}`' in app_source
    assert 'id: "memory"' in app_source
    for product_key in ("DDR5_16Gb", "DDR4_16Gb", "DDR4_8Gb", "DDR3_4Gb"):
        assert (
            f'{{ id: "dram_{product_key.lower()}", label: "{product_key.replace("_", " ")} 현물", '
            f'type: "usd", productKey: "{product_key}"'
        ) in app_source
    assert "function mergeDramSpotDirectionData" in app_source
    assert "...(dramSpotPrices.priceHistory ?? [])" in app_source
    assert "point?.pricesUsd?.[product.productKey]" in app_source
    assert "metadata[product.id]" in app_source
    assert "series[product.id] = rows" in app_source
    assert "function publicationAllowsReuse" in app_source
    assert 'artifact.state])' in app_source
    assert '!publicationAllowsReuse(path)' in app_source
    assert '{ path: "dram-spot-prices.json", payload: dramSpotPrices }' in app_source
    assert 'if (type === "usd") return `$${formatNumber(number, 3)}`' in app_source
    assert "DRAM 현물 최신값 TrendForce" in app_source
    assert "TrendForce 공식 최신값 · 일별 자체 적재" in app_source
    assert "function renderSourceRecordLabel" in app_source
    assert ".source-detail__link" in styles
    assert ".market-trend-group--digital" in styles
    assert "Naver Pay 증권 · 업비트 BTC/KRW" in app_source
    assert "현재값은 실시간·지연 잠정치" in app_source
    assert "market-trend-row__live-line" in app_source
    assert 'viewBox="0 0 180 52" preserveAspectRatio="none"' in app_source
    assert 'height = 52, padding = 6' in app_source
    assert 'r="2.15"' in app_source
    assert "vector-effect: non-scaling-stroke" in styles
    assert "stroke-width: 1.5" in styles
    assert ".market-trend-group--digital .market-trend-row__line" in styles
    assert 'class="market-trend-row__current"' in app_source
    assert ".market-trend-row__current dd" in styles
    assert '"weekly" ? "직전" : "전일"' in app_source
    assert "function marketTrendRangeMetric" in app_source
    assert "function formatMarketTrendCurrentComparison" in app_source
    assert "과거 대비 현재는 ${rawText} · ${formatMarketTrendChange(percentChange, type)}" in app_source
    assert "과거 대비 현재는 ${formatMarketTrendChange(rawChange * 100, type)}" in app_source
    assert 'return "과거 대비 현재는 동일"' in app_source
    assert "formatMarketTrendCurrentComparison(point.close, item.latest.close, item.type)" in app_source
    assert "marketTrendChange(visible, visible.length - 1, type)" in app_source
    assert 'data-chart-tooltip-host' in app_source
    assert 'svg.closest("[data-chart-tooltip-host]") ?? chart' in app_source
    assert "tooltipHost.append(tooltip)" in app_source
    assert "const rangeChangeLayers = chartRangeOptions" in app_source
    assert "marketTrendRangeMetric(" in app_source
    assert "<dt>${label} 변동</dt>" in app_source
    assert "전일·1주는 고정 · 기간 변동은 선택 구간 첫 관측 대비 · 부족 시 가용기간 표기" in app_source
    assert ".market-trend-row__range-change dt" in styles
    assert "`가용 ${metric.coverageLabel}`" in app_source
    assert "metric.isComplete ? range.label" in app_source
    assert ".market-trend-row__range-change.is-partial dt" in styles
    assert "const riskGroupDefinitions" in app_source
    assert 'class="group-card__info"' in app_source
    assert 'class="group-card__tooltip"' in app_source
    assert 'role="tooltip"' in app_source
    assert 'aria-describedby="${tooltipId}"' in app_source
    assert "관찰 전용 · 가중치 미반영" in app_source
    assert "가중 반영 · 기여도 높은 순" in app_source
    assert "indicator.contributionPct" in app_source
    assert "Number(right.contribution ?? 0) - Number(left.contribution ?? 0)" in app_source
    assert "indicator-group-tag" in app_source
    assert 'data-group-filter="${group.id}"' in app_source
    assert "function updateIndicatorGrid" not in app_source
    assert "const updateIndicatorGrid" in app_source
    assert 'data-indicator-filter-reset="${sectionId}"' in app_source
    assert ".group-card:has(.group-card__info:hover) .group-card__tooltip" in styles
    assert ".group-card:has(.group-card__info:focus-visible) .group-card__tooltip" in styles
    assert ".group-card:has(.group-card__tooltip:hover) .group-card__tooltip" in styles
    assert "top: 48px;" in styles
    assert "max-height: min(480px, calc(100vh - 96px));" in styles
    assert ".change-pills .change-pill" in styles
    assert "grid-template-columns: minmax(0, 1fr);" in styles
    assert "justify-items: center;" in styles
    assert "엔화 약세" in app_source
    assert '{ id: "jp10y_naver", label: "일본 10년"' in app_source
    assert '{ id: "usdkrw_naver", label: "원/달러"' in app_source
    assert '{ id: "eurusd", label: "유로/달러", type: "fx", upLabel: "유로 강세", downLabel: "유로 약세"' in app_source
    assert 'upLabel: "원화 약세", downLabel: "원화 강세"' in app_source

    summary_source = app_source.split("function renderSummary", 1)[1].split("function renderModelPanel", 1)[0]
    assert "renderDecisionCockpit" in summary_source
    assert "renderScoreAttribution" in summary_source
    assert "renderMarketIndexTrendPanel" not in summary_source
    assert "renderBacktestPanel" not in summary_source
    assert "renderStressEpisodesPanel" not in summary_source

    section_source = app_source.split("function renderSection", 1)[1].split("function renderDashboard", 1)[0]
    assert section_source.index("renderIndicatorSortControls") < section_source.index("renderBacktestPanel")
    assert section_source.index("renderBacktestPanel") < section_source.index("renderStressEpisodesPanel")
    assert 'data-market-direction-slot' in section_source
    assert 'data-market-history-slot' in section_source
    assert "renderObservationJournal(section, timeseries)" in section_source
    assert "시장 의견 검증 일지" in app_source
    assert ".observation-journal__item" in styles
    assert 'key: "change3d"' in app_source
    assert 'label: "3D"' in app_source
    assert 'offset: 3' in app_source
    assert '["3D", indicatorChange(indicator, timeseries, 3)]' in app_source
    assert "grid-template-columns: repeat(4, minmax(0, 1fr));" in styles


def test_interactive_timeline_range_and_cursor_contract():
    app_source = APP_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")

    assert '{ id: "1m", label: "1M", calendarDays: 31 }' in app_source
    assert '{ id: "3m", label: "3M", calendarDays: 93 }' in app_source
    assert '{ id: "ytd", label: "YTD" }' in app_source
    assert '{ id: "1y", label: "1Y", calendarDays: 366 }' in app_source
    assert '{ id: "3y", label: "3Y", calendarDays: 1096 }' in app_source
    assert 'let activeChartRange = "ytd"' in app_source
    assert "CHART_RANGE_STORAGE_KEY" not in app_source
    assert "function chartRangeDomain" in app_source
    assert "const estimatedHalfWidth = Math.max(8, segment.label.length * 3.5)" in app_source
    assert "Math.min(width - edgePadding - estimatedHalfWidth, segment.centerX)" in app_source
    assert "function registerInteractiveChart" in app_source
    assert "function initializeInteractiveCharts" in app_source
    assert "function updateChartCursor" in app_source
    assert "function nearestChartPoint" in app_source
    assert "function renderChartRangeButtons" in app_source
    assert "function renderMarketChartRangeDock" in app_source
    assert 'class="market-chart-range-dock"' in app_source
    assert 'renderChartRangeButtons("market-global"' in app_source
    assert "시장리스크 전체 시계열 조회 기간" in app_source
    assert 'section.id === "market" ? renderMarketChartRangeDock()' in app_source
    assert 'data-chart-range="${option.id}"' in app_source
    assert 'data-chart-range-layer="${range.id}"' in app_source
    assert "data-chart-cursor-line" in app_source
    assert "data-chart-tooltip" in app_source
    assert 'chart.addEventListener("pointermove"' in app_source
    assert 'chart.addEventListener("pointerdown"' in app_source
    assert 'status === "잠정"' in app_source
    assert "renderChartRangeControls(chartId, {" in app_source
    assert 'tooltipMode: "hovered"' in app_source
    assert 'data-timeseries-chart="${chartId}"' in app_source
    assert 'data-chart-series-index="${seriesIndex}"' in app_source
    assert "renderHmmRegimeBands(visible, domain)" in app_source
    assert "market-trend-row__live-line" in app_source
    assert ".chart-range-control" in styles
    assert "position: sticky;" in styles.split(".market-chart-range-dock {", 1)[1].split("}", 1)[0]
    assert "grid-template-columns: repeat(5, minmax(0, 1fr));" in styles
    assert ".chart-range-layer.is-active" in styles
    assert ".chart-cursor-line.is-visible" in styles
    assert ".chart-cursor-tooltip.is-visible" in styles
    assert ".chart-value-status__provisional" in styles


def test_ml_crash_chart_distinguishes_model_target_and_els_reference():
    app_source = APP_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")
    targets_source = TARGETS_FILE.read_text(encoding="utf-8")

    assert 'out["fwd_min_ret_5d"] = _future_min_return(out["KOSPI"], crash_horizon)' in targets_source
    assert "KOSPI 5일 급락신호와 지수 흐름" in app_source
    assert "KOSPI · 모델 평가대상 · 연초=100" in app_source
    assert "KOSPI200 · ELS 참고선 · 연초=100" in app_source
    assert "KOSPI200은 ELS 기초자산 참고선 · 모델 적중률·상관 산정 제외" in app_source
    assert "5일 급락신호 → KOSPI200" not in app_source
    assert "modelPriceSeries: indexedModelPrices" in app_source
    assert "referencePriceSeries: indexedReferencePrices" in app_source
    assert ".ml-risk-chart__kospi" in styles
    assert ".legend-kospi200" in styles


def test_market_breadth_dashboard_contract():
    breadth = json.loads(BREADTH_FILE.read_text(encoding="utf-8"))
    market_funds = json.loads(KB_MARKET_FUNDS_FILE.read_text(encoding="utf-8"))
    app_source = APP_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")

    latest = breadth["latest"]
    quality = breadth["quality"]
    assert breadth["source"]["provider"] == "KRX"
    assert breadth["source"]["frequency"] == "EOD"
    assert breadth["source"]["vkospiStatus"] == "merged"
    assert breadth["source"]["vkospiProvider"] == "Stockplus"
    assert breadth["source"]["vkospiSecurityId"] == "KOREA-O2901P"
    assert breadth["source"]["vkospiLastObservationDate"]
    assert breadth["period"]["observations"] >= 500
    assert latest["up"] + latest["down"] + latest["flat"] == latest["total"]
    assert quality["status"] in {"ok", "warning"}
    assert len(breadth["series"]) == breadth["period"]["observations"]
    assert "function renderMarketBreadthPage" in app_source
    assert "function renderBreadthPriceChart" in app_source
    assert "function renderBreadthAdChart" in app_source
    assert "function renderBreadthVkospiChart" in app_source
    assert 'id: "market-breadth", label: "시장 내부강도"' in app_source
    assert 'loadJson("./data/kospi-breadth.json")' in app_source
    assert "VKOSPI 미결합 · risk-on·panic 확정 판정 보류" in app_source
    assert "KOSPI와 VKOSPI" in app_source
    assert "valueKey: \"vkospi\"" in app_source
    assert "renderChartRangeControls(chartId)" in app_source
    assert "일간 확산도 (%)" in app_source
    assert "범위 -100~+100 · 0=균형" in app_source
    assert "당일 순확산 (Net)" in app_source
    assert "AD 누적선 (천 종목)" in app_source
    assert "formatSignedThousands" in app_source
    assert ".breadth-unit-guide" in styles
    assert "plotLeft = 0" in app_source
    assert "일간 확산 · 오른쪽" in app_source
    assert "오른쪽 확산도 축은 항상 -100~+100%" in app_source
    assert "어떻게 읽나요" in app_source
    assert ".breadth-chart__axis-title" in styles
    assert ".breadth-interpretation-guide" in styles
    assert "breadth-chart__kospi-halo" in app_source
    assert "일간 확산 · 오른쪽 · 옅은 선" in app_source
    assert ".breadth-chart__kospi-halo" in styles
    assert "opacity: 0.32;" in styles
    assert "function renderBreadthAxisFrame" in app_source
    assert "function renderChartValueAxis" in app_source
    assert "function initializeChartDateAxes" in app_source
    assert "--chart-label-size: 13px;" in styles
    assert ".chart-axis-plot" in styles
    assert "min-width: 620px;" not in styles
    assert "valueKey: \"breadthMa5Pct\"" in app_source
    assert "breadth-chart__ma5" in app_source
    assert "5일은 단기 방향" in app_source
    assert ".breadth-chart__ma5" in styles
    assert ".is-ma5" in styles
    assert ".breadth-chart__daily" in styles
    assert ".breadth-chart__ad" in styles
    assert ".breadth-chart__vkospi" in styles
    assert len(market_funds["series"]) >= 1_000
    assert market_funds["latest"]["date"] == market_funds["series"][-1]["date"]
    assert "function renderDomesticFundingPanel" in app_source
    assert "function renderFundingBalanceChart" in app_source
    assert "function renderFundingPressureChart" in app_source
    assert "renderMarketBreadthPage(breadthData, marketFunds)" in app_source
    assert 'loadJson("./data/kb-market-funds.json")' in app_source
    assert "신용잔고와 고객예탁금" in app_source
    assert "레버리지 부담과 완충력" in app_source
    balance = app_source.split("function renderFundingBalanceChart", 1)[1].split("function renderFundingPressureChart", 1)[0]
    assert "기간 첫날=100" in balance and "잔액: 조원" in balance
    assert "(point.customerDepositsTrillion / firstDeposits) * 100" in balance
    assert "(point.creditBalanceTrillion / firstCredit) * 100" in balance
    assert ".breadth-funding-panel" in styles
    assert ".breadth-chart__funding-deposits" in styles
    assert ".breadth-chart__funding-score" in styles


def test_weighted_group_timeline_contract():
    app_source = APP_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")

    assert "function buildGroupCompositeSeries" in app_source
    assert "indicator.group === groupId" in app_source
    assert "isScoredIndicator(indicator)" in app_source
    assert "dateWeights[date] >= totalWeight * 0.7" in app_source
    assert "const currentGroup = (section.groupScores ?? []).find" in app_source
    assert "function renderGroupScoreTrend" in app_source
    assert "가중 점수 흐름" in app_source
    assert "data-chart-active-range-label" in app_source
    assert "renderGroupScores(section, timeseries)" in app_source
    assert ".group-card__trend-line" in styles
    assert "grid-template-columns: repeat(5, 42px)" in styles
    assert 'class="risk-color-legend"' in app_source
    assert "그룹색" in app_source
    assert "카드 추세" in app_source
    assert "부담 상승" in app_source
    assert "부담 하락" in app_source
    assert "--group-liquidity: #8fb1c9;" in styles
    assert "--group-accent: var(--group-liquidity);" in styles
    assert "stroke: var(--trend-worsening);" in styles
    assert "stroke: var(--trend-improving);" in styles
    assert "stroke: var(--trend-flat);" in styles


def test_observation_journal_timeline_and_detail_contract():
    app_source = APP_FILE.read_text(encoding="utf-8")
    styles = STYLES_FILE.read_text(encoding="utf-8")

    assert "function buildObservationJournalSeries" in app_source
    assert ".filter((date) => dateWeights[date] >= totalWeight * 0.7)" in app_source
    assert "function renderObservationJournalTrend" in app_source
    assert "function renderObservationJournalDetail" in app_source
    assert "renderObservationJournal(section, timeseries)" in app_source
    assert "검증 점수 흐름" in app_source
    assert "검증 점수 구성" in app_source
    assert "일지 내부 비중 · 종합점수 가중치 0" in app_source
    assert "data-observation-detail-toggle" in app_source
    assert 'aria-expanded="false"' in app_source
    assert "detail.hidden = expanded" in app_source
    assert ".observation-journal__trend-line" in styles
    assert ".observation-journal__detail[hidden]" in styles


def test_snow_lab_easter_egg_contract():
    app_source = APP_FILE.read_text(encoding="utf-8")
    html = SNOW_LAB_FILE.read_text(encoding="utf-8")
    styles = SNOW_LAB_STYLE_FILE.read_text(encoding="utf-8")
    script = SNOW_LAB_SCRIPT_FILE.read_text(encoding="utf-8")
    ocean_script = OCEAN_LAB_SCRIPT_FILE.read_text(encoding="utf-8")
    obstacle_script = OBSTACLE_WAVE_SCRIPT_FILE.read_text(encoding="utf-8")
    forest_script = FOREST_LAB_SCRIPT_FILE.read_text(encoding="utf-8")
    package_license = WEBGL_FLUID_LICENSE_FILE.read_text(encoding="utf-8")
    origin_license = WEBGL_FLUID_ORIGIN_LICENSE_FILE.read_text(encoding="utf-8")
    three_module = THREE_MODULE_FILE.read_text(encoding="utf-8")
    three_license = THREE_LICENSE_FILE.read_text(encoding="utf-8")

    assert 'class="snow-lab-trigger"' in app_source
    assert 'href="./snow-lab.html"' in app_source
    assert 'data-fluid-canvas' in html
    assert 'data-field-canvas' in html
    assert 'data-mode-select="snow"' in html
    assert 'data-mode-select="wave"' in html
    assert 'data-mode-select="spectrum"' in html
    assert 'data-mode-select="obstacle"' in html
    assert 'data-mode-select="forest"' in html
    assert 'Navier–Stokes Field' in html
    assert 'content="noindex"' in html
    assert './src/snow-lab.css?v=' in html
    assert './src/snow-lab.js?v=' in html

    assert 'import("./vendor/webgl-fluid.mjs")' in script
    assert "SIM_RESOLUTION" in script
    assert "DYE_RESOLUTION" in script
    assert "PRESSURE_ITERATIONS" in script
    assert "COLOR_UPDATE_SPEED: 0.7" in script
    assert "SPLAT_FORCE: 3200" in script
    assert "BLOOM_INTENSITY: 0.18" in script
    assert "SUNRAYS: false" in script
    assert "prefers-reduced-motion" in script
    assert "visibilitychange" in script
    assert "pointermove" in script
    assert "requestedMode" in script
    assert '["snow", "wave", "spectrum", "obstacle", "forest"]' in script
    assert 'model: isSpectrumMode ? "spectrum" : "gerstner"' in script
    assert 'import("./ocean-lab.js")' in script
    assert 'import("./obstacle-wave-lab.js?v=20260729-1")' in script
    assert "createOceanLab" in script
    assert "createObstacleWaveLab" in script
    assert "drawFallbackOcean" in script
    assert "drawFallbackObstacleWave" in script
    assert "renderFrame(performance.now())" in script
    assert "requestAnimationFrame" in script
    assert "navigator.deviceMemory || 0" in script
    assert "https://" not in script

    assert 'import * as THREE from "./vendor/three.module.min.js"' in ocean_script
    assert "new THREE.WebGLRenderer" in ocean_script
    assert "new THREE.PlaneGeometry" in ocean_script
    assert "new THREE.Raycaster" in ocean_script
    assert "addWave(point, vec2(1.0, 0.0)" in ocean_script
    assert "function jonswapSpectrum" in ocean_script
    assert "buildJonswapComponents" in ocean_script
    assert "seededRandom(20260723)" in ocean_script
    assert "uSpectrumWaves[SPECTRUM_WAVE_COUNT]" in ocean_script
    assert "dispersionDerivative" in ocean_script
    assert "float jacobian" in ocean_script
    assert "createSpectrumVertexShader" in ocean_script
    assert "uPointerStrength" in ocean_script
    assert "pointerFalloff" in ocean_script
    assert "renderer.setSize(width, height, false)" in ocean_script
    assert "https://" not in ocean_script

    assert 'import * as THREE from "./vendor/three.module.min.js"' in obstacle_script
    assert "new THREE.WebGLRenderer" in obstacle_script
    assert "new THREE.PlaneGeometry" in obstacle_script
    assert "new THREE.BoxGeometry" in obstacle_script
    assert "new THREE.Raycaster" in obstacle_script
    assert "collisionJet" in obstacle_script
    assert "diffraction" in obstacle_script
    assert "createSpraySystem" in obstacle_script
    assert "sampleImpactState" in obstacle_script
    assert "verticalVelocity" in obstacle_script
    assert "surfaceHeightAt" in obstacle_script
    assert "THREE.NormalBlending" in obstacle_script
    assert "impactCrest" not in obstacle_script
    assert "burstPending" not in obstacle_script
    assert "pointerNearObstacle" in obstacle_script
    assert 'stage.setAttribute("data-obstacle-wave-ready", "true")' in obstacle_script
    assert "renderer.setSize(width, height, false)" in obstacle_script
    assert "https://" not in obstacle_script

    assert 'import * as THREE from "./vendor/three.module.min.js"' in forest_script
    assert "new THREE.WebGLRenderer" in forest_script
    assert "new THREE.InstancedMesh" in forest_script
    assert "function terrainHeight" in forest_script
    assert "function installWindShader" in forest_script
    assert "aWindPhase" in forest_script
    assert "aWindStrength" in forest_script
    assert "localGust" in forest_script
    assert "high: { trees: 2400" in forest_script
    assert "balanced: { trees: 1650" in forest_script
    assert "eco: { trees: 950" in forest_script
    assert "float travelingGust" in forest_script
    assert "float windEnvelope" in forest_script
    assert '"forest-wind-v2"' in forest_script
    assert "const foregroundShare = 0.12" in forest_script
    assert "const risingSlope" in forest_script
    assert "compactView ? 15.8 : 14.2" in forest_script
    assert "createRidgeGeometry" in forest_script
    assert "renderer.setSize(width, height, false)" in forest_script
    assert "https://" not in forest_script

    assert "width: min(calc(100vw - 40px), 1440px);" in styles
    assert "height: min(calc(100dvh - 40px), 900px);" in styles
    assert '.snow-lab[data-mode="wave"]' in styles
    assert '.snow-lab[data-mode="spectrum"]' in styles
    assert '.snow-lab[data-mode="obstacle"]' in styles
    assert '.snow-lab[data-mode="forest"]' in styles
    assert "filter: grayscale(0.94) sepia(0.28) hue-rotate(150deg)" in styles
    wave_rule = styles.split('.snow-lab[data-mode="wave"] .snow-lab__stage', 1)[1].split("}", 1)[0]
    assert "width: min(calc(100vw - 64px), 1280px);" in wave_rule
    assert "height: min(calc(100dvh - 64px), 760px);" in wave_rule
    assert "border-color: #1d4b57;" in wave_rule
    assert "grid-template-columns: repeat(5" in styles

    assert WEBGL_FLUID_FILE.stat().st_size > 50_000
    assert THREE_MODULE_FILE.stat().st_size > 300_000
    assert THREE_CORE_FILE.stat().st_size > 300_000
    assert 'from"./three.core.min.js"' in three_module
    assert "MIT License" in package_license
    assert "Cloyd Lau" in package_license
    assert "MIT License" in origin_license
    assert "Pavel Dobryakov" in origin_license
    assert "MIT License" in three_license
    assert "three.js authors" in three_license


def test_pipeline_status_contract():
    status = json.loads(PIPELINE_STATUS_FILE.read_text(encoding="utf-8"))
    quality = json.loads(DATA_QUALITY_FILE.read_text(encoding="utf-8"))
    assert status["schemaVersion"] == 1
    assert status["current"]["status"] == "success"
    assert status["current"]["dataAsOf"]
    schedule_times = {item["time"] for item in status["schedule"]["times"]}
    monday_times = {item["time"] for item in status["schedule"]["mondayTimes"]}
    assert {"07:30", "15:35"} <= schedule_times
    assert "15:35" in monday_times
    if any(item["mode"] == "krx" for item in status["schedule"]["times"]):
        assert schedule_times == {
            "07:30", "09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "15:35", "18:30"
        }
        assert monday_times == {
            "09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "15:35", "18:30"
        }
    elif any(item["mode"] == "live" for item in status["schedule"]["times"]):
        assert schedule_times == {
            "07:30", "09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "15:35"
        }
        assert monday_times == {
            "09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "15:35"
        }
    assert status["schedule"]["saturdayTimes"] == [{"time": "07:30", "mode": "full"}]
    assert status["schedule"]["weekdaysOnly"] is False
    assert {stage["id"] for stage in status["stages"]} == {"market", "ml", "validation", "deployment"}
    for stage in status["stages"]:
        if stage["id"] == "deployment" and stage["status"] == "pending":
            assert stage["durationSeconds"] is None
            assert not status["current"].get("publishedAt")
        else:
            assert stage["status"] == "success"
    assert {source["id"] for source in status["sources"]} == {
        "yahoo",
        "naver-equity",
        "naver-market-index",
        "fred",
        "ml-input",
        "m7-credit",
        "kb-market-funds",
        "krx-breadth",
        "stockplus-vkospi",
    }
    assert len(status["artifacts"]) >= 9
    assert any(item["id"] == "breadth" and item["status"] == "ok" for item in status["artifacts"])
    assert status["quality"]["score"] >= 0
    assert len(status["researchLog"]) == 6
    assert all(item["decision"] and item["operation"] for item in status["researchLog"])
    assert status["history"]
    assert quality["schemaVersion"] == 1
    assert quality["summary"]["sourceSeriesExpected"] >= 94
    assert quality["summary"]["sourceSeriesPresent"] == quality["summary"]["sourceSeriesExpected"]
    assert any(group["id"] == "stockplus-vkospi" for group in quality["sourceGroups"])
    assert any(check["id"] == "source:stockplus-vkospi:KOREA-O2901P" for check in quality["checks"])
    assert quality["summary"]["error"] == 0


def run_smoke_tests():
    """정기 게시 환경에서도 이 파일의 모든 점검을 추가 패키지 없이 실행합니다."""
    if not __debug__:
        raise RuntimeError("게시 점검에는 assert가 활성화된 Python이 필요합니다.")
    checks = [func for name, func in globals().items() if name.startswith("test_") and callable(func)]
    for check in checks:
        check()
    print(f"대시보드 게시 점검 {len(checks)}개 통과")


if __name__ == "__main__":
    run_smoke_tests()
