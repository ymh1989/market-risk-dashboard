import argparse
import hashlib
import html
import json
import logging
import math
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from local_llm_transport import request_settings
from news_digest_cache import load_prepared_digest
from send_telegram_dashboard_cards import (
    DEFAULT_DASHBOARD_URL,
    public_data_url,
)


ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
KST = timezone(timedelta(hours=9), "KST")
NEW_YORK = ZoneInfo("America/New_York")

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "qwen3.5:9b-q4_K_M"
DEFAULT_COMMENTARY_TIMES = "08:30,12:30,16:10"
PUBLIC_BRIEFING_FILES = {
    "dashboard": "risk-dashboard.json",
    "timeseries": "market-risk-timeseries.json",
    "breadth": "kospi-breadth.json",
    "pipeline": "pipeline-status.json",
    "marketHistory": "market-history-cache.json",
    "marketIndexes": "naver-marketindex-history.json",
    "els": "els-index-risk.json",
}

GROUP_LABELS = {
    "crash": "급락 스트레스",
    "overheating": "과열·쏠림",
    "liquidity": "거래 유동성",
    "flow": "외국인 보유비중 수급",
    "macro": "거시환경",
    "ai_semi": "AI·반도체",
}

NARRATIVES = {
    "price_under_pressure": {
        "risk_view": "경계",
        "headline": "지수 하락에도 종합 부담은 보합·완화",
        "summary": "종합점수만으로는 당일 낙폭을 설명하기 어려운 구간. 가격 충격과 다른 위험 요인의 상쇄 여부 확인.",
    },
    "price_rebound": {
        "risk_view": "혼조",
        "headline": "지수 반등에도 종합 부담은 확대",
        "summary": "가격 반등과 다른 시장 위험의 완화를 구분할 필요.",
    },
    "morning_cross_asset_caution": {
        "risk_view": "혼조",
        "headline": "미국 주가·변동성·금리 혼조",
        "summary": "미국 주가, 반도체, 변동성과 금리 방향이 엇갈린 구간. 국내 위험점수 변화와 별개로 성장주 민감도와 환율 전이를 확인할 필요.",
    },
    "morning_risk_off": {
        "risk_view": "악화",
        "headline": "미국 위험선호 약화, 국내 전이 여부 점검",
        "summary": "미국 주가·반도체와 변동성이 함께 위험회피 방향으로 움직인 구간. 환율과 국내 대형주 수급의 동반 악화 여부를 우선 확인.",
    },
    "morning_risk_on": {
        "risk_view": "완화",
        "headline": "미국 위험선호 개선, 국내 참여도 확인",
        "summary": "미국 주가와 반도체가 오르고 변동성은 낮아진 구간. 국내에서는 외국인 수급과 시장 확산도의 동행 여부를 확인.",
    },
    "flow_breadth_divergence": {
        "risk_view": "경계",
        "headline": "시장 확산은 양호, 외국인·프로그램 수급은 제약",
        "summary": "시장 내부 회복과 시가총액 상위 종목의 수급이 엇갈리는 구간. 종합점수 완화만으로 방향성을 단정하기보다 수급 확인이 우선.",
    },
    "easing_with_residual_price": {
        "risk_view": "완화",
        "headline": "관측 부담 완화, 잔존 가격 위험 점검",
        "summary": "거시 부담 완화와 가격 위험이 공존하는 구간. 점수 하락보다 위험 구성과 수급의 동행 여부 확인이 우선.",
    },
    "broad_easing": {
        "risk_view": "완화",
        "headline": "시장 부담 완화, 회복의 폭 확인",
        "summary": "주요 위험지표가 함께 낮아지는 구간. 수급과 시장 확산도까지 동반되는지 확인할 필요.",
    },
    "risk_reacceleration": {
        "risk_view": "악화",
        "headline": "시장 부담 확대, 방어적 점검 우선",
        "summary": "단기 위험지표가 다시 높아지는 구간. 가격과 수급의 추가 악화 여부를 우선 확인.",
    },
    "mixed_stress": {
        "risk_view": "중립",
        "headline": "종합 부담 정체, 내부 구성 변화 확인",
        "summary": "총점 변화는 제한적이나 위험 요인 사이의 상쇄 가능성. 높은 기여요인과 직접 수급을 함께 점검.",
    },
}

SYSTEM_PROMPT = """당신은 한국 증권사 시장리스크팀의 아침·점심·장마감 브리핑 편집자다.

입력에는 Python이 검증한 근거 후보가 들어 있다. 판독문은 코드가 결정하므로, 현재 시점에 팀원이 먼저 봐야 할 핵심 근거와 확인 항목만 고른다.

선택 원칙:
- driver_ids와 watch_ids는 입력에 제공된 ID만 사용한다.
- 아침에는 미국 주가·반도체, 변동성·금리, 환율·에너지 후보 가운데 최소 두 개를 고른다.
- 점심과 장마감에는 domestic-index가 제공되면 반드시 고른다. 당일 확산도·수급이 없다면 환율·변동성을 우선한다.
- signals는 Python이 계산한 방향·지속성·괴리·변화 폭 태그다. 현재 위험을 구분하는 데 사용한다.
- freshness가 지연 또는 직전 관측이면 최신값처럼 표현하지 않는다.
- 점수 하락을 주가 상승 신호로 단정하지 않는다.
- 수급, 시장 확산도, 가격 스트레스가 엇갈리면 그 괴리를 우선한다.
- 프로그램 순매매는 투자자 분류와 중복될 수 있으므로 합산하지 않는다.
- 출력은 JSON 하나만 반환한다.
"""


class MarketCommentaryError(RuntimeError):
    pass


def _load_env_file(path=ENV_FILE):
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return float(default)
    try:
        value = float(raw)
    except ValueError as error:
        raise MarketCommentaryError(f"{name} must be a number") from error
    if value <= 0:
        raise MarketCommentaryError(f"{name} must be greater than zero")
    return value


def _parse_schedule_times(raw_value):
    parsed = set()
    for raw in str(raw_value or "").split(","):
        value = raw.strip()
        if not value:
            continue
        try:
            hour_text, minute_text = value.split(":", 1)
            hour, minute = int(hour_text), int(minute_text)
        except (TypeError, ValueError) as error:
            raise MarketCommentaryError(f"잘못된 코멘트 시각: {value}") from error
        if not 0 <= hour <= 23 or not 0 <= minute <= 59:
            raise MarketCommentaryError(f"잘못된 코멘트 시각: {value}")
        parsed.add((hour, minute))
    return parsed


def market_commentary_enabled():
    return _env_bool("MARKET_COMMENTARY_ENABLED", True)


def market_commentary_mode():
    mode = os.environ.get("MARKET_COMMENTARY_MODE", "shadow").strip().lower()
    if mode not in {"shadow", "send"}:
        raise MarketCommentaryError("MARKET_COMMENTARY_MODE must be shadow or send")
    return mode


def should_build_market_commentary(target_at):
    if not market_commentary_enabled() or target_at.weekday() >= 5:
        return False
    times = _parse_schedule_times(
        os.environ.get("MARKET_COMMENTARY_TIMES", DEFAULT_COMMENTARY_TIMES)
    )
    return (target_at.hour, target_at.minute) in times


def briefing_profile(target_at):
    if target_at.hour < 10:
        return {
            "id": "morning",
            "title": "아침 시장 코멘트",
            "basis": "국내 전일 마감과 미국장 EOD 공개값",
            "focus": "글로벌 거시환경, 환율, 금리, 변동성과 당일 확인 조건",
        }
    if target_at.hour < 14:
        return {
            "id": "midday",
            "title": "점심 시장 코멘트",
            "basis": "오전 중 공개된 시장값과 직전 확정 수급",
            "focus": "오전 가격 흐름, 수급 제약, 시장 확산과 장 후반 확인 조건",
        }
    return {
        "id": "close",
        "title": "장마감 시장 코멘트",
        "basis": "장마감 무렵 공개값과 최근 확정 수급",
        "focus": "당일 시장 결과, 확산도, 직접 수급과 다음 영업일 잔존 위험",
    }


def _market_section(dashboard):
    for section in dashboard.get("sections", []):
        if section.get("id") == "market":
            return section
    raise MarketCommentaryError("risk-dashboard.json에 market 섹션이 없습니다.")


def _number(value, default=None):
    if isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _risk_label(score, thresholds):
    for threshold in thresholds:
        minimum = _number(threshold.get("min"), -math.inf)
        maximum = _number(threshold.get("max"), math.inf)
        if minimum <= score < maximum:
            return str(threshold.get("label") or "판정 보류")
    return "판정 보류"


def _positive_indicators(section):
    rows = []
    for raw in section.get("indicators", []):
        weight = _number(raw.get("weight"), 0.0)
        score = _number(raw.get("value"))
        if weight <= 0 or score is None:
            continue
        row = dict(raw)
        row["weight"] = weight
        row["value"] = score
        row["contribution"] = _number(raw.get("contribution"), score * weight)
        rows.append(row)
    if not rows:
        raise MarketCommentaryError("가중치가 있는 시장리스크 지표가 없습니다.")
    return rows


def _score_history(indicators, timeseries, current_date, current_score):
    series_map = timeseries.get("series") or {}
    weights = {row["id"]: row["weight"] for row in indicators}
    points_by_date = {}
    for indicator_id in weights:
        for point in series_map.get(indicator_id, []):
            date = str(point.get("date") or "")
            value = _number(point.get("value"))
            if date and value is not None and (not current_date or date <= current_date):
                points_by_date.setdefault(date, {})[indicator_id] = value

    latest = {}
    history = []
    total_weight = sum(weights.values())
    for date in sorted(points_by_date):
        latest.update(points_by_date[date])
        available_weight = sum(weights[key] for key in latest if key in weights)
        if available_weight < min(0.9, total_weight * 0.9):
            continue
        score = sum(latest[key] * weights[key] for key in latest if key in weights)
        score *= total_weight / available_weight
        history.append({"date": date, "score": round(score, 4)})

    if history and history[-1]["date"] == current_date:
        history[-1]["score"] = current_score
    elif current_date:
        history.append({"date": current_date, "score": current_score})
    if not history:
        history.append({"date": current_date, "score": current_score})
    return history


def _change_from_offset(history, offset):
    if len(history) <= offset:
        return None
    return round(history[-1]["score"] - history[-(offset + 1)]["score"], 2)


def _latest_on_or_before(points, cutoff):
    selected = None
    for point in points:
        date = str(point.get("date") or "")
        value = _number(point.get("value"))
        if date and date <= cutoff and value is not None:
            selected = value
    return selected


def _format_signed(value, suffix=""):
    if value is None:
        return "확인 전"
    return f"{value:+.1f}{suffix}"


def _format_trillion(eok):
    value = _number(eok)
    if value is None:
        return "확인 전"
    if abs(value) < 10000:
        return f"{value:+,.1f}억원" if value else "0억원"
    return f"{value / 10000:+.2f}조원"

def _series_snapshot(points):
    latest_by_date = {}
    for point in points or []:
        date = str(point.get("date") or "")
        value = _number(point.get("close"), _number(point.get("value")))
        if date and value is not None:
            latest_by_date[date] = value
    ordered = sorted(latest_by_date.items())
    if not ordered:
        return None
    current_date, current_value = ordered[-1]

    def pct_change(offset):
        if len(ordered) <= offset:
            return None
        past_value = ordered[-(offset + 1)][1]
        if past_value == 0:
            return None
        return round((current_value / past_value - 1) * 100, 4)

    def absolute_change(offset):
        if len(ordered) <= offset:
            return None
        past_value = ordered[-(offset + 1)][1]
        return round(current_value - past_value, 6)

    return {
        "date": current_date,
        "previousDate": ordered[-2][0] if len(ordered) > 1 else None,
        "value": current_value,
        "change1dPct": pct_change(1),
        "change5dPct": pct_change(5),
        "change1dAbs": absolute_change(1),
        "change5dAbs": absolute_change(5),
    }


def _market_moves(market_history=None, market_indexes=None):
    history = market_history or {}
    indexes = market_indexes or {}
    yahoo = history.get("yahoo") or {}
    index_series = indexes.get("series") or {}
    specs = {
        "spx": (yahoo, "spx"),
        "sox": (yahoo, "sox"),
        "vix": (yahoo, "vix"),
        "us10y": (yahoo, "us10y"),
        "usdkrw": (yahoo, "usdkrw"),
        "kospi": (yahoo, "kospi"),
        "rsp": (yahoo, "rsp"),
        "spy": (yahoo, "spy"),
        "us2y": (index_series, "us2y_naver"),
        "brent": (index_series, "brent"),
        "hy": (history.get("fred") or {}, "us_high_yield_oas"),
        "euro": ((history.get("marketWatchSources") or {}).get("euro50") or {}, "rows"),
    }
    return {
        move_id: snapshot
        for move_id, (container, key) in specs.items()
        if (snapshot := _series_snapshot(container.get(key, []))) is not None
    }


def _move_date(moves, *move_ids):
    dates = [
        moves[move_id]["date"]
        for move_id in move_ids
        if move_id in moves and moves[move_id].get("date")
    ]
    return max(dates) if dates else ""


def _move_common_date(moves, *move_ids):
    dates = [
        moves[move_id]["date"]
        for move_id in move_ids
        if move_id in moves and moves[move_id].get("date")
    ]
    return min(dates) if dates else ""


def _short_date(value):
    text = str(value or "")
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return text or "확인 전"
    return f"{parsed.month}/{parsed.day}"


def _dated_component_label(label, move, common_date):
    move_date = str((move or {}).get("date") or "")
    if move_date and common_date and move_date != common_date:
        return f"{label} ({_short_date(move_date)})"
    return label


def _expected_us_eod_date(target_at):
    market_date = target_at.astimezone(NEW_YORK).date()
    while market_date.weekday() >= 5:
        market_date -= timedelta(days=1)
    return market_date.isoformat()




def _move_pct(moves, move_id, period="change1dPct"):
    move = moves.get(move_id) or {}
    return _number(move.get(period))


def _format_market_pct(value):
    return _format_signed(value, "%")


def _format_rate(value):
    return "확인 전" if value is None else f"{value:.2f}%"


def _format_rate_change(value):
    return "확인 전" if value is None else f"{value * 100:+.1f}bp"


def _score_direction(value):
    if value is None:
        return "확인 전"
    if value <= -1:
        return "완화"
    if value >= 1:
        return "악화"
    return "보합"


def _same_direction_tag(first, second, positive, negative, mixed):
    first_value = _number(first)
    second_value = _number(second)
    if first_value is None or second_value is None:
        return ""
    if first_value > 0 and second_value > 0:
        return positive
    if first_value < 0 and second_value < 0:
        return negative
    return mixed


def _equity_signal_tags(spx, sox, rsp=None):
    tags = [
        _same_direction_tag(
            spx.get("change1dPct"),
            sox.get("change1dPct"),
            "미국 주가와 반도체 동반 강세",
            "미국 주가와 반도체 동반 약세",
            "미국 주가와 반도체 방향 혼조",
        )
    ]
    sox_change = _number(sox.get("change1dPct"))
    spx_change = _number(spx.get("change1dPct"))
    if sox_change is not None and spx_change is not None:
        if sox_change <= spx_change - 1:
            tags.append("반도체 상대 약세")
        elif sox_change >= spx_change + 1:
            tags.append("반도체 상대 강세")
        if max(abs(sox_change), abs(spx_change)) >= 2:
            tags.append("미국 주가 변동 폭 확대")
    if rsp:
        rsp_change = _number(rsp.get("change1dPct"))
        if rsp_change is not None and spx_change is not None:
            tags.append(
                "대형주 중심 흐름" if spx_change > rsp_change else "종목 참여 확산"
            )
    return tags


def _vol_rate_signal_tags(vix=None, us10y=None, us2y=None):
    tags = []
    vix_change = _number((vix or {}).get("change1dPct"))
    if vix_change is not None:
        tags.append("변동성 상승" if vix_change > 0 else "변동성 하락" if vix_change < 0 else "변동성 보합")
        if abs(vix_change) >= 10:
            tags.append("변동성 변화 폭 확대")
    rate_changes = [
        _number((move or {}).get("change1dAbs"))
        for move in (us10y, us2y)
    ]
    rate_changes = [value for value in rate_changes if value is not None]
    if rate_changes:
        if all(value > 0 for value in rate_changes):
            tags.append("미국 금리 동반 상승")
        elif all(value < 0 for value in rate_changes):
            tags.append("미국 금리 동반 하락")
        else:
            tags.append("미국 금리 방향 혼조")
        if max(abs(value) for value in rate_changes) >= 0.05:
            tags.append("금리 변화 폭 확대")
    return tags


def _fx_energy_signal_tags(usdkrw=None, brent=None):
    tags = []
    usdkrw_change = _number((usdkrw or {}).get("change1dPct"))
    brent_change = _number((brent or {}).get("change1dPct"))
    if usdkrw_change is not None:
        tags.append(
            "원화 약세"
            if usdkrw_change > 0
            else "원화 강세"
            if usdkrw_change < 0
            else "원화 보합"
        )
    if brent_change is not None:
        tags.append(
            "에너지 비용 상승"
            if brent_change > 0
            else "에너지 비용 하락"
            if brent_change < 0
            else "에너지 비용 보합"
        )
    if usdkrw_change is not None and brent_change is not None:
        if usdkrw_change > 0 and brent_change > 0:
            tags.append("환율과 에너지 부담 동반 확대")
        elif usdkrw_change < 0 and brent_change < 0:
            tags.append("환율과 에너지 부담 동반 완화")
    return tags


def _domestic_index_signal_tags(kospi):
    daily = _number(kospi.get("change1dPct"))
    weekly = _number(kospi.get("change5dPct"))
    tags = [
        _same_direction_tag(
            daily,
            weekly,
            "국내 가격 강세 지속",
            "국내 가격 약세 지속",
            "국내 가격 단기 방향 전환",
        )
    ]
    if daily is not None and weekly is not None:
        if daily > 0 and weekly < 0:
            tags.append("누적 하락 뒤 단기 반등")
        elif daily < 0 and weekly > 0:
            tags.append("누적 상승 뒤 단기 조정")
        if abs(daily) >= 2 or abs(weekly) >= 5:
            tags.append("국내 가격 변동 폭 확대")
    return tags


def _market_candidates(moves):
    candidates = []
    spx, sox, rsp = moves.get("spx"), moves.get("sox"), moves.get("rsp")
    if spx and sox:
        equity_date = _move_date(moves, "spx", "sox")
        parts = [
            f"{_dated_component_label('S&P500', spx, equity_date)} 1일 {_format_market_pct(spx.get('change1dPct'))}",
            f"{_dated_component_label('SOX', sox, equity_date)} 1일 {_format_market_pct(sox.get('change1dPct'))}",
        ]
        if rsp:
            parts.append(f"{_dated_component_label('미국 등가중', rsp, equity_date)} 1일 {_format_market_pct(rsp.get('change1dPct'))}")
        candidates.append(
            _candidate(
                "us-equities",
                "미국 주가 · " + " · ".join(parts),
                "미국 주가·반도체와 종목 확산의 직전 거래일 방향",
                99,
                signals=_equity_signal_tags(spx, sox, rsp),
            )
        )

    vix, us10y, us2y = moves.get("vix"), moves.get("us10y"), moves.get("us2y")
    rate_date = _move_date(moves, "vix", "us10y", "us2y")
    rate_parts = []
    if vix:
        rate_parts.append(
            f"{_dated_component_label('VIX', vix, rate_date)} {_number(vix.get('value')):.2f} · 1일 {_format_market_pct(vix.get('change1dPct'))}"
        )
    if us10y:
        rate_parts.append(
            f"{_dated_component_label('미 10년', us10y, rate_date)} {_format_rate(_number(us10y.get('value')))} · 1일 {_format_rate_change(us10y.get('change1dAbs'))}"
        )
    if us2y:
        rate_parts.append(
            f"{_dated_component_label('미 2년', us2y, rate_date)} {_format_rate(_number(us2y.get('value')))} · 1일 {_format_rate_change(us2y.get('change1dAbs'))}"
        )
    if rate_parts:
        candidates.append(
            _candidate(
                "global-vol-rates",
                "변동성·금리 · " + " · ".join(rate_parts),
                "미국 변동성과 장단기 금리의 직전 거래일 변화",
                98,
                signals=_vol_rate_signal_tags(vix, us10y, us2y),
            )
        )

    usdkrw, brent = moves.get("usdkrw"), moves.get("brent")
    macro_date = _move_date(moves, "usdkrw", "brent")
    macro_parts = []
    if usdkrw:
        macro_parts.append(
            f"{_dated_component_label('원/달러', usdkrw, macro_date)} {_number(usdkrw.get('value')):,.2f}원 · 1일 {_format_market_pct(usdkrw.get('change1dPct'))}"
        )
    if brent:
        macro_parts.append(
            f"{_dated_component_label('브렌트유', brent, macro_date)} ${_number(brent.get('value')):,.2f} · 1일 {_format_market_pct(brent.get('change1dPct'))}"
        )
    if macro_parts:
        candidates.append(
            _candidate(
                "fx-energy",
                "환율·에너지 · " + " · ".join(macro_parts),
                "원화와 에너지 비용의 직전 거래일 변화",
                94,
                signals=_fx_energy_signal_tags(usdkrw, brent),
            )
        )

    kospi = moves.get("kospi")
    if kospi:
        candidates.append(
            _candidate(
                "domestic-index",
                f"KOSPI · {kospi.get('value'):,.2f} · 1일 {_format_market_pct(kospi.get('change1dPct'))} · 5일 {_format_market_pct(kospi.get('change5dPct'))}",
                "국내 지수의 단기 가격 방향",
                97,
                signals=_domestic_index_signal_tags(kospi),
            )
        )
    return candidates

def _candidate(candidate_id, text, meaning, priority, signals=None):
    return {
        "id": candidate_id,
        "text": text,
        "meaning": meaning,
        "priority": round(float(priority), 4),
        "signals": list(dict.fromkeys(signal for signal in (signals or []) if signal)),
    }


def _overall_signal_tags(changes):
    daily = _number(changes.get("1d"))
    weekly = _number(changes.get("1w"))
    tags = []
    if daily is not None:
        tags.append(
            "당일 부담 악화"
            if daily >= 1
            else "당일 부담 완화"
            if daily <= -1
            else "당일 부담 보합"
        )
    if weekly is not None:
        tags.append(
            "주간 부담 악화"
            if weekly >= 1
            else "주간 부담 완화"
            if weekly <= -1
            else "주간 부담 보합"
        )
    if daily is not None and weekly is not None and daily * weekly < 0:
        tags.append("단기와 주간 방향 괴리")
    if (daily is not None and abs(daily) >= 5) or (weekly is not None and abs(weekly) >= 10):
        tags.append("종합 부담 변화 폭 확대")
    return tags


def _score_signal_tags(score, delta=None, subject="위험"):
    tags = []
    score_value = _number(score)
    delta_value = _number(delta)
    if score_value is not None:
        if score_value >= 70:
            tags.append(f"{subject} 수준 높음")
        elif score_value <= 30:
            tags.append(f"{subject} 수준 낮음")
        else:
            tags.append(f"{subject} 수준 중간")
    if delta_value is not None:
        if delta_value >= 5:
            tags.append(f"{subject} 최근 악화")
        elif delta_value <= -5:
            tags.append(f"{subject} 최근 완화")
        else:
            tags.append(f"{subject} 최근 변화 제한")
    return tags


def _breadth_signal_tags(short_term, medium_term):
    tags = []
    short_value = _number(short_term)
    medium_value = _number(medium_term)
    if short_value is not None:
        tags.append(
            "시장 참여 확산"
            if short_value > 0
            else "시장 참여 위축"
            if short_value < 0
            else "시장 참여 중립"
        )
        if abs(short_value) >= 30:
            tags.append("시장 확산 변화 폭 확대")
    if short_value is not None and medium_value is not None:
        if short_value * medium_value > 0:
            tags.append("시장 확산 방향 지속")
        elif short_value * medium_value < 0:
            tags.append("시장 확산 단기 방향 전환")
    return tags


def _direct_flow_signal_tags(pressure, foreign_net, institution_net, program_net):
    tags = _score_signal_tags(pressure, subject="직접 수급 압력")
    foreign_value = _number(foreign_net)
    institution_value = _number(institution_net)
    program_value = _number(program_net)
    if foreign_value is not None and program_value is not None:
        if foreign_value < 0 and program_value < 0:
            tags.append("외국인과 프로그램 동반 매도")
        elif foreign_value > 0 and program_value > 0:
            tags.append("외국인과 프로그램 동반 매수")
        else:
            tags.append("외국인과 프로그램 방향 괴리")
    if institution_value is not None and foreign_value is not None and institution_value * foreign_value < 0:
        tags.append("외국인과 기관 방향 괴리")
    return tags


def _dedupe_candidates(candidates):
    selected = {}
    for row in candidates:
        current = selected.get(row["id"])
        if current is None or row["priority"] > current["priority"]:
            selected[row["id"]] = row
    return sorted(selected.values(), key=lambda row: (-row["priority"], row["id"]))

PROFILE_DRIVER_ORDER = {
    "morning": [
        "us-equities",
        "global-vol-rates",
        "fx-energy",
        "indicator:global_ai_semiconductor_stress",
        "group:macro",
        "overall",
    ],
    "midday": [
        "domestic-index",
        "breadth",
        "direct-flow",
        "domestic-fx",
        "indicator:kospi_price_stress",
        "group:crash",
        "overall",
    ],
    "close": [
        "domestic-index",
        "breadth",
        "direct-flow",
        "indicator:kospi_price_stress",
        "group:crash",
        "group:ai_semi",
        "overall",
    ],
}


def _profile_candidate_ids(profile_id, candidates):
    available = {row["id"] for row in candidates}
    selected = [
        candidate_id
        for candidate_id in PROFILE_DRIVER_ORDER[profile_id]
        if candidate_id in available
    ]
    if len(selected) < 3:
        selected.extend(
            row["id"]
            for row in candidates
            if row["id"] not in selected
        )
    return selected[:7]


def _core_driver_ids(packet):
    profile_id = packet["profile"]["id"]
    allowed = set(packet.get("profileCandidateIds") or [row["id"] for row in packet["candidates"]])
    return allowed & {
        "morning": {"us-equities", "global-vol-rates", "fx-energy"},
        "midday": {"domestic-index", "breadth", "direct-flow", "domestic-fx"},
        "close": {"domestic-index", "breadth", "direct-flow"},
    }[profile_id]


def _mandatory_driver_ids(packet):
    profile_id = packet["profile"]["id"]
    available = _core_driver_ids(packet)
    if len(available) == 2:
        return available
    if profile_id in {"midday", "close"} and "domestic-index" in available:
        return {"domestic-index"}
    return set()

PROFILE_WATCH_ORDER = {
    "morning": ["watch:rates", "watch:fx", "watch:semi"],
    "midday": ["watch:flow", "watch:breadth", "watch:fx", "watch:semi"],
    "close": ["watch:flow", "watch:breadth", "watch:crash", "watch:semi", "watch:fx"],
}


def _profile_watch_ids(profile_id, watch_candidates):
    available = {row["id"] for row in watch_candidates}
    return [
        watch_id
        for watch_id in PROFILE_WATCH_ORDER[profile_id]
        if watch_id in available
    ]


def _candidate_freshness(candidate_id, packet):
    source = packet.get("source") or {}
    data_as_of = source.get("dataAsOf")
    if candidate_id == "domestic-index":
        observed = ((packet.get("marketMoves") or {}).get("kospi") or {}).get("date")
        return "현재 기준일과 일치" if observed and observed == data_as_of else "직전 관측값"
    if candidate_id in {"breadth", "direct-flow"}:
        observed = source.get("breadthAsOf")
        return "현재 기준일과 일치" if observed and observed == data_as_of else "직전 확정값"
    if candidate_id == "us-equities":
        observed = source.get("usEquityAsOf")
        expected = source.get("expectedUsEquityAsOf")
        return "예상 미국장 마감값과 일치" if observed and observed == expected else "미국장 마감값 지연"
    if candidate_id in {"global-vol-rates", "fx-energy"}:
        return "최근 공개 시장값"
    return "대시보드 최신 검증값"




def _issue_crosscheck(section, as_of):
    """기사와 지표의 동시 관측만 비교한다. 기사로 점수 변화의 원인을 추정하지 않는다."""
    for issue in (section.get("issueRadar") or {}).get("issues", []):
        news = issue.get("news") or {}
        analysis = issue.get("analysis") or {}
        selection = analysis.get("selection") or {}
        reading = issue.get("reading") or {}
        if (news.get("status") != "direct" or reading.get("partial")
                or analysis.get("status") not in {"generated", "cached"}):
            continue
        if not any(a.get("id") in selection.get("articleIds", []) and str(a.get("publishedAt", ""))[:10] == as_of
                   for a in news.get("articles", [])):
            continue
        checks = []
        for metric in issue.get("metrics", []):
            change, sign = _number(metric.get("change1w")), _number(metric.get("riskSign"))
            if (metric.get("status") != "ok" or not sign or change is None or metric.get("asOf") != as_of
                    or metric.get("id") not in selection.get("metricIds", [])):
                continue
            direction = "부담 확대" if change * sign > 0 else "부담 완화" if change else "보합"
            unit = metric.get("deltaUnit") or ""
            amount = _format_trillion(change) if unit == "억원" else f"{change:+,.2f}{unit}"
            checks.append(f"{metric['label']} {amount} ({direction})")
        if checks:
            return f"보도 대조 · {issue['title']} 관련 지표 1주 변화 · " + " / ".join(checks[:2])
    return None


def _prior_close_check(target_at, moves, breadth, flow_ready):
    """직전 거래일 마감 준비본에 실제로 담긴 점검 항목만 같은 기준으로 대조한다."""
    previous = (moves.get("kospi") or {}).get("previousDate")
    if not previous or previous >= target_at.date().isoformat():
        return None
    day = datetime.strptime(previous, "%Y-%m-%d").replace(tzinfo=KST)
    times = _parse_schedule_times(os.getenv("MARKET_COMMENTARY_TIMES", DEFAULT_COMMENTARY_TIMES))
    for hour, minute in sorted(times, reverse=True):
        if hour < 14:
            continue
        saved = load_prepared_digest(day.replace(hour=hour, minute=minute)) or {}
        prior = saved.get("marketCommentary") or {}
        if prior.get("status") != "ready" or prior.get("dataAsOf") != previous:
            continue
        latest = breadth.get("latest") or {}
        last = next((r for r in reversed(breadth.get("series") or []) if r.get("date") == previous), {})
        for key in (prior.get("selectionAudit") or {}).get("selectedWatchIds", []):
            if key == "watch:flow" and flow_ready:
                old, new = (_number(r.get("directFlowPressure")) for r in (last, latest))
                if old is not None and new is not None:
                    return f"직전 마감 점검 · 수급 압력 {old:.1f} → {new:.1f}점"
            if key == "watch:breadth" and latest.get("date") == target_at.date().isoformat():
                up, down = (_number(latest.get(k)) for k in ("up", "down"))
                if up is not None and down is not None and up + down:
                    return f"직전 마감 점검 · 상승 종목 수와 하락 종목 수 차이 {up-down:+,.0f}개"
            if key == "watch:fx":
                fx = moves.get("usdkrw") or {}
                if fx.get("previousDate") == previous and fx.get("date") == target_at.date().isoformat():
                    return f"직전 마감 점검 · 원/달러 전일 대비 {_format_market_pct(fx.get('change1dPct'))}"
    return None


def _market_context(movers, moves, section, source, profile, els, morning, prior_check):
    notes = []
    as_of = source["dataAsOf"]
    changed = sorted((row for row in movers if abs(row["contributionDelta1d"] or 0) >= 0.01),
                     key=lambda row: abs(row["contributionDelta1d"]), reverse=True)
    if changed:
        basis = f"{source['comparisonClose']} 마감 게시본" if source.get("comparisonClose") else "재계산 시계열"
        notes.append(f"1일 가중 기여 변화 ({basis}) · " + " / ".join(
            f"{row['name']} {row['contributionDelta1d']:+.2f}점" for row in changed[:2]))
    previous = max(movers, key=lambda row: abs(row["previousDelta"] or 0))
    delta, prior = previous["contributionDelta1d"], previous["previousDelta"]
    if prior_check:
        notes.append(prior_check)
    elif source["currentDomesticPrice"] and abs(prior or 0) >= 0.1 and delta is not None:
        trend = "정체" if abs(delta) < 0.01 else "지속" if prior * delta > 0 else "반전"
        notes.append(f"직전 최대 변동 요인 · {previous['name']} {prior:+.2f} → {delta:+.2f}점 ({trend})")
    if source["currentDomesticPrice"] and morning:
        parts = []
        for key, label in (("kospi", "KOSPI"), ("usdkrw", "원/달러")):
            before, after = morning.get(key) or {}, moves.get(key) or {}
            base = _number(before.get("value"))
            if base and before.get("date") == after.get("date") == as_of:
                parts.append(f"{label} {(after['value']/base-1)*100:+.2f}%")
        if parts:
            notes.append("아침 관측 대비 · " + " / ".join(parts))
    if source["currentDomesticPrice"]:
        crosscheck = _issue_crosscheck(section, as_of)
        if crosscheck:
            notes.append(crosscheck)
    if profile["id"] == "close" and els:
        basket = (els.get("issuanceHedgeMap") or {}).get("basket") or {}
        opportunity = _number(basket.get("opportunityScore"))
        burden = _number(basket.get("hedgeBurdenScore"))
        generated = str(els.get("generatedAt") or "")[:10]
        if generated and generated <= as_of and opportunity is not None and burden is not None:
            notes.append(f"ELS 바스켓 ({_short_date(generated)} 산출) · 발행기회 {opportunity:.1f}점 / 헤지부담 {burden:.1f}점")
    return notes


def build_evidence_packet(dashboard, timeseries, breadth, target_at, market_history=None, market_indexes=None,
                          els=None, morning=None):
    section = _market_section(dashboard)
    metadata = dashboard.get("metadata") or {}
    indicators = _positive_indicators(section)
    current_score = round(sum(row["contribution"] for row in indicators), 2)
    thresholds = (section.get("model") or {}).get("thresholds") or []
    current_label = _risk_label(current_score, thresholds)
    as_of = str(metadata.get("asOf") or "")
    history = _score_history(indicators, timeseries, as_of, current_score)
    close = timeseries.get("previousClose") or {}
    published = close.get("indicators") or {}
    changes = {
        "1d": timeseries.get("changeFromClose", _change_from_offset(history, 1)),
        "1w": _change_from_offset(history, 5),
        "1m": _change_from_offset(history, 20),
    }

    cutoff_5d = history[-6]["date"] if len(history) > 5 else history[0]["date"]
    series_map = timeseries.get("series") or {}
    movers = []
    for row in indicators:
        points = series_map.get(row["id"], [])
        previous = _latest_on_or_before(points, history[-2]["date"]) if len(history) > 1 else None
        published_item = published.get(row["id"])
        daily_contribution = None
        if published_item:
            previous = published_item["value"]
            daily_contribution = round(row["contribution"] - published_item["contribution"], 2)
        elif previous is not None:
            daily_contribution = round((row["value"] - previous) * row["weight"], 3)
        earlier = _latest_on_or_before(points, history[-3]["date"]) if len(history) > 2 else None
        past = _latest_on_or_before(points, cutoff_5d) if len(history) > 5 else None
        score_delta = None if past is None else round(row["value"] - past, 2)
        contribution_delta = None if score_delta is None else round(score_delta * row["weight"], 3)
        movers.append(
            {
                **row,
                "contributionDelta1d": daily_contribution,
                "previousDelta": None if earlier is None or previous is None else round((previous - earlier) * row["weight"], 3),
                "scoreDelta5d": score_delta,
                "contributionDelta5d": contribution_delta,
            }
        )

    group_scores = []
    for raw in section.get("groupScores", []):
        score = _number(raw.get("score"))
        contribution = _number(raw.get("contribution"))
        if score is None or contribution is None:
            continue
        group_scores.append(
            {
                "id": str(raw.get("id") or ""),
                "label": GROUP_LABELS.get(raw.get("id"), str(raw.get("label") or raw.get("id"))),
                "score": score,
                "contribution": contribution,
            }
        )

    profile = briefing_profile(target_at)
    moves = _market_moves(market_history, market_indexes)
    today = target_at.date().isoformat()
    domestic = profile["id"] != "morning"
    current = domestic and as_of == today
    kospi_date = (moves.get("kospi") or {}).get("date")
    latest_breadth = breadth.get("latest") or {}
    breadth_date = latest_breadth.get("date")
    fresh_breadth = bool(current and breadth_date == today)
    flow = breadth.get("directFlow") or {}
    fresh_flow = fresh_breadth and (not flow or (flow.get("status") == "complete" and flow.get("date") == today))
    notes = []
    candidates = [
        _candidate(
            "overall",
            f"종합 리스크 {current_score:.1f}점 · {current_label} · 1일 {_format_signed(changes['1d'], '점')} · 1주 {_format_signed(changes['1w'], '점')}",
            "전체 부담의 현재 수준과 단기 변화",
            100,
            signals=_overall_signal_tags(changes),
        )
    ]
    candidates.extend(c for c in _market_candidates(moves)
                      if c["id"] != "domestic-index" or (current and kospi_date == today))
    if domestic:
        if not current or kospi_date != today:
            notes.append("당일 국내 지수 미확인 · 직전 가격으로 당일 등락 판단 제외")
        if not fresh_breadth and breadth_date and breadth_date < today:
            notes.append(f"수급·확산도: {_short_date(breadth_date)} EOD · 당일 판독 제외")
        elif fresh_breadth and not fresh_flow:
            notes.append("당일 수급 미확정 · 매도 압력 판독 제외")
        fx = moves.get("usdkrw") or {}
        if fx.get("date") == today:
            candidates.append(_candidate("domestic-fx",
                f"원/달러 {fx['value']:,.2f}원 · 전일 대비 {_format_market_pct(fx.get('change1dPct'))}",
                "당일 원화 환율 변화", 95, signals=_fx_energy_signal_tags(fx, None)))
        vk = _number(latest_breadth.get("vkospi"))
        if vk is not None and breadth_date and breadth_date <= today:
            basis = "당일" if fresh_breadth else f"{_short_date(breadth_date)} EOD · 직전"
            notes.append(f"VKOSPI {vk:.2f} ({basis}) · 전일 대비 {_format_signed(_number(latest_breadth.get('vkospiChangePct')), '%')}")
    else:
        for key, label in (("euro", "유로스톡스50 추종 ETF"), ("hy", "미 HY OAS")):
            move = moves.get(key)
            if move and move["date"] < today and move["change1dAbs"] is not None:
                value = (_format_market_pct(move["change1dPct"]) if key == "euro" else
                         f"{move['value']*100:.0f}bp ({move['change1dAbs']*100:+.0f}bp)")
                notes.append(f"{label} {_short_date(move['date'])} · {value}")
    for group in group_scores:
        candidates.append(
            _candidate(
                f"group:{group['id']}",
                f"{group['label']} {group['score']:.1f}점 · 종합점수 기여 {group['contribution']:.2f}점",
                "가중치 그룹의 현재 부담과 종합점수 기여도",
                50 + group["contribution"],
                signals=_score_signal_tags(group["score"], subject=group["label"]),
            )
        )

    high_risk = sorted(movers, key=lambda row: row["contribution"], reverse=True)[:6]
    fast_movers = sorted(
        (row for row in movers if row["contributionDelta5d"] is not None),
        key=lambda row: abs(row["contributionDelta5d"]),
        reverse=True,
    )[:6]
    for row in high_risk + fast_movers:
        delta_text = _format_signed(row["scoreDelta5d"], "점")
        detail = str(row.get("detail") or "").strip()
        candidates.append(
            _candidate(
                f"indicator:{row['id']}",
                f"{row['name']} {row['value']:.1f}점 · 1주 {delta_text}" + (f" · {detail}" if detail else ""),
                "개별 위험지표의 현재 수준과 최근 변화",
                30 + row["contribution"] + abs(row.get("contributionDelta5d") or 0) * 5,
                signals=_score_signal_tags(row["value"], row["scoreDelta5d"], "개별 위험"),
            )
        )

    if fresh_breadth:
        breadth_5d = _number(latest_breadth.get("breadthMa5Pct"))
        breadth_20d = _number(latest_breadth.get("breadthMa20Pct"))
        up, down = (_number(latest_breadth.get(key)) for key in ("up", "down"))
        if up is not None and down is not None and up + down > 0:
            candidates.append(_candidate(
                "breadth",
                f"상승 {up:.0f}개 / 하락 {down:.0f}개 · 확산도 5일 {_format_signed(breadth_5d, '%')} · 20일 {_format_signed(breadth_20d, '%')}",
                "지수 밖의 종목 확산과 시장 내부 강도", 80 + abs(breadth_5d or 0) / 10,
                signals=_breadth_signal_tags(breadth_5d, breadth_20d)))
        direct_flow = _number(latest_breadth.get("directFlowPressure"))
        if fresh_flow and direct_flow is not None:
            candidates.append(
                _candidate(
                    "direct-flow",
                    f"직접 수급 압력 {direct_flow:.1f}점 · 5일 순매수 · 외국인 {_format_trillion(latest_breadth.get('foreignNetBuy5dEok'))} · 기관 {_format_trillion(latest_breadth.get('institutionNetBuy5dEok'))} · 프로그램 {_format_trillion(latest_breadth.get('programNetBuy5dEok'))}",
                    "KRX 확정 순매매를 이용한 최근 매도 압력",
                    80 + direct_flow / 10,
                    signals=_direct_flow_signal_tags(
                        direct_flow,
                        latest_breadth.get("foreignNetBuy5dEok"),
                        latest_breadth.get("institutionNetBuy5dEok"),
                        latest_breadth.get("programNetBuy5dEok"),
                    ),
                )
            )

    watch_candidates = [
        _candidate("watch:flow", "외국인·프로그램 5일 매도 압력 완화 여부", "대형주 지수 회복의 수급 조건", 90),
        _candidate("watch:breadth", "상승 종목 수가 하락 종목 수를 웃도는지 확인", "시장 내부 회복 확인", 88),
        _candidate("watch:crash", "급락 스트레스의 고위험 구간 이탈 여부", "가격·변동성 잔존 위험", 86),
        _candidate("watch:fx", "원/달러 환율 압력의 재상승 여부", "외국인 수급과 거시 위험의 재악화 조건", 75),
        _candidate("watch:rates", "미국 장기금리와 에너지 비용 부담의 동반 상승 여부", "밸류에이션과 물가 부담", 74),
        _candidate("watch:semi", "삼성전자·SK하이닉스의 KOSPI 대비 상대강도 회복 여부", "시가총액 가중 지수의 참여도", 84),
    ]

    if not fresh_flow:
        watch_candidates = [r for r in watch_candidates if r["id"] != "watch:flow"]
    if not fresh_breadth:
        watch_candidates = [r for r in watch_candidates if r["id"] != "watch:breadth"]
    candidates = _dedupe_candidates(candidates)
    profile_candidate_ids = _profile_candidate_ids(profile["id"], candidates)
    profile_watch_ids = _profile_watch_ids(profile["id"], watch_candidates)
    source = {
        "dataAsOf": as_of,
        "comparisonClose": close.get("date"),
        "runId": (dashboard.get("publication") or {}).get("runId"),
        "currentDomesticPrice": bool(current and kospi_date == today),
        "dashboardGeneratedAt": str(metadata.get("generatedAt") or ""),
        "breadthAsOf": str(latest_breadth.get("date") or ""),
        "breadthGeneratedAt": str(breadth.get("generatedAt") or ""),
        "marketAsOf": _move_date(moves, *moves.keys()),
        "usEquityAsOf": _move_common_date(moves, "spx", "sox"),
        "expectedUsEquityAsOf": _expected_us_eod_date(target_at),
        "marketHistoryGeneratedAt": str((market_history or {}).get("generatedAt") or ""),
        "marketIndexesGeneratedAt": str((market_indexes or {}).get("generatedAt") or ""),
    }
    if domestic:
        prior_check = _prior_close_check(target_at, moves, breadth, fresh_flow) if source["currentDomesticPrice"] else None
        notes.extend(_market_context(movers, moves, section, source, profile, els, morning, prior_check))
    evidence_hash = hashlib.sha256(
        json.dumps(
            {
                "source": source,
                "profile": profile["id"],
                "overall": current_score,
                "candidates": candidates,
                "profileCandidateIds": profile_candidate_ids,
                "profileWatchIds": profile_watch_ids,
                "notes": notes,
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]
    return {
        "schemaVersion": 4,
        "notes": notes,
        "targetAtKst": target_at.strftime("%Y-%m-%d %H:%M KST"),
        "profile": profile,
        "source": source,
        "overall": {"score": current_score, "label": current_label, "changes": changes},
        "breadth": {
            "breadthMa5Pct": _number(latest_breadth.get("breadthMa5Pct")) if fresh_breadth else None,
            "breadthMa20Pct": _number(latest_breadth.get("breadthMa20Pct")) if fresh_breadth else None,
            "directFlowPressure": _number(latest_breadth.get("directFlowPressure")) if fresh_flow else None,
        },
        "groupScores": {row["id"]: row["score"] for row in group_scores},
        "candidates": candidates,
        "profileCandidateIds": profile_candidate_ids,
        "watchCandidates": watch_candidates,
        "profileWatchIds": profile_watch_ids,
        "marketMoves": moves,
        "evidenceHash": evidence_hash,
    }


def _response_schema(driver_ids, watch_ids):
    return {
        "type": "object",
        "properties": {
            "driver_ids": {
                "type": "array",
                "items": {"type": "string", "enum": driver_ids},
                "minItems": 2,
                "maxItems": 3,
            },
            "watch_ids": {
                "type": "array",
                "items": {"type": "string", "enum": watch_ids},
                "minItems": 1,
                "maxItems": 2,
            },
        },
        "required": ["driver_ids", "watch_ids"],
        "additionalProperties": False,
    }


def _compact_text(value, limit):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _parse_json_content(content):
    cleaned = str(content or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
    try:
        payload = json.loads(cleaned)
    except (TypeError, json.JSONDecodeError) as error:
        raise MarketCommentaryError("Ollama가 유효한 JSON을 반환하지 않았습니다.") from error
    if not isinstance(payload, dict):
        raise MarketCommentaryError("Ollama 코멘트 결과는 JSON 객체여야 합니다.")
    return payload


def _narrative_id_for_packet(packet):
    breadth_summary = packet.get("breadth", {})
    direct_flow = breadth_summary.get("directFlowPressure")
    breadth_5d = breadth_summary.get("breadthMa5Pct")
    change = packet["overall"]["changes"].get("1w")
    crash_score = packet.get("groupScores", {}).get("crash")
    if packet["profile"]["id"] == "morning" and packet.get("marketMoves"):
        moves = packet["marketMoves"]
        spx_1d = _move_pct(moves, "spx")
        sox_1d = _move_pct(moves, "sox")
        vix_1d = _move_pct(moves, "vix")
        rate_moves = [
            abs(_number((moves.get(move_id) or {}).get("change1dAbs"), 0)) * 100
            for move_id in ("us10y", "us2y")
            if move_id in moves
        ]
        max_rate_bp = max(rate_moves, default=0)
        if (
            spx_1d is not None
            and spx_1d <= -1
            and ((vix_1d is not None and vix_1d >= 5) or (sox_1d is not None and sox_1d <= -2))
        ):
            return "morning_risk_off"
        if spx_1d is not None and spx_1d > 0 and sox_1d is not None and sox_1d > 0 and vix_1d is not None and vix_1d < 0 and max_rate_bp < 5:
            return "morning_risk_on"
        return "morning_cross_asset_caution"


    if direct_flow is not None and direct_flow >= 70 and breadth_5d is not None and breadth_5d > 0:
        return "flow_breadth_divergence"
    if packet["source"].get("currentDomesticPrice"):
        daily = packet["overall"]["changes"].get("1d")
        price = _move_pct(packet["marketMoves"], "kospi")
        if daily is not None and price is not None:
            if price <= -1 and daily < 1:
                return "price_under_pressure"
            if price >= 1 and daily >= 1:
                return "price_rebound"
    if change is not None and change <= -2 and crash_score is not None and crash_score >= 65:
        return "easing_with_residual_price"
    if change is not None and change <= -2:
        return "broad_easing"
    if change is not None and change >= 2:
        return "risk_reacceleration"
    return "mixed_stress"


def _validate_llm_result(payload, packet):
    driver_ids = payload.get("driver_ids")
    watch_ids = payload.get("watch_ids")
    allowed_drivers = set(packet.get("profileCandidateIds") or [row["id"] for row in packet["candidates"]])
    allowed_watch = set(packet.get("profileWatchIds") or [row["id"] for row in packet["watchCandidates"]])

    if not isinstance(driver_ids, list) or not 2 <= len(driver_ids) <= 3:
        raise MarketCommentaryError("핵심 근거는 2~3개여야 합니다.")
    if not isinstance(watch_ids, list) or not 1 <= len(watch_ids) <= 2:
        raise MarketCommentaryError("확인 항목은 1~2개여야 합니다.")
    if len(set(driver_ids)) != len(driver_ids) or not set(driver_ids) <= allowed_drivers:
        raise MarketCommentaryError("입력에 없는 핵심 근거가 선택됐습니다.")
    mandatory = _mandatory_driver_ids(packet)
    if "domestic-index" in mandatory and "domestic-index" not in driver_ids:
        raise MarketCommentaryError("국내 가격 근거가 선택되지 않았습니다.")
    available_required = _core_driver_ids(packet)
    # 장중에는 확정 수급이 없어 시간대 필수 근거가 두 개뿐일 수 있다.
    # 먼저 입력 위반을 검사한 뒤, 선택 여지가 없는 두 항목만 검증된 목록에서 고정한다.
    if len(mandatory) == 2 and not mandatory <= set(driver_ids):
        core = [key for key in PROFILE_DRIVER_ORDER[packet["profile"]["id"]] if key in mandatory]
        driver_ids = (core + [key for key in driver_ids if key not in mandatory])[:3]
    if (
        len(available_required) >= 2
        and len(set(driver_ids) & available_required) < 2
    ):
        raise MarketCommentaryError("시간대 핵심 근거가 충분히 선택되지 않았습니다.")
    if len(set(watch_ids)) != len(watch_ids) or not set(watch_ids) <= allowed_watch:
        raise MarketCommentaryError("입력에 없는 확인 항목이 선택됐습니다.")
    narrative_id = _narrative_id_for_packet(packet)
    return {
        "narrative_id": narrative_id,
        **NARRATIVES[narrative_id],
        "driver_ids": driver_ids,
        "watch_ids": watch_ids,
    }


class OllamaMarketCommentator:
    def __init__(
        self,
        base_url=DEFAULT_OLLAMA_URL,
        model=DEFAULT_OLLAMA_MODEL,
        timeout_seconds=60,
        urlopen=urllib.request.urlopen,
    ):
        self.base_url = str(base_url).rstrip("/")
        self.model = str(model).strip()
        self.timeout_seconds = float(timeout_seconds)
        self.urlopen = urlopen
        if not self.base_url or not self.model or self.timeout_seconds <= 0:
            raise MarketCommentaryError("Ollama 코멘트 설정이 올바르지 않습니다.")

    @classmethod
    def from_env(cls, **overrides):
        settings = {
            "base_url": os.environ.get("OLLAMA_URL", DEFAULT_OLLAMA_URL),
            "model": os.environ.get("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL),
            "timeout_seconds": _env_float("MARKET_COMMENTARY_TIMEOUT_SECONDS", 60),
        }
        settings.update(overrides)
        return cls(**settings)

    def request_payload(self, packet):
        candidate_map = {row["id"]: row for row in packet["candidates"]}
        driver_ids = [
            candidate_id for candidate_id in packet["profileCandidateIds"]
            if candidate_id in candidate_map
        ]
        watch_map = {row["id"]: row for row in packet["watchCandidates"]}
        watch_ids = [watch_id for watch_id in packet["profileWatchIds"] if watch_id in watch_map]

        def qualitative_change(value):
            if value is None:
                return "확인 전"
            if value <= -1:
                return "완화"
            if value >= 1:
                return "악화"
            return "보합"

        changes = packet["overall"]["changes"]
        mandatory_driver_ids = sorted(_mandatory_driver_ids(packet))
        user_payload = {
            "briefing": packet["profile"],
            "source": "검증된 최신 공개 대시보드",
            "overall": {
                "risk_label": packet["overall"]["label"],
                "daily_direction": qualitative_change(changes.get("1d")),
                "weekly_direction": qualitative_change(changes.get("1w")),
            },
            "selection_rule": "필수 근거를 포함하고 방향 괴리와 변화 폭 확대를 우선",
            "mandatory_driver_ids": mandatory_driver_ids,
            "driver_candidates": [
                {
                    "id": row["id"],
                    "meaning": row["meaning"],
                    "signals": row.get("signals") or ["특이 신호 없음"],
                    "freshness": _candidate_freshness(row["id"], packet),
                }
                for row in (candidate_map[candidate_id] for candidate_id in driver_ids)
            ],
            "watch_candidates": [
                {"id": row["id"], "meaning": row["meaning"]}
                for row in (watch_map[watch_id] for watch_id in watch_ids)
            ],
        }
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
            "stream": False,
            "think": False,
            "keep_alive": os.environ.get("OLLAMA_KEEP_ALIVE", "20m"),
            "format": _response_schema(driver_ids, watch_ids),
            "options": {"temperature": 0, "num_predict": 360, "num_ctx": 8192},
        }

    def generate(self, packet):
        endpoint, headers, transport_timeout = request_settings(
            self.base_url, self.timeout_seconds, "market-commentary"
        )
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(self.request_payload(packet), ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        started = time.perf_counter()
        try:
            with self.urlopen(request, timeout=transport_timeout) as response:
                response_payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
            elapsed = time.perf_counter() - started
            raise MarketCommentaryError(
                f"Ollama 코멘트 요청 실패 · {elapsed:.1f}초 · {error}"
            ) from error
        content = response_payload.get("message", {}).get("content", "")
        return _validate_llm_result(_parse_json_content(content), packet)


def deterministic_commentary(packet):
    candidates = {row["id"]: row for row in packet["candidates"]}
    watches = {row["id"]: row for row in packet["watchCandidates"]}
    driver_ids = [
        candidate_id
        for candidate_id in packet["profileCandidateIds"]
        if candidate_id in candidates
    ][:3]
    if len(driver_ids) < 2:
        driver_ids.extend(
            row["id"]
            for row in packet["candidates"]
            if row["id"] not in driver_ids and row["id"] != "overall"
        )
    driver_ids = driver_ids[:3]

    narrative_id = _narrative_id_for_packet(packet)

    watch_ids = [
        watch_id for watch_id in packet["profileWatchIds"]
        if watch_id in watches
    ][:2]
    return {
        "narrative_id": narrative_id,
        **NARRATIVES[narrative_id],
        "driver_ids": driver_ids,
        "watch_ids": watch_ids,
    }


def _selection_audit(packet, result, fallback_result):
    selected = set(result.get("driver_ids") or [])
    fallback = set(fallback_result.get("driver_ids") or [])
    union = selected | fallback
    required = _mandatory_driver_ids(packet)
    return {
        "selectedDriverIds": result.get("driver_ids") or [],
        "selectedWatchIds": result.get("watch_ids") or [],
        "fallbackDriverIds": fallback_result.get("driver_ids") or [],
        "requiredDriverIds": sorted(required),
        "requiredCoverage": required <= selected,
        "fallbackAgreement": round(len(selected & fallback) / len(union), 4) if union else 1.0,
    }


def render_market_commentary(packet, result, generation_mode):
    candidates = {row["id"]: row for row in packet["candidates"]}
    watches = {row["id"]: row for row in packet["watchCandidates"]}
    profile = packet["profile"]
    source = packet["source"]
    overall = packet["overall"]
    reading_bullets = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", result["summary"])
        if sentence.strip()
    ]
    if profile["id"] == "morning":
        basis_line = (
            f"기준: {_short_date(source.get('dataAsOf'))} 리스크 · "
            f"{_short_date(source.get('usEquityAsOf'))} 미국장 EOD"
        )
    else:
        risk_date = source.get("dataAsOf")
        market_date = source.get("marketAsOf") or risk_date
        if risk_date == market_date:
            basis_line = f"기준: {_short_date(risk_date)} 시장·리스크"
        else:
            basis_line = (
                f"기준: {_short_date(risk_date)} 리스크 · "
                f"{_short_date(market_date)} 시장"
            )

    lines = [
        f"<b>[{html.escape(profile['title'])} · 실험]</b>",
        html.escape(basis_line),
        "",
        f"<b>현재 판정: {html.escape(overall['label'])}</b> · {overall['score']:.1f}/100",
        f"위험 방향: 1주 {_score_direction(overall['changes'].get('1w'))} {_format_signed(overall['changes'].get('1w'), '점')} · 1일 {_format_signed(overall['changes'].get('1d'), '점')}",
        f"<b>{html.escape(result['headline'])}</b>",
        "",
        "<b>판독</b>",
    ]
    us_equity_as_of = source.get("usEquityAsOf")
    expected_us_equity_as_of = source.get("expectedUsEquityAsOf")
    if (
        profile["id"] == "morning"
        and us_equity_as_of
        and expected_us_equity_as_of
        and us_equity_as_of < expected_us_equity_as_of
    ):
        lines.insert(
            2,
            f"※ 미국주가 {_short_date(us_equity_as_of)} · 예상 {_short_date(expected_us_equity_as_of)}보다 이전",
        )
    for sentence in reading_bullets:
        lines.append(f"• {html.escape(sentence.rstrip('.'))}")
    lines.extend(["", "<b>핵심 근거</b>"])
    for candidate_id in result["driver_ids"]:
        lines.append(f"• {html.escape(candidates[candidate_id]['text'])}")
    for note in packet.get("notes", []):
        lines.append(f"• {html.escape(note)}")
    if "direct-flow" in result["driver_ids"]:
        lines.append("※ 프로그램 순매매는 투자자 분류와 중복 가능 · 외국인·기관과 합산하지 않음")
    lines.extend(["", "<b>확인 항목</b>"])
    for watch_id in result["watch_ids"]:
        lines.append(f"• {html.escape(watches[watch_id]['text'])}")
    lines.extend(
        [
            "",
            f"<i>로컬 LLM {html.escape(generation_mode)} · 수치 자동검증 · 근거 {packet['evidenceHash']}</i>",
        ]
    )
    return "\n".join(lines)


def _validate_public_briefing_payloads(payloads):
    pipeline = payloads.get("pipeline") or {}
    current = pipeline.get("current") or {}
    if current.get("status") != "success":
        raise MarketCommentaryError("공개 대시보드 갱신 상태가 success가 아닙니다.")
    dashboard_generated = (payloads["dashboard"].get("metadata") or {}).get("generatedAt")
    if dashboard_generated != current.get("dashboardGeneratedAt"):
        raise MarketCommentaryError("시장 데이터와 운영현황의 생성시각이 다릅니다.")
    for key in ("marketHistory", "marketIndexes"):
        payload = payloads.get(key)
        if not isinstance(payload, dict) or not payload.get("generatedAt"):
            raise MarketCommentaryError(f"{key} 공개 시계열의 생성시각이 없습니다.")
    artifact_times = {
        row.get("id"): row.get("generatedAt")
        for row in pipeline.get("artifacts", [])
        if row.get("id")
    }
    breadth_expected = artifact_times.get("breadth")
    breadth_actual = payloads["breadth"].get("generatedAt")
    if breadth_expected and breadth_expected != breadth_actual:
        raise MarketCommentaryError("시장 내부강도 데이터 생성시각이 운영현황과 다릅니다.")


def _public_json(dashboard_url, filename, token, timeout, checksum=None):
    url = public_data_url(dashboard_url, filename, token)
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    if checksum is not None and hashlib.sha256(raw).hexdigest() != checksum:
        raise MarketCommentaryError(f"게시 파일 해시 불일치: {filename}")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise MarketCommentaryError(f"게시 형식 오류: {filename}")
    return value


def _manifest(dashboard_url, timeout):
    value = _public_json(dashboard_url, "publication-manifest.json", time.time_ns(), timeout)
    if value.get("status") != "ready" or not value.get("runId"):
        raise MarketCommentaryError("게시 실행번호 확인 불가")
    return value


def fetch_public_briefing_payloads(dashboard_url=DEFAULT_DASHBOARD_URL, attempts=3, retry_seconds=3,
                                   manifest=None, timeout=15):
    last_error = None
    for attempt in range(1, attempts + 1):
        token = f"commentary-{time.time_ns()}-{attempt}"
        try:
            version = manifest or _manifest(dashboard_url, timeout)
            hashes = {item["path"]: item["sha256"] for item in version["artifacts"]}

            def fetch(item):
                key, filename = item
                checksum = hashes["data/" + filename]
                if not checksum:
                    raise MarketCommentaryError(f"게시 해시 누락: {filename}")
                payload = _public_json(dashboard_url, filename, token, timeout, checksum)
                if (payload.get("publication") or {}).get("runId") != version["runId"]:
                    raise MarketCommentaryError(f"게시 실행번호 불일치: {filename}")
                return key, payload

            with ThreadPoolExecutor(max_workers=4) as workers:
                payloads = dict(workers.map(fetch, PUBLIC_BRIEFING_FILES.items()))
            _validate_public_briefing_payloads(payloads)
            return payloads
        except (OSError, HTTPException, ValueError, KeyError, MarketCommentaryError) as error:
            last_error = error
            if attempt < attempts:
                time.sleep(retry_seconds)
    raise MarketCommentaryError(f"최신 공개 데이터를 불러오지 못했습니다: {last_error}")


def refresh_prepared_commentary(prepared, target_at, dashboard_url=DEFAULT_DASHBOARD_URL):
    """정시 발송 경로에서는 LLM을 다시 기다리지 않고 최신 검증값으로만 다시 렌더링한다."""
    try:
        manifest = _manifest(dashboard_url, 3)
        if prepared.get("runId") == manifest["runId"]:
            return prepared
        payloads = fetch_public_briefing_payloads(dashboard_url, attempts=1, manifest=manifest, timeout=4)
        stamp = payloads["dashboard"]["metadata"]["generatedAt"]
        if prepared.get("dataGeneratedAt") and stamp <= prepared["dataGeneratedAt"]:
            raise MarketCommentaryError("게시 시각 역행 또는 동일 시각의 다른 실행번호")
        return build_market_commentary(target_at, payloads=payloads, force_fallback=True)
    except Exception as error:
        logging.getLogger(__name__).warning("발송 직전 데이터 확인 실패 · %s", type(error).__name__)
        stamp = html.escape(prepared.get("dataGeneratedAt") or "시각 미상")
        return {**prepared, "refreshStatus": "unverified",
                "message": f"※ 최신 게시 확인 불가 · {stamp} 준비본 기준\n" + prepared["message"]}


def _morning_prices(target_at):
    if briefing_profile(target_at)["id"] == "morning":
        return {}
    for hour, minute in sorted(_parse_schedule_times(os.getenv("MARKET_COMMENTARY_TIMES", DEFAULT_COMMENTARY_TIMES))):
        if hour < 10:
            prepared = load_prepared_digest(target_at.replace(hour=hour, minute=minute)) or {}
            morning = prepared.get("marketCommentary") or {}
            if morning.get("status") == "ready" and morning.get("observedPrices"):
                return morning["observedPrices"]
    return {}


def build_market_commentary(
    target_at,
    dashboard_url=DEFAULT_DASHBOARD_URL,
    payloads=None,
    commentator=None,
    force_fallback=False,
):
    active_payloads = payloads or fetch_public_briefing_payloads(dashboard_url)
    packet = build_evidence_packet(
        active_payloads["dashboard"],
        active_payloads["timeseries"],
        active_payloads["breadth"],
        target_at,
        active_payloads.get("marketHistory"),
        active_payloads.get("marketIndexes"),
        active_payloads.get("els"),
        _morning_prices(target_at),
    )
    generation_mode = "규칙 폴백"
    fallback_result = deterministic_commentary(packet)
    result = fallback_result
    error = ""
    if not force_fallback:
        try:
            result = (commentator or OllamaMarketCommentator.from_env()).generate(packet)
            generation_mode = "선별 코멘트"
        except Exception as caught:
            error = str(caught)
    message = render_market_commentary(packet, result, generation_mode)
    return {
        "status": "ready",
        "message": message,
        "mode": "llm" if generation_mode == "선별 코멘트" else "fallback",
        "error": error,
        "generatedAtKst": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "dataAsOf": packet["source"]["dataAsOf"],
        "dataGeneratedAt": packet["source"]["dashboardGeneratedAt"],
        "runId": packet["source"]["runId"],
        "observedPrices": {k: v for k, v in packet["marketMoves"].items() if k in {"kospi", "usdkrw"}},
        "evidenceHash": packet["evidenceHash"],
        "selectionAudit": _selection_audit(packet, result, fallback_result),
    }


def _parse_target(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    except ValueError as error:
        raise SystemExit("--target 형식은 YYYY-MM-DD HH:MM입니다.") from error


def parse_args():
    parser = argparse.ArgumentParser(description="로컬 LLM 시장 코멘트를 생성합니다.")
    parser.add_argument("--target", help="브리핑 기준 시각 · YYYY-MM-DD HH:MM KST")
    parser.add_argument("--dashboard-url", default=None)
    parser.add_argument("--force-fallback", action="store_true", help="Ollama 없이 규칙 기반 코멘트 생성")
    parser.add_argument("--json", action="store_true", help="메타데이터를 포함한 JSON 출력")
    return parser.parse_args()


def main():
    _load_env_file()
    args = parse_args()
    target_at = _parse_target(args.target) if args.target else datetime.now(KST)
    dashboard_url = args.dashboard_url or os.environ.get(
        "RISK_DASHBOARD_URL", DEFAULT_DASHBOARD_URL
    )
    result = build_market_commentary(
        target_at,
        dashboard_url=dashboard_url,
        force_fallback=args.force_fallback,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else result["message"])


if __name__ == "__main__":
    main()
