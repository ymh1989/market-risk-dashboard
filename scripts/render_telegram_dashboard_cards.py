import argparse
import calendar
import html
import json
import math
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "market-lab-matplotlib"))

import matplotlib


matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch, PathPatch
from matplotlib.path import Path as PlotPath


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = ROOT / "reports" / "telegram"
DEFAULT_DASHBOARD_URL = "https://ymh1989.github.io/market-risk-dashboard/"
KST = timezone(timedelta(hours=9), "KST")

WIDTH_PX = 1080
HEIGHT_PX = 1350
DPI = 100

COLORS = {
    "background": "#F3F5F4",
    "surface": "#FFFFFF",
    "ink": "#17201F",
    "muted": "#66716F",
    "line": "#D8DEDC",
    "green": "#16856B",
    "green_soft": "#E0F1EB",
    "blue": "#2876A8",
    "blue_soft": "#E5F0F6",
    "quote_positive": "#00A651",
    "amber": "#C78618",
    "amber_soft": "#F8EDD7",
    "red": "#C94B45",
    "red_soft": "#F7E4E1",
    "quote_negative": "#E53935",
    "violet": "#7558A6",
}

FONT_CANDIDATES = (
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansKR-Regular.ttf",
)

ELS_COLORS = {
    "spx": "#16856B",
    "sx5e": "#2876A8",
    "nky": "#C78618",
    "hscei": "#7558A6",
    "kospi200": "#C94B45",
}

ELS_INDEX_ORDER = ("spx", "sx5e", "nky", "hscei", "kospi200")
ELS_STANCE_TONES = {
    "good": "green",
    "watch": "blue",
    "caution": "amber",
    "danger": "red",
}
ELS_RETURN_FIELDS = (
    ("1D", "return1dPct"),
    ("1W", "return1wPct"),
    ("MTD", "returnMtdPct"),
    ("YTD", "returnYtdPct"),
    ("3M", "return3mPct"),
    ("6M", "return6mPct"),
)

COMPACT_INDICATOR_NAMES = {
    "korea_ai_semiconductor_concentration": "한국 AI 반도체",
    "global_ai_semiconductor_stress": "글로벌 AI 반도체",
    "foreign_ownership_pressure": "외국인 수급 이탈",
    "trading_activity_heat": "거래량 과열·위축",
    "single_name_semiconductor_leverage": "반도체 단일종목 레버리지",
    "us_financial_conditions_stress": "미국 금융여건 긴축",
    "us_credit_spread_stress": "미국 신용스프레드",
    "global_credit_proxy_stress": "글로벌 신용스프레드",
}

MARKET_TREND_GROUPS = (
    {
        "id": "rates",
        "label": "국채금리",
        "items": (
            {"id": "us2y_naver", "label": "미국 2년", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
            {"id": "us10y_naver", "label": "미국 10년", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
            {"id": "jp10y_naver", "label": "일본 10년", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
            {"id": "kr3y", "label": "한국 3년", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
            {"id": "kr10y", "label": "한국 10년", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
        ),
    },
    {
        "id": "europe_rates",
        "label": "유럽 국채·국가 간 금리차",
        "items": (
            {"id": "fr10y_naver", "label": "프랑스 10년", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
            {"id": "de10y_naver", "label": "독일 10년", "type": "yield", "up": "금리 상승", "down": "금리 하락"},
            {"id": "fr_de_10y_spread", "label": "프랑스-독일", "type": "spread", "up": "상대 부담 확대", "down": "상대 부담 완화"},
        ),
    },
    {
        "id": "fx",
        "label": "환율",
        "items": (
            {"id": "usdkrw_naver", "label": "원/달러", "type": "fx", "up": "원화 약세", "down": "원화 강세"},
            {"id": "usdjpy", "label": "달러/엔", "type": "fx", "up": "엔화 약세", "down": "엔화 강세"},
            {"id": "usdcny", "label": "달러/위안", "type": "fx", "up": "위안화 약세", "down": "위안화 강세"},
        ),
    },
    {
        "id": "commodities",
        "label": "에너지·금속",
        "items": (
            {"id": "brent", "label": "브렌트유", "type": "price", "up": "유가 상승", "down": "유가 하락"},
            {"id": "copper", "label": "구리", "type": "price", "up": "가격 상승", "down": "가격 하락"},
            {"id": "iron_ore", "label": "철광석", "type": "price", "up": "가격 상승", "down": "가격 하락"},
            {"id": "gold", "label": "국제 금", "type": "price", "up": "금값 상승", "down": "금값 하락"},
        ),
    },
    {
        "id": "transport",
        "label": "운임",
        "items": (
            {"id": "scfi", "label": "SCFI", "type": "index", "up": "운임 상승", "down": "운임 하락"},
            {"id": "bdti", "label": "BDTI", "type": "index", "up": "운임 상승", "down": "운임 하락"},
            {"id": "bdi", "label": "BDI", "type": "index", "up": "운임 상승", "down": "운임 하락"},
        ),
    },
    {
        "id": "digital_assets",
        "label": "디지털자산",
        "items": (
            {
                "id": "btc",
                "label": "비트코인",
                "type": "krw_price",
                "up": "가격 상승",
                "down": "가격 하락",
            },
        ),
    },
)


def configure_font():
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            family = font_manager.FontProperties(fname=candidate).get_name()
            matplotlib.rcParams["font.family"] = family
            matplotlib.rcParams["axes.unicode_minus"] = False
            return candidate
    matplotlib.rcParams["axes.unicode_minus"] = False
    return None


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def clamp_score(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(100.0, max(0.0, number))


def weighted_score(indicators):
    active = [
        indicator
        for indicator in indicators
        if float(indicator.get("weight", 0)) > 0 and indicator.get("role") != "observation"
    ]
    weight_total = sum(float(indicator["weight"]) for indicator in active)
    if not active or weight_total <= 0:
        return 0.0
    return round(
        sum(clamp_score(indicator["value"]) * float(indicator["weight"]) for indicator in active)
        / weight_total,
        1,
    )


def build_sentiment_series(market, timeseries, as_of):
    weights = {
        indicator["id"]: float(indicator.get("weight", 0))
        for indicator in market.get("indicators", [])
        if float(indicator.get("weight", 0)) > 0 and indicator.get("role") != "observation"
    }
    date_scores = {}
    date_weights = {}
    for indicator_id, points in timeseries.get("series", {}).items():
        weight = weights.get(indicator_id, 0)
        if not weight:
            continue
        for point in points:
            date = point["date"]
            date_scores[date] = date_scores.get(date, 0) + clamp_score(point["value"]) * weight
            date_weights[date] = date_weights.get(date, 0) + weight

    series = [
        {"date": date, "value": 100 - date_scores[date] / date_weights[date]}
        for date in sorted(date_scores)
        if date_weights[date] > 0.7
    ]
    current_sentiment = 100 - weighted_score(market.get("indicators", []))
    if series and series[-1]["date"] == as_of:
        series[-1]["value"] = current_sentiment
    elif not series or series[-1]["date"] < as_of:
        series.append({"date": as_of, "value": current_sentiment})
    return series


def point_change(points, offset):
    if len(points) <= offset:
        return None
    return points[-1]["value"] - points[-1 - offset]["value"]


def sentiment_axis_bounds(values, padding=5, minimum_span=30):
    if not values:
        return 0, 100
    lower = max(0.0, min(values) - padding)
    upper = min(100.0, max(values) + padding)
    if upper - lower < minimum_span:
        center = (lower + upper) / 2
        lower = max(0.0, center - minimum_span / 2)
        upper = min(100.0, center + minimum_span / 2)
        if lower == 0:
            upper = min(100.0, minimum_span)
        elif upper == 100:
            lower = max(0.0, 100 - minimum_span)
    return math.floor(lower / 5) * 5, math.ceil(upper / 5) * 5


def axis_ticks(lower, upper):
    span = upper - lower
    step = 10 if span <= 50 else 20
    first = math.ceil(lower / step) * step
    ticks = list(range(first, math.floor(upper / step) * step + 1, step))
    return ticks or [lower, upper]


def sentiment_context(points, window=120):
    values = [float(point["value"]) for point in points[-window:]]
    if not values:
        return {"low": 0.0, "high": 0.0, "percentile": 0}
    current = values[-1]
    percentile = round(100 * sum(value <= current for value in values) / len(values))
    return {"low": min(values), "high": max(values), "percentile": percentile}


def top_indicator_sentiment_moves(market, timeseries, offset, limit=3):
    moves = []
    series_by_id = timeseries.get("series", {})
    previous = (timeseries.get("previousClose") or {}).get("indicators", {}) if offset == 1 else {}
    for indicator in market.get("indicators", []):
        if float(indicator.get("weight", 0)) <= 0 or indicator.get("role") == "observation":
            continue
        points = series_by_id.get(indicator["id"], [])
        if indicator["id"] in previous:
            base_risk = previous[indicator["id"]]["value"]
        elif len(points) > offset:
            base_risk = clamp_score(points[-1 - offset]["value"])
        else:
            continue
        current_risk = clamp_score(indicator["value"])
        moves.append(
            {
                "id": indicator["id"],
                "name": indicator["name"],
                "change": base_risk - current_risk,
            }
        )
    return sorted(moves, key=lambda item: abs(item["change"]), reverse=True)[:limit]


def sentiment_level(score):
    if score >= 65:
        return "Risk-on", "green", "가격과 수급이 위험선호에 우호적인 구간입니다."
    if score >= 50:
        return "중립 우위", "blue", "위험선호가 근소하게 우세하지만 방향성은 제한적입니다."
    if score >= 35:
        return "Risk-off 경계", "amber", "시장 부담이 우세해 변동성과 수급을 함께 점검할 구간입니다."
    return "Risk-off", "red", "안전자산 선호와 방어적 포지셔닝이 우세한 구간입니다."


def score_tone(score):
    if score >= 65:
        return "green"
    if score >= 50:
        return "blue"
    if score >= 35:
        return "amber"
    return "red"


def smooth_trajectory_points(points):
    if len(points) < 3:
        return list(points)

    smoothed = []
    for index, point in enumerate(points):
        if index == 0 or index == len(points) - 1:
            smoothed.append(point)
            continue
        start = max(0, index - 2)
        end = min(len(points) - 1, index + 2)
        weight_total = 0.0
        x_total = 0.0
        y_total = 0.0
        for neighbor_index in range(start, end + 1):
            weight = 3 - abs(neighbor_index - index)
            weight_total += weight
            x_total += points[neighbor_index][0] * weight
            y_total += points[neighbor_index][1] * weight
        smoothed.append((x_total / weight_total, y_total / weight_total))
    return smoothed


def curved_trajectory_path(points):
    smoothed = smooth_trajectory_points(points)
    if len(smoothed) < 2:
        return None
    if len(smoothed) == 2:
        return PlotPath(smoothed, [PlotPath.MOVETO, PlotPath.LINETO])

    tension = 0.65
    vertices = [smoothed[0]]
    codes = [PlotPath.MOVETO]
    for index in range(1, len(smoothed)):
        point = smoothed[index]
        previous = smoothed[index - 1]
        before_previous = smoothed[index - 2] if index >= 2 else previous
        next_point = smoothed[index + 1] if index + 1 < len(smoothed) else point
        control1 = (
            previous[0] + ((point[0] - before_previous[0]) * tension) / 6,
            previous[1] + ((point[1] - before_previous[1]) * tension) / 6,
        )
        control2 = (
            point[0] - ((next_point[0] - previous[0]) * tension) / 6,
            point[1] - ((next_point[1] - previous[1]) * tension) / 6,
        )
        vertices.extend((control1, control2, point))
        codes.extend((PlotPath.CURVE4, PlotPath.CURVE4, PlotPath.CURVE4))
    return PlotPath(vertices, codes)


def recent_trajectory(item, point_count):
    return item.get("trajectory", [])[-max(1, int(point_count)) :]


def trajectory_change(item, point_count):
    history = recent_trajectory(item, point_count)
    if len(history) < 2:
        return {"opportunity": 0.0, "burden": 0.0}
    return {
        "opportunity": float(history[-1]["opportunityScore"]) - float(history[0]["opportunityScore"]),
        "burden": float(history[-1]["hedgeBurdenScore"]) - float(history[0]["hedgeBurdenScore"]),
    }


def valid_trajectory_points(item, point_count):
    points = []
    for point in recent_trajectory(item, point_count):
        opportunity = finite_number(point.get("opportunityScore"))
        burden = finite_number(point.get("hedgeBurdenScore"))
        if opportunity is None or burden is None:
            continue
        if not (0 <= opportunity <= 100 and 0 <= burden <= 100):
            continue
        points.append(
            {
                "date": str(point.get("date") or ""),
                "opportunityScore": opportunity,
                "hedgeBurdenScore": burden,
            }
        )
    return points


def els_trajectory_series(issuance_map):
    windows = issuance_map.get("trajectoryWindows") or {}
    point_count = int(finite_number(windows.get("oneMonthPoints")) or 22)
    items = {item.get("id"): item for item in issuance_map.get("items", []) if item.get("id")}
    series = []
    for item_id in ELS_INDEX_ORDER:
        item = items.get(item_id)
        if not item:
            continue
        points = valid_trajectory_points(item, point_count)
        if not points:
            continue
        series.append(
            {
                "id": item_id,
                "label": item.get("label") or item_id.upper(),
                "points": points,
            }
        )
    return series


def els_current_label_positions(series, x_cluster_gap=24.0, y_label_gap=6.5):
    endpoints = []
    for item in series:
        if not item.get("points"):
            continue
        point = item["points"][-1]
        endpoints.append(
            {
                "id": item["id"],
                "x": float(point["opportunityScore"]),
                "y": float(point["hedgeBurdenScore"]),
            }
        )

    clusters = []
    for endpoint in sorted(endpoints, key=lambda item: item["x"]):
        if not clusters or endpoint["x"] - clusters[-1][-1]["x"] > x_cluster_gap:
            clusters.append([endpoint])
        else:
            clusters[-1].append(endpoint)

    positions = {}
    lower, upper = 3.5, 96.5
    for cluster in clusters:
        ordered = sorted(cluster, key=lambda item: item["y"])
        label_values = []
        for endpoint in ordered:
            label_y = max(lower, min(upper, endpoint["y"]))
            if label_values:
                label_y = max(label_y, label_values[-1] + y_label_gap)
            label_values.append(label_y)

        if label_values and label_values[-1] > upper:
            shift = label_values[-1] - upper
            label_values = [value - shift for value in label_values]
        for index in range(len(label_values) - 2, -1, -1):
            label_values[index] = min(label_values[index], label_values[index + 1] - y_label_gap)
        if label_values and label_values[0] < lower:
            shift = lower - label_values[0]
            label_values = [value + shift for value in label_values]

        for endpoint, label_y in zip(ordered, label_values):
            positions[endpoint["id"]] = label_y
    return positions


def compact_indicator_name(item):
    name = COMPACT_INDICATOR_NAMES.get(item["id"], item["name"])
    return name if len(name) <= 16 else f"{name[:15]}…"


def signed_point(value):
    if value is None:
        return "-"
    return f"{value:+.1f}p"


def sentiment_move_visual(value):
    if value > 0.05:
        return "quote_positive", "개선"
    if value < -0.05:
        return "quote_negative", "악화"
    return "muted", "보합"


def burden_change_visual(value):
    if value > 0.05:
        return "quote_positive", signed_point(value)
    if value < -0.05:
        return "quote_negative", signed_point(value)
    return "muted", signed_point(value)


def signed_value_tone(value, threshold=0.0001):
    if value is None or not math.isfinite(float(value)):
        return "muted"
    if float(value) > threshold:
        return "quote_positive"
    if float(value) < -threshold:
        return "quote_negative"
    return "muted"


def finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def merge_els_price_rows(index):
    by_date = {}
    for key in ("series", "ytdPriceSeries", "sixMonthPriceSeries"):
        for row in index.get(key, []) or []:
            date = str(row.get("date") or "")
            close = finite_number(row.get("close"))
            if len(date) >= 10 and close is not None and close > 0:
                by_date[date[:10]] = {"date": date[:10], "close": close}
    return [by_date[date] for date in sorted(by_date)]


def els_period_returns(index):
    metrics = index.get("metrics") or {}
    rows = merge_els_price_rows(index)
    calculated = {field: None for _, field in ELS_RETURN_FIELDS}
    if rows:
        latest = rows[-1]
        current = float(latest["close"])
        latest_date = datetime.strptime(latest["date"], "%Y-%m-%d").date()

        def observation_return(offset):
            if len(rows) <= offset:
                return None
            base = float(rows[-1 - offset]["close"])
            return (current / base - 1) * 100 if base else None

        def anchor_return(anchor):
            eligible = [row for row in rows if row["date"] <= anchor.isoformat()]
            if eligible:
                base = float(eligible[-1]["close"])
            else:
                return None
            return (current / base - 1) * 100 if base else None

        def months_before(months):
            year, month = divmod(latest_date.year * 12 + latest_date.month - 1 - months, 12)
            month += 1
            return latest_date.replace(year=year, month=month, day=min(latest_date.day, calendar.monthrange(year, month)[1]))

        month_start = latest_date.replace(day=1)
        year_start = latest_date.replace(month=1, day=1)
        calculated.update(
            {
                "return1dPct": observation_return(1),
                "return1wPct": observation_return(5),
                "returnMtdPct": anchor_return(month_start - timedelta(days=1)),
                "returnYtdPct": anchor_return(year_start - timedelta(days=1)),
                "return3mPct": anchor_return(months_before(3)),
                "return6mPct": anchor_return(months_before(6)),
            }
        )

    return {
        field: finite_number(metrics.get(field))
        if finite_number(metrics.get(field)) is not None
        else calculated[field]
        for _, field in ELS_RETURN_FIELDS
    }


def els_sparkline_rows(index):
    rows = merge_els_price_rows(index)
    if len(rows) < 2:
        return rows
    latest_date = datetime.strptime(rows[-1]["date"], "%Y-%m-%d").date()
    six_month_cutoff = (latest_date - timedelta(days=183)).isoformat()
    recent = [row for row in rows if row["date"] >= six_month_cutoff]
    return recent if len(recent) >= 2 else rows[-132:]


def els_volatility_display(index, hmm_index=None):
    hmm_index = hmm_index or {}
    source = str(hmm_index.get("volSource") or "")
    proxy = finite_number((hmm_index.get("metrics") or {}).get("volProxy"))
    if index.get("id") == "spx" and source.upper().startswith("VIX") and proxy is not None:
        return {"label": "VIX", "value": proxy, "suffix": ""}
    if index.get("id") == "kospi200" and source.upper().startswith("VKOSPI") and proxy is not None:
        return {"label": "VKOSPI", "value": proxy, "suffix": ""}

    realized = finite_number((index.get("metrics") or {}).get("realizedVol20dPct"))
    if realized is None:
        realized = finite_number((hmm_index.get("metrics") or {}).get("realizedVol20dPct"))
    return {"label": "실현 20D", "value": realized, "suffix": "%"}


def build_els_index_rows(els_risk, hmm_regime=None):
    indices = {item.get("id"): item for item in els_risk.get("indices", []) if item.get("id")}
    issuance_items = {
        item.get("id"): item
        for item in (els_risk.get("issuanceHedgeMap") or {}).get("items", [])
        if item.get("id")
    }
    hmm_items = {item.get("id"): item for item in (hmm_regime or {}).get("indices", []) if item.get("id")}
    ordered_ids = [item_id for item_id in ELS_INDEX_ORDER if item_id in indices or item_id in issuance_items]
    rows = []
    for item_id in ordered_ids:
        index_source = indices.get(item_id) or issuance_items[item_id]
        issuance = issuance_items.get(item_id, {})
        metrics = {
            key: value
            for key, value in (issuance.get("metrics") or {}).items()
            if value is not None
        }
        metrics.update(
            {
                key: value
                for key, value in (index_source.get("metrics") or {}).items()
                if value is not None
            }
        )
        index = {**index_source, "metrics": metrics}
        volatility = els_volatility_display(index, hmm_items.get(item_id))
        volatility_value = volatility["value"]
        volatility["tone"] = (
            "red"
            if volatility_value is not None and volatility_value >= 40
            else "amber"
            if volatility_value is not None and volatility_value >= 25
            else "muted"
        )
        rows.append(
            {
                "id": item_id,
                "label": index.get("label") or issuance.get("label") or item_id.upper(),
                "lastDate": index.get("lastDate") or issuance.get("lastDate") or "-",
                "stance": issuance.get("stance") or "판단 대기",
                "stanceTone": ELS_STANCE_TONES.get(issuance.get("tone"), "muted"),
                "opportunityScore": finite_number(issuance.get("opportunityScore")),
                "hedgeBurdenScore": finite_number(issuance.get("hedgeBurdenScore")),
                "returns": els_period_returns(index),
                "drawdown252dPct": finite_number(metrics.get("drawdown252dPct")),
                "sparkline": els_sparkline_rows(index),
                "volatility": volatility,
            }
        )
    return rows


def format_els_return(value):
    number = finite_number(value)
    if number is None:
        return "–"
    return f"{number:+.2f}%" if number > 0 else f"{number + 0.0:.2f}%"


def els_return_tone(value):
    """ELS 가격 수익률은 홈페이지와 동일하게 상승 빨강·하락 파랑으로 표시합니다."""
    number = finite_number(value)
    if number is None or abs(number) < 0.005:
        return "muted"
    return "red" if number > 0 else "blue"


def market_quote_tone(value, threshold=0.0001):
    return signed_value_tone(value, threshold=threshold)


def market_trend_change(rows, offset, asset_type):
    if len(rows) <= offset:
        return None
    latest = float(rows[-1]["close"])
    base = float(rows[-1 - offset]["close"])
    if asset_type in {"yield", "spread"}:
        return (latest - base) * 100
    if base == 0:
        return None
    return (latest / base - 1) * 100


def market_one_day_change(rows, asset_type, weekly=False):
    if weekly or len(rows) < 2:
        return None
    latest = rows[-1]
    if latest.get("_usesLiveSnapshot") and latest.get("previousClose") is not None:
        base = float(latest["previousClose"])
        current = float(latest["close"])
        if asset_type in {"yield", "spread"}:
            return (current - base) * 100
        if base == 0:
            return None
        return (current / base - 1) * 100
    return market_trend_change(rows, 1, asset_type)


def market_observation_date_label(point, weekly=False):
    raw_date = str(point.get("date") or "")
    observed_at = str(point.get("_observedAt") or "")
    if point.get("_usesLiveSnapshot") and observed_at:
        try:
            observed_date = datetime.fromisoformat(observed_at).astimezone(KST).date()
            raw_date = observed_date.isoformat()
        except ValueError:
            pass

    short_date = raw_date[5:].replace("-", ".") if len(raw_date) >= 10 else raw_date or "-"
    if point.get("_usesLiveSnapshot"):
        if point.get("displayStatus") == "24시간 거래":
            status = "24시간"
        elif point.get("priceDataType") == "CLOSING_PRICE" or point.get("displayStatus") == "마감":
            status = "마감"
        elif point.get("priceDataType") == "NOTICE_ROUND":
            status = "고시"
        elif point.get("marketStatus") == "OPEN":
            status = "장중"
        else:
            status = "최신"
    else:
        status = "발표" if weekly else "마감"
    return f"{short_date} {status}"


def market_trend_rows(definition, market_indexes, use_live_snapshots=True):
    rows = sorted(
        (
            dict(point)
            for point in market_indexes.get("series", {}).get(definition["id"], [])
            if point.get("close") is not None
        ),
        key=lambda point: str(point["date"]),
    )
    if not rows:
        return rows

    if not use_live_snapshots:
        return rows

    snapshot = (market_indexes.get("liveSnapshots") or {}).get(definition["id"]) or {}
    snapshot_date = str(snapshot.get("date") or "")
    fetch_status = str(snapshot.get("fetchStatus") or "")
    try:
        observed = datetime.fromisoformat(str(snapshot.get("observedAt") or "").replace("Z", "+00:00"))
        reference_text = market_indexes.get("liveSnapshotsGeneratedAt") or market_indexes.get("generatedAt")
        reference = datetime.fromisoformat(reference_text.replace(" KST", "+09:00")) if reference_text else datetime.now(KST)
        age_hours = (reference - observed).total_seconds() / 3600 if observed.tzinfo else float("inf")
    except (TypeError, ValueError):
        age_hours = float("inf")
    if (
        not snapshot.get("isProvisional")
        or finite_number(snapshot.get("close")) is None
        or fetch_status not in {"live", "naver-crypto", "derived: live + live"}
        or not snapshot_date
        or not math.isfinite(float(snapshot["close"]))
        or not 0 <= age_hours <= (6 if definition.get("id") == "btc" else 36)
        or snapshot_date <= str(rows[-1]["date"])
    ):
        return rows

    live_point = {
        **snapshot,
        "date": snapshot_date,
        "close": float(snapshot["close"]),
        "_usesLiveSnapshot": True,
        "_observedAt": snapshot.get("observedAt"),
    }
    if snapshot_date == str(rows[-1]["date"]):
        rows[-1] = {**rows[-1], **live_point}
    else:
        rows.append(live_point)
    return rows


def format_market_trend_change(value, asset_type):
    if value is None or not math.isfinite(value):
        return "-"
    if asset_type in {"yield", "spread"}:
        return f"{value:+.1f}bp"
    return f"{value:+.2f}%"


def format_market_trend_value(value, asset_type):
    number = float(value)
    if asset_type == "yield":
        return f"{number:.3f}%"
    if asset_type == "spread":
        return f"{number * 100:+.1f}bp"
    if asset_type == "fx":
        return f"{number:.2f}" if number >= 100 else f"{number:.4f}"
    if asset_type == "krw_price":
        return f"{number / 10_000:,.0f}만원"
    if number >= 1000:
        return f"{number:,.1f}"
    if number >= 100:
        return f"{number:.2f}"
    return f"{number:.4f}"


def analyze_market_trend(definition, market_indexes, use_live_snapshots=True):
    metadata = market_indexes.get("metadata", {}).get(definition["id"])
    rows = market_trend_rows(definition, market_indexes, use_live_snapshots=use_live_snapshots)
    if not metadata or len(rows) < 2:
        return None

    weekly = metadata.get("frequency") == "weekly"
    one_week_offset = 1 if weekly else 5
    one_month_offset = 4 if weekly else 20
    recent_window = rows[-(7 if weekly else 11) :]
    changes = [
        float(point["close"]) - float(recent_window[index]["close"])
        for index, point in enumerate(recent_window[1:])
        if float(point["close"]) != float(recent_window[index]["close"])
    ]
    up_count = sum(change > 0 for change in changes)
    down_count = sum(change < 0 for change in changes)
    up_share = up_count / len(changes) if changes else 0.5
    one_month_change = market_trend_change(rows, one_month_offset, definition["type"])
    threshold = 3 if definition["type"] in {"yield", "spread"} else 0.5
    meaningful = one_month_change is not None and abs(one_month_change) >= threshold

    direction = "flat"
    persistent = False
    if meaningful and one_month_change > 0:
        direction = "up"
        persistent = up_share >= 0.68
    elif meaningful and one_month_change < 0:
        direction = "down"
        persistent = up_share <= 0.32

    direction_label = (
        f"{definition['up']}{' 지속' if persistent else ''}"
        if direction == "up"
        else f"{definition['down']}{' 지속' if persistent else ''}"
        if direction == "down"
        else "방향 혼조"
    )
    directional_count = up_count if direction == "up" else down_count if direction == "down" else max(up_count, down_count)
    persistence = (
        f"상승 {up_count} · 하락 {down_count}"
        if direction == "flat"
        else f"최근 {len(changes)}회 중 {directional_count}회 {'상승' if direction == 'up' else '하락'}"
    )
    return {
        **definition,
        "metadata": metadata,
        "rows": rows,
        "chart_rows": rows[-(14 if weekly else 65) :],
        "latest": rows[-1],
        "latest_label": market_observation_date_label(rows[-1], weekly=weekly),
        "one_day_change": market_one_day_change(rows, definition["type"], weekly=weekly),
        "one_week_change": market_trend_change(rows, one_week_offset, definition["type"]),
        "one_month_change": one_month_change,
        "direction": direction,
        "persistent": persistent,
        "direction_label": direction_label,
        "persistence": persistence,
    }


def market_direction_visual(item):
    return market_quote_tone(item.get("one_month_change"))


def market_direction_label_tone(item):
    if item.get("direction") == "up":
        return "quote_positive"
    if item.get("direction") == "down":
        return "quote_negative"
    return "muted"


def dashboard_tab_url(base_url, tab):
    parsed = urlsplit(base_url)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, tab))


def add_panel(fig, x, y, width, height, facecolor="surface", edgecolor="line", radius=0.014):
    patch = FancyBboxPatch(
        (x, y),
        width,
        height,
        boxstyle=f"round,pad=0.006,rounding_size={radius}",
        transform=fig.transFigure,
        facecolor=COLORS.get(facecolor, facecolor),
        edgecolor=COLORS.get(edgecolor, edgecolor),
        linewidth=1,
        zorder=-10,
    )
    fig.add_artist(patch)
    return patch


def add_band(fig, x, y, width, height, facecolor="blue_soft", radius=0.004):
    patch = FancyBboxPatch(
        (x, y),
        width,
        height,
        boxstyle=f"round,pad=0,rounding_size={radius}",
        transform=fig.transFigure,
        facecolor=COLORS.get(facecolor, facecolor),
        edgecolor="none",
        linewidth=0,
        zorder=-5,
    )
    fig.add_artist(patch)
    return patch


def add_text(fig, x, y, value, size, color="ink", weight="normal", **kwargs):
    return fig.text(
        x,
        y,
        value,
        fontsize=size,
        color=COLORS.get(color, color),
        fontweight=weight,
        **kwargs,
    )


def render_compact_els_trajectory_map(fig, issuance_map):
    series = els_trajectory_series(issuance_map)
    add_panel(fig, 0.055, 0.490, 0.89, 0.309)
    add_text(fig, 0.08, 0.773, "발행기회 × 헤지부담 · 최근 1개월 궤적", 17, "ink", "bold")
    add_text(
        fig,
        0.91,
        0.773,
        "기회 65 · 부담 45/80  |  ○ 1개월 전 · ● 현재",
        10.5,
        "muted",
        "bold",
        ha="right",
    )

    if series:
        legend_positions = (0.125, 0.292, 0.455, 0.615, 0.780)
        for x, item in zip(legend_positions, series):
            color = ELS_COLORS.get(item["id"], COLORS["blue"])
            fig.add_artist(
                Line2D(
                    [x - 0.025, x - 0.010],
                    [0.742, 0.742],
                    transform=fig.transFigure,
                    color=color,
                    linewidth=3.2,
                    solid_capstyle="round",
                )
            )
            add_text(fig, x, 0.735, item["label"], 10.5, "ink", "bold")

    map_ax = fig.add_axes([0.11, 0.535, 0.80, 0.189], facecolor="#F1F4F3")
    map_ax.axvspan(65, 100, ymin=0.00, ymax=0.45, color=COLORS["green_soft"], alpha=0.95, zorder=0)
    map_ax.axvspan(65, 100, ymin=0.45, ymax=0.80, color=COLORS["amber_soft"], alpha=0.95, zorder=0)
    map_ax.axhspan(80, 100, color=COLORS["red_soft"], alpha=0.95, zorder=0)
    map_ax.axvline(65, color=COLORS["muted"], linewidth=1, linestyle=(0, (4, 4)), alpha=0.75)
    map_ax.axhline(45, color=COLORS["muted"], linewidth=1, linestyle=(0, (4, 4)), alpha=0.75)
    map_ax.axhline(80, color=COLORS["red"], linewidth=1, linestyle=(0, (4, 4)), alpha=0.65)

    current_points = []
    for item in series:
        color = ELS_COLORS.get(item["id"], COLORS["blue"])
        coordinates = [
            (point["opportunityScore"], point["hedgeBurdenScore"])
            for point in item["points"]
        ]
        if len(coordinates) >= 2:
            path = curved_trajectory_path(coordinates)
            if path is not None:
                map_ax.add_patch(
                    PathPatch(
                        path,
                        facecolor="none",
                        edgecolor=color,
                        linewidth=2.2,
                        alpha=0.68,
                        capstyle="round",
                        joinstyle="round",
                        zorder=3,
                    )
                )
            start_x, start_y = coordinates[0]
            map_ax.scatter(
                [start_x],
                [start_y],
                s=35,
                facecolor=COLORS["surface"],
                edgecolor=color,
                linewidth=1.6,
                zorder=4,
            )
        current_x, current_y = coordinates[-1]
        map_ax.scatter(
            [current_x],
            [current_y],
            s=46,
            facecolor=color,
            edgecolor=COLORS["surface"],
            linewidth=1.4,
            zorder=5,
        )
        current_points.append(
            {
                "id": item["id"],
                "label": item["label"],
                "x": current_x,
                "y": current_y,
                "color": color,
            }
        )

    label_positions = els_current_label_positions(series)
    for point in current_points:
        place_left = point["x"] >= 84
        label_x = point["x"] - 1.8 if place_left else point["x"] + 1.8
        map_ax.text(
            label_x,
            label_positions.get(point["id"], point["y"]),
            point["label"],
            ha="right" if place_left else "left",
            va="center",
            fontsize=8.2,
            color=point["color"],
            fontweight="bold",
            bbox={"facecolor": COLORS["surface"], "edgecolor": "none", "alpha": 0.78, "pad": 0.12},
            clip_on=True,
            zorder=6,
        )

    map_ax.text(97, 91, "발행부담", ha="right", va="center", fontsize=9.5, color=COLORS["red"], fontweight="bold")
    map_ax.text(97, 62, "헤지주의", ha="right", va="center", fontsize=9.5, color=COLORS["amber"], fontweight="bold")
    map_ax.text(97, 10, "발행기회", ha="right", va="center", fontsize=9.5, color=COLORS["green"], fontweight="bold")
    map_ax.text(4, 72, "선별", ha="left", va="center", fontsize=9.5, color=COLORS["muted"], fontweight="bold")
    map_ax.set_xlim(0, 100)
    map_ax.set_ylim(0, 100)
    map_ax.set_xticks([0, 50, 100])
    map_ax.set_yticks([0, 50, 100])
    map_ax.tick_params(axis="both", labelsize=9.5, colors=COLORS["muted"], length=0, pad=4)
    map_ax.grid(color=COLORS["line"], linewidth=0.65, alpha=0.75)
    map_ax.set_xlabel("상대 발행기회 →", fontsize=10.5, color=COLORS["ink"], labelpad=2)
    map_ax.set_ylabel("헤지부담 →", fontsize=10.5, color=COLORS["ink"], labelpad=2)
    for spine in map_ax.spines.values():
        spine.set_color(COLORS["line"])
        spine.set_linewidth(0.8)
    return map_ax


def parse_kst_datetime(value):
    text = str(value or "").strip().replace(" KST", "")
    for date_format in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, date_format).replace(tzinfo=KST)
        except ValueError:
            continue
    return None


def build_briefing_context(as_of, generated_at):
    as_of_text = str(as_of or "-")
    generated = parse_kst_datetime(generated_at)
    try:
        as_of_date = datetime.strptime(as_of_text, "%Y-%m-%d").date()
    except ValueError:
        as_of_date = None

    if generated and as_of_date and generated.hour < 12 and as_of_date < generated.date():
        return {
            "type": "morning-close",
            "title": "리스크 대시보드 아침 브리핑",
            "basisLabel": "전일 미국장 마감 반영",
            "detailLabel": f"기준일 {as_of_text} · {generated.strftime('%m.%d %H:%M')} 배치",
        }
    if generated and as_of_date and generated.hour >= 12 and as_of_date == generated.date():
        return {
            "type": "market-close",
            "title": "리스크 대시보드 장마감 브리핑",
            "basisLabel": "당일 국내장 마감 반영",
            "detailLabel": f"기준일 {as_of_text} · {generated.strftime('%m.%d %H:%M')} 배치",
        }
    return {
        "type": "general",
        "title": "리스크 대시보드 요약",
        "basisLabel": f"데이터 기준일 {as_of_text}",
        "detailLabel": f"산출 {generated_at}",
    }


def add_header(fig, eyebrow, title, briefing, compact=False, tight=False):
    if tight:
        add_text(fig, 0.06, 0.970, eyebrow.upper(), 12.5, "green", "bold")
        add_text(fig, 0.06, 0.927, title, 29, "ink", "bold")
        add_text(fig, 0.94, 0.961, briefing["basisLabel"], 12, "ink", "bold", ha="right")
        add_text(fig, 0.94, 0.938, briefing["detailLabel"], 10.5, "muted", ha="right")
        divider_y = 0.912
    else:
        add_text(fig, 0.06, 0.955, eyebrow.upper(), 13, "green", "bold")
        add_text(fig, 0.06, 0.912, title, 28 if compact else 31, "ink", "bold")
    if not tight and compact:
        add_text(
            fig,
            0.94,
            0.881,
            f"{briefing['basisLabel']} · {briefing['detailLabel']}",
            10.5,
            "muted",
            "bold",
            ha="right",
        )
        divider_y = 0.869
    elif not tight:
        add_text(fig, 0.94, 0.948, briefing["basisLabel"], 13, "ink", "bold", ha="right")
        add_text(fig, 0.94, 0.925, briefing["detailLabel"], 11, "muted", ha="right")
        divider_y = 0.892
    fig.add_artist(
        Line2D(
            [0.06, 0.94],
            [divider_y, divider_y],
            transform=fig.transFigure,
            color=COLORS["line"],
            linewidth=1,
        )
    )


def render_sentiment_card(
    dashboard,
    timeseries,
    ml_risk,
    els_risk,
    hmm_regime,
    output_path,
    briefing=None,
):
    market = next(section for section in dashboard["sections"] if section["id"] == "market")
    metadata = dashboard["metadata"]
    sentiment = 100 - weighted_score(market.get("indicators", []))
    level, tone, reading = sentiment_level(sentiment)
    points = build_sentiment_series(market, timeseries, metadata["asOf"])
    context = sentiment_context(points)

    fig = plt.figure(figsize=(WIDTH_PX / DPI, HEIGHT_PX / DPI), dpi=DPI, facecolor=COLORS["background"])
    briefing = briefing or build_briefing_context(metadata["asOf"], metadata["generatedAt"])
    add_header(fig, "Risk Monitoring", "시장 센티멘트", briefing)

    add_panel(fig, 0.055, 0.742, 0.89, 0.122, f"{tone}_soft", f"{tone}_soft")
    add_text(fig, 0.08, 0.832, "현재 시장 심리", 14.5, tone, "bold")
    add_text(fig, 0.08, 0.786, level, 32, "ink", "bold")
    add_text(fig, 0.08, 0.758, reading, 14.5, "muted")
    add_text(fig, 0.91, 0.807, f"{sentiment:.1f}", 43, tone, "bold", ha="right")
    add_text(fig, 0.91, 0.771, "/ 100", 14.5, "muted", "bold", ha="right")
    add_text(
        fig,
        0.91,
        0.752,
        f"6개월 {context['low']:.1f}~{context['high']:.1f} · {context['percentile']}백분위",
        13.5,
        "muted",
        ha="right",
    )

    add_panel(fig, 0.055, 0.474, 0.89, 0.232)
    add_text(fig, 0.08, 0.676, "센티멘트 흐름", 19, "ink", "bold")
    add_text(fig, 0.08, 0.648, "값 상승", 12.5, "quote_positive", "bold")
    add_text(fig, 0.142, 0.648, "= 시장 심리 개선(Risk-on)  ·", 12.5, "muted", "bold")
    add_text(fig, 0.363, 0.648, "값 하락", 12.5, "quote_negative", "bold")
    add_text(fig, 0.425, 0.648, "= 시장 심리 악화(Risk-off)", 12.5, "muted", "bold")
    changes = (("1D", 1), ("1W", 5), ("1M", 20))
    for index, (label, offset) in enumerate(changes):
        value = (-timeseries["changeFromClose"] if offset == 1 and "changeFromClose" in timeseries
                 else point_change(points, offset))
        change_color = signed_value_tone(value, threshold=0.05)
        x = 0.69 + index * 0.08
        add_text(fig, x, 0.683, label, 13.5, "muted", "bold", ha="center")
        add_text(fig, x, 0.660, signed_point(value), 15, change_color, "bold", ha="center")

    trend_ax = fig.add_axes([0.08, 0.505, 0.83, 0.135], facecolor="none")
    x_values = list(range(len(points)))
    y_values = [point["value"] for point in points]
    y_lower, y_upper = sentiment_axis_bounds(y_values)
    trend_ax.axhspan(0, 35, color=COLORS["red_soft"], alpha=0.55)
    trend_ax.axhspan(35, 50, color=COLORS["amber_soft"], alpha=0.35)
    trend_ax.axhspan(50, 65, color=COLORS["blue_soft"], alpha=0.3)
    trend_ax.axhspan(65, 100, color=COLORS["green_soft"], alpha=0.35)
    trend_ax.plot(x_values, y_values, color=COLORS[tone], linewidth=3.2)
    trend_ax.fill_between(x_values, y_values, y_lower, color=COLORS[tone], alpha=0.08)
    trend_ax.scatter([x_values[-1]], [y_values[-1]], s=72, color=COLORS[tone], edgecolor="white", linewidth=2, zorder=4)
    trend_ax.set_xlim(0, max(1, len(points) - 1))
    trend_ax.set_ylim(y_lower, y_upper)
    tick_indexes = sorted({0, len(points) // 3, (len(points) * 2) // 3, len(points) - 1})
    trend_ax.set_xticks(tick_indexes)
    trend_ax.set_xticklabels(
        [points[index]["date"][5:].replace("-", ".") for index in tick_indexes], fontsize=13.5, color=COLORS["muted"]
    )
    trend_ax.set_yticks(axis_ticks(y_lower, y_upper))
    trend_ax.tick_params(axis="y", labelsize=13.5, colors=COLORS["muted"], length=0)
    trend_ax.tick_params(axis="x", length=0, pad=7)
    trend_ax.grid(axis="y", color=COLORS["line"], linewidth=0.7, alpha=0.8)
    for spine in trend_ax.spines.values():
        spine.set_visible(False)

    ml_risk_off = float(ml_risk.get("latest", {}).get("riskOffProbabilityPct", 0))
    els_score = float(els_risk.get("basket", {}).get("score", 0))
    ml_crash_probability = float(ml_risk.get("latest", {}).get("crash5d5pctProbabilityPct", 0))
    els_basket = els_risk.get("basket", {})
    hmm_basket = hmm_regime.get("basket", {})
    signal_items = (
        ("ML 향후심리", 100 - ml_risk_off, f"Risk-off {ml_risk_off:.1f}% · -5% {ml_crash_probability:.1f}%"),
        (
            "ELS 바스켓 심리",
            100 - els_score,
            f"{els_basket.get('bucket', '-')} · 취약 {els_basket.get('worstIndex', '-')}",
        ),
        ("HMM 시장 레짐", None, hmm_basket.get("regime", "-")),
    )
    for index, (label, value, detail) in enumerate(signal_items):
        x = 0.055 + index * 0.302
        add_panel(fig, x, 0.324, 0.286, 0.112)
        add_text(fig, x + 0.022, 0.408, label, 14.5, "muted", "bold")
        if value is None:
            hmm_tone = hmm_basket.get("tone", "blue")
            display_tone = hmm_tone if hmm_tone in COLORS else "blue"
            add_text(fig, x + 0.022, 0.370, detail, 18, display_tone, "bold")
            add_text(
                fig,
                x + 0.022,
                0.342,
                f"회피 {hmm_basket.get('riskOffCount', 0)} · 고변동 {hmm_basket.get('highVolBullCount', 0)} · 안정 {hmm_basket.get('stableCount', 0)}",
                13,
                "muted",
            )
        else:
            display_tone = score_tone(value)
            add_text(fig, x + 0.022, 0.366, f"{value:.1f}", 27, display_tone, "bold")
            add_text(fig, x + 0.022, 0.341, detail, 13.5, "muted")

    add_panel(fig, 0.055, 0.075, 0.89, 0.207)
    add_text(fig, 0.08, 0.252, "주요 변동 지표", 19, "ink", "bold")
    add_text(fig, 0.91, 0.252, "+ 초록 · - 빨강", 12.5, "muted", "bold", ha="right")
    fig.add_artist(
        Line2D([0.5, 0.5], [0.10, 0.225], transform=fig.transFigure, color=COLORS["line"], linewidth=1)
    )
    movement_groups = (
        ("전일 대비", top_indicator_sentiment_moves(market, timeseries, 1)),
        ("1주 대비", top_indicator_sentiment_moves(market, timeseries, 5)),
    )
    for column, (label, moves) in enumerate(movement_groups):
        x = 0.08 + column * 0.46
        add_text(fig, x, 0.218, label, 14, "muted", "bold")
        for row, item in enumerate(moves):
            y = 0.181 - row * 0.043
            change = item["change"]
            change_tone, direction = sentiment_move_visual(change)
            fig.add_artist(
                Line2D(
                    [x, x + 0.006],
                    [y + 0.006, y + 0.006],
                    transform=fig.transFigure,
                    color=COLORS[change_tone],
                    linewidth=5,
                    solid_capstyle="round",
                )
            )
            add_text(fig, x + 0.016, y, compact_indicator_name(item), 15.5, "ink", "bold")
            add_text(
                fig,
                x + 0.38,
                y,
                f"{direction} {signed_point(change)}",
                14.5,
                change_tone,
                "bold",
                ha="right",
            )

    add_text(fig, 0.06, 0.034, "통합 리스크 모니터링 대시보드", 11.5, "muted")
    add_text(fig, 0.94, 0.034, "세부 지표는 링크에서 확인", 11.5, "muted", ha="right")
    fig.savefig(output_path, dpi=DPI, facecolor=COLORS["background"])
    plt.close(fig)


def render_els_card(dashboard, els_risk, output_path, briefing=None, hmm_regime=None):
    metadata = dashboard["metadata"]
    issuance_map = els_risk["issuanceHedgeMap"]
    basket = issuance_map["basket"]
    tone = ELS_STANCE_TONES.get(basket.get("tone"), "amber")
    index_rows = build_els_index_rows(els_risk, hmm_regime)
    if not index_rows:
        raise ValueError("ELS 기초지수 시계열이 없습니다.")

    fig = plt.figure(figsize=(WIDTH_PX / DPI, HEIGHT_PX / DPI), dpi=DPI, facecolor=COLORS["background"])
    briefing = briefing or build_briefing_context(metadata["asOf"], metadata["generatedAt"])
    add_header(fig, "ELS Issuance & Hedge", "ELS 발행·헤지 맵", briefing, tight=True)

    add_panel(fig, 0.055, 0.825, 0.89, 0.064, f"{tone}_soft", f"{tone}_soft")
    add_text(fig, 0.08, 0.864, "바스켓 판단", 11.5, tone, "bold")
    add_text(fig, 0.08, 0.834, basket["stance"], 21, "ink", "bold")
    add_text(fig, 0.38, 0.864, "상대 발행기회", 10.5, "muted", "bold")
    add_text(fig, 0.38, 0.833, f"{float(basket['opportunityScore']):.1f}", 19, "green", "bold")
    add_text(fig, 0.55, 0.864, "헤지부담", 10.5, "muted", "bold")
    add_text(fig, 0.55, 0.833, f"{float(basket['hedgeBurdenScore']):.1f}", 19, tone, "bold")
    add_text(fig, 0.91, 0.861, f"기회 · {basket['topOpportunityIndex']}", 10.5, "muted", "bold", ha="right")
    add_text(fig, 0.91, 0.834, f"부담 · {basket['topBurdenIndex']}", 10.5, "muted", "bold", ha="right")

    render_compact_els_trajectory_map(fig, issuance_map)

    add_panel(fig, 0.055, 0.061, 0.89, 0.401)
    add_text(fig, 0.08, 0.435, "지수별 흐름·수익률·변동성", 17, "ink", "bold")
    add_text(fig, 0.91, 0.435, "상승 빨강 · 하락 파랑", 10.5, "muted", "bold", ha="right")

    return_positions = [0.405 + index * 0.069 for index in range(len(ELS_RETURN_FIELDS))]
    headers = (
        ("지수 · 판단", 0.08, "left"),
        ("최근 6개월 흐름", 0.275, "center"),
        *((label, x, "right") for (label, _), x in zip(ELS_RETURN_FIELDS, return_positions)),
        ("고점 대비\n252D 종가", 0.845, "right"),
        ("변동성", 0.925, "right"),
    )
    for label, x, alignment in headers:
        add_text(fig, x, 0.402, label, 10.5, "muted", "bold", ha=alignment)
    fig.add_artist(
        Line2D([0.075, 0.925], [0.387, 0.387], transform=fig.transFigure, color=COLORS["line"], linewidth=1.1)
    )

    row_height = 0.063
    for row_index, item in enumerate(index_rows):
        center_y = 0.350 - row_index * row_height
        color = ELS_COLORS.get(item["id"], COLORS["blue"])
        opportunity = item["opportunityScore"]
        burden = item["hedgeBurdenScore"]
        score_detail = (
            f"기{opportunity:.0f}/부{burden:.0f}"
            if opportunity is not None and burden is not None
            else "기–/부–"
        )
        date_label = str(item["lastDate"])[5:].replace("-", ".") if len(str(item["lastDate"])) >= 10 else str(item["lastDate"])

        fig.add_artist(
            Line2D([0.08, 0.091], [center_y + 0.018, center_y + 0.018], transform=fig.transFigure, color=color, linewidth=3.5)
        )
        add_text(fig, 0.10, center_y + 0.009, item["label"], 15.5, "ink", "bold")
        add_text(fig, 0.10, center_y - 0.009, item["stance"], 10.5, item["stanceTone"], "bold")
        add_text(fig, 0.10, center_y - 0.026, f"{date_label} · {score_detail}", 9, "muted")

        sparkline = item["sparkline"]
        if len(sparkline) >= 2:
            chart_ax = fig.add_axes([0.215, center_y - 0.020, 0.12, 0.040], facecolor="none")
            chart_values = [float(point["close"]) for point in sparkline]
            range_return = (chart_values[-1] / chart_values[0] - 1) * 100
            end_tone = els_return_tone(range_return)
            chart_ax.plot(range(len(chart_values)), chart_values, color=COLORS[end_tone], linewidth=1.5)
            chart_ax.scatter(
                [len(chart_values) - 1],
                [chart_values[-1]],
                s=20,
                color=COLORS[end_tone],
                edgecolor="white",
                linewidth=0.7,
                zorder=3,
            )
            chart_range = max(chart_values) - min(chart_values)
            padding = chart_range * 0.12 or max(abs(chart_values[-1]) * 0.005, 0.01)
            chart_ax.set_xlim(0, max(1, len(chart_values) - 1))
            chart_ax.set_ylim(min(chart_values) - padding, max(chart_values) + padding)
            chart_ax.axis("off")
        else:
            add_text(fig, 0.275, center_y - 0.005, "–", 13, "muted", "bold", ha="center")

        for column_index, (_, field) in enumerate(ELS_RETURN_FIELDS):
            value = item["returns"].get(field)
            add_text(
                fig,
                return_positions[column_index],
                center_y - 0.005,
                format_els_return(value),
                11.5,
                els_return_tone(value),
                "bold",
                ha="right",
            )

        # 6개월 스파크라인으로 낙폭을 추정하지 않고 원천의 252거래일 계산값을 사용합니다.
        drawdown = item["drawdown252dPct"]
        drawdown_text = "–" if drawdown is None else f"{drawdown + 0.0:.2f}%"
        add_text(fig, 0.845, center_y - 0.005, drawdown_text, 11.5, els_return_tone(drawdown), "bold", ha="right")

        volatility = item["volatility"]
        add_text(fig, 0.925, center_y + 0.006, volatility["label"], 8.5, "muted", "bold", ha="right")
        volatility_text = (
            "–"
            if volatility["value"] is None
            else f"{volatility['value']:.1f}{volatility['suffix']}"
        )
        add_text(fig, 0.925, center_y - 0.013, volatility_text, 13, volatility["tone"], "bold", ha="right")

        if row_index < len(index_rows) - 1:
            divider_y = center_y - row_height / 2
            fig.add_artist(
                Line2D(
                    [0.075, 0.925],
                    [divider_y, divider_y],
                    transform=fig.transFigure,
                    color=COLORS["line"],
                    linewidth=0.65,
                    alpha=0.8,
                )
            )

    add_text(fig, 0.06, 0.029, "지수 종가 · VIX · VKOSPI · 20D 연율화 실현변동성", 10.5, "muted")
    add_text(fig, 0.94, 0.029, "기간수익률은 각 기준시점 직전 종가 대비", 10.5, "muted", ha="right")
    add_text(fig, 0.94, 0.013, "고점 대비: 최근 252거래일 최고 종가 기준", 10.5, "muted", ha="right")
    fig.savefig(output_path, dpi=DPI, facecolor=COLORS["background"])
    plt.close(fig)


def market_direction_height(item_count, group_count):
    """기존 행 간격을 유지하면서 하단 여백까지 확보할 그림 높이입니다."""
    required_height = item_count * 0.031 + group_count * 0.0265
    return max(HEIGHT_PX, math.ceil(HEIGHT_PX * required_height / 0.625 / 50) * 50)


def render_market_direction_card(market_indexes, output_path, briefing=None):
    use_live_snapshots = not briefing or briefing.get("type") != "morning-close"
    groups = []
    for group in MARKET_TREND_GROUPS:
        items = [
            item
            for item in (
                analyze_market_trend(
                    definition,
                    market_indexes,
                    use_live_snapshots=use_live_snapshots,
                )
                for definition in group["items"]
            )
            if item
        ]
        if items:
            groups.append({**group, "items": items})
    items = [item for group in groups for item in group["items"]]
    if not items:
        raise ValueError("금리·환율·원자재·운임 시계열이 없습니다.")

    latest_date = max(item["latest"]["date"] for item in items)
    persistent = sorted(
        (item for item in items if item["persistent"]),
        key=lambda item: abs(item["one_month_change"]),
        reverse=True,
    )
    narrative = (
        " · ".join(f"{item['label']} {item['direction_label']}" for item in persistent[:3])
        if persistent
        else "최근 관측은 자산별 혼조가 우세"
    )

    # 항목이 늘면 그림 높이만 늘려 글자 크기와 행 간격을 유지합니다.
    height_px = market_direction_height(len(items), len(groups))
    layout_scale = height_px / HEIGHT_PX
    fig = plt.figure(figsize=(WIDTH_PX / DPI, height_px / DPI), dpi=DPI, facecolor=COLORS["background"])
    briefing = briefing or build_briefing_context(
        latest_date,
        market_indexes.get("generatedAt", "-"),
    )
    add_header(
        fig,
        "Cross-Asset Direction",
        "금리·환율·원자재·운임·비트코인 방향성",
        briefing,
        compact=True,
    )

    add_panel(fig, 0.055, 0.768, 0.89, 0.098, "blue_soft", "blue_soft")
    add_text(fig, 0.08, 0.838, "최근 방향 지속 신호", 14.5, "blue", "bold")
    add_text(fig, 0.08, 0.796, narrative, 15.5, "ink", "bold")
    add_text(fig, 0.91, 0.813, str(len(persistent)), 30, "blue", "bold", ha="right")
    add_text(fig, 0.91, 0.785, "지속 방향", 12.5, "muted", "bold", ha="right")

    add_panel(fig, 0.055, 0.060, 0.89, 0.692)
    row_height = 0.031 / layout_scale
    group_header_height = 0.025 / layout_scale
    group_gap = 0.0015 / layout_scale

    common_header_y = 0.731
    column_headers = (
        ("지표", 0.08, "left"),
        ("최근 약 3개월 흐름", 0.285, "center"),
        ("현재", 0.48, "right"),
        ("1일", 0.57, "right"),
        ("1주", 0.66, "right"),
        ("1개월", 0.75, "right"),
        ("방향 판독", 0.91, "right"),
    )
    for label, x, alignment in column_headers:
        add_text(fig, x, common_header_y, label, 12.5, "muted", "bold", ha=alignment)
    fig.add_artist(
        Line2D(
            [0.075, 0.925],
            [0.718, 0.718],
            transform=fig.transFigure,
            color=COLORS["line"],
            linewidth=1.1,
        )
    )
    current_top = 0.700

    for group_index, group in enumerate(groups):
        header_y = current_top
        band_y = header_y - 0.021 / layout_scale
        add_band(fig, 0.072, band_y, 0.853, 0.018 / layout_scale)
        add_text(fig, 0.085, band_y + 0.002 / layout_scale, group["label"], 13.5, "blue", "bold", va="bottom")

        row_top = header_y - group_header_height
        for row_index, item in enumerate(group["items"]):
            row_y = row_top - row_index * row_height
            tone = market_direction_visual(item)
            label_tone = market_direction_label_tone(item)
            one_day_tone = market_quote_tone(item["one_day_change"])
            one_week_tone = market_quote_tone(item["one_week_change"])
            one_month_tone = market_quote_tone(item["one_month_change"])
            add_text(fig, 0.08, row_y - 0.010 / layout_scale, item["label"], 15.5, "ink", "bold")
            add_text(fig, 0.08, row_y - 0.027 / layout_scale, item["latest_label"], 11.5, "muted")

            chart_ax = fig.add_axes([0.19, row_y - 0.031 / layout_scale, 0.18, 0.025 / layout_scale], facecolor="none")
            chart_values = [float(point["close"]) for point in item["chart_rows"]]
            chart_ax.plot(range(len(chart_values)), chart_values, color=COLORS["muted"], linewidth=2.3)
            chart_ax.scatter(
                [len(chart_values) - 1],
                [chart_values[-1]],
                s=25,
                color=COLORS[tone],
                edgecolor="white",
                linewidth=0.8,
                zorder=3,
            )
            chart_range = max(chart_values) - min(chart_values)
            padding = chart_range * 0.12 or max(abs(chart_values[-1]) * 0.005, 0.01)
            chart_ax.set_xlim(0, max(1, len(chart_values) - 1))
            chart_ax.set_ylim(min(chart_values) - padding, max(chart_values) + padding)
            chart_ax.axis("off")

            add_text(
                fig,
                0.48,
                row_y - 0.021 / layout_scale,
                format_market_trend_value(item["latest"]["close"], item["type"]),
                14.5,
                "ink",
                "bold",
                ha="right",
            )
            add_text(
                fig,
                0.57,
                row_y - 0.021 / layout_scale,
                format_market_trend_change(item["one_day_change"], item["type"]),
                15,
                one_day_tone,
                "bold",
                ha="right",
            )
            add_text(
                fig,
                0.66,
                row_y - 0.021 / layout_scale,
                format_market_trend_change(item["one_week_change"], item["type"]),
                15,
                one_week_tone,
                "bold",
                ha="right",
            )
            add_text(
                fig,
                0.75,
                row_y - 0.021 / layout_scale,
                format_market_trend_change(item["one_month_change"], item["type"]),
                15,
                one_month_tone,
                "bold",
                ha="right",
            )
            add_text(
                fig,
                0.91,
                row_y - 0.010 / layout_scale,
                item["direction_label"],
                15,
                label_tone,
                "bold",
                ha="right",
            )
            add_text(fig, 0.91, row_y - 0.027 / layout_scale, item["persistence"], 11.5, "muted", ha="right")

            if row_index < len(group["items"]) - 1:
                fig.add_artist(
                    Line2D(
                        [0.075, 0.925],
                        [row_y - row_height + 0.002, row_y - row_height + 0.002],
                        transform=fig.transFigure,
                        color=COLORS["line"],
                        linewidth=0.55,
                        alpha=0.7,
                    )
                )
        current_top = row_top - len(group["items"]) * row_height - group_gap

    add_text(fig, 0.06, 0.027, "Naver Pay 증권 시장지표 · BTC/KRW", 11.5, "muted")
    add_text(fig, 0.94, 0.027, "일간 10회 · 주간 6회 방향 지속성 판독", 11.5, "muted", ha="right")
    fig.savefig(output_path, dpi=DPI, facecolor=COLORS["background"])
    plt.close(fig)


def write_manifest(
    output_dir,
    dashboard,
    els_risk,
    market_indexes,
    dashboard_url,
    sentiment_path,
    els_path,
    direction_path,
    briefing,
):
    metadata = dashboard["metadata"]
    as_of = metadata["asOf"]
    market_generated_at = metadata.get("generatedAt", "-")
    els_generated_at = els_risk.get("generatedAt", "-")
    direction_generated_at = market_indexes.get("generatedAt", "-")
    if briefing.get("type") != "morning-close":
        direction_generated_at = market_indexes.get("liveSnapshotsGeneratedAt") or direction_generated_at
    sentiment_url = dashboard_tab_url(dashboard_url, "sentiment")
    els_url = dashboard_tab_url(dashboard_url, "els-issuance")
    direction_url = dashboard_tab_url(dashboard_url, "summary")
    album_caption = (
        f"<b>{html.escape(briefing['title'])}</b>\n"
        f"기준: {html.escape(briefing['basisLabel'])}\n"
        f"데이터 기준일: {html.escape(as_of)}\n"
        f"갱신시각: 시장 {html.escape(market_generated_at)} · ELS {html.escape(els_generated_at)}\n"
        f"방향성 {html.escape(direction_generated_at)}\n"
        "시장 센티멘트, ELS 발행·헤지, 금리·환율·원자재·운임·비트코인 방향성입니다.\n"
        f'<a href="{html.escape(sentiment_url)}">센티멘트 상세</a> · '
        f'<a href="{html.escape(els_url)}">ELS 발행·헤지 상세</a> · '
        f'<a href="{html.escape(direction_url)}">방향성 상세</a>'
    )
    manifest = {
        "generatedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "asOf": as_of,
        "briefingType": briefing["type"],
        "basisLabel": briefing["basisLabel"],
        "detailLabel": briefing["detailLabel"],
        "marketGeneratedAt": market_generated_at,
        "elsGeneratedAt": els_generated_at,
        "directionGeneratedAt": direction_generated_at,
        "dashboardUrl": dashboard_url,
        "albumCaptionHtml": album_caption,
        "cards": [
            {
                "id": "sentiment",
                "title": "시장 센티멘트",
                "path": sentiment_path.name,
                "detailUrl": sentiment_url,
            },
            {
                "id": "els-issuance",
                "title": "ELS 발행·헤지 맵",
                "path": els_path.name,
                "detailUrl": els_url,
            },
            {
                "id": "market-direction",
                "title": "금리·환율·원자재·운임·비트코인 방향성",
                "path": direction_path.name,
                "detailUrl": direction_url,
            },
        ],
    }
    manifest_path = output_dir / "dashboard-cards.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


def generate_cards(
    dashboard_path,
    timeseries_path,
    ml_risk_path,
    els_risk_path,
    hmm_regime_path,
    market_indexes_path,
    output_dir,
    dashboard_url=DEFAULT_DASHBOARD_URL,
):
    configure_font()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    dashboard = load_json(dashboard_path)
    timeseries = load_json(timeseries_path)
    ml_risk = load_json(ml_risk_path)
    els_risk = load_json(els_risk_path)
    hmm_regime = load_json(hmm_regime_path)
    market_indexes = load_json(market_indexes_path)
    metadata = dashboard["metadata"]
    briefing = build_briefing_context(metadata["asOf"], metadata.get("generatedAt", ""))

    sentiment_path = output_dir / "market-sentiment.png"
    els_path = output_dir / "els-issuance-hedge-map.png"
    direction_path = output_dir / "market-direction.png"
    render_sentiment_card(
        dashboard,
        timeseries,
        ml_risk,
        els_risk,
        hmm_regime,
        sentiment_path,
        briefing,
    )
    render_els_card(dashboard, els_risk, els_path, briefing, hmm_regime=hmm_regime)
    render_market_direction_card(market_indexes, direction_path, briefing)
    manifest_path = write_manifest(
        output_dir,
        dashboard,
        els_risk,
        market_indexes,
        dashboard_url,
        sentiment_path,
        els_path,
        direction_path,
        briefing,
    )
    return sentiment_path, els_path, direction_path, manifest_path


def parse_args():
    parser = argparse.ArgumentParser(description="Render Telegram-ready dashboard summary cards.")
    parser.add_argument("--dashboard", default=ROOT / "data" / "risk-dashboard.json")
    parser.add_argument("--timeseries", default=ROOT / "data" / "market-risk-timeseries.json")
    parser.add_argument("--ml-risk", default=ROOT / "data" / "ml-risk-signal.json")
    parser.add_argument("--els-risk", default=ROOT / "data" / "els-index-risk.json")
    parser.add_argument("--hmm-regime", default=ROOT / "data" / "hmm-regime.json")
    parser.add_argument("--market-indexes", default=ROOT / "data" / "naver-marketindex-history.json")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--dashboard-url", default=os.environ.get("RISK_DASHBOARD_URL", DEFAULT_DASHBOARD_URL))
    return parser.parse_args()


def main():
    args = parse_args()
    paths = generate_cards(
        dashboard_path=args.dashboard,
        timeseries_path=args.timeseries,
        ml_risk_path=args.ml_risk,
        els_risk_path=args.els_risk,
        hmm_regime_path=args.hmm_regime,
        market_indexes_path=args.market_indexes,
        output_dir=args.output_dir,
        dashboard_url=args.dashboard_url,
    )
    print("Generated Telegram dashboard cards:")
    for path in paths:
        print(path)


if __name__ == "__main__":
    main()
