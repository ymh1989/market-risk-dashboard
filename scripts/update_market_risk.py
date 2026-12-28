import argparse
import json
import math
import statistics
import ast
import csv
import io
import os
import subprocess
import time
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_FILE = ROOT / "data" / "risk-dashboard.json"
SNAPSHOT_FILE = ROOT / "data" / "market-risk-snapshot.json"
TIMESERIES_FILE = ROOT / "data" / "market-risk-timeseries.json"
HISTORY_CACHE_FILE = ROOT / "data" / "market-history-cache.json"
NAVER_MARKET_INDEX_CACHE_FILE = ROOT / "data" / "naver-marketindex-history.json"
M7_CREDIT_FILE = ROOT / "data" / "m7-credit-proxy.json"
KB_MARKET_FUNDS_FILE = ROOT / "data" / "kb-market-funds.json"
DRAM_SPOT_PRICES_FILE = ROOT / "data" / "dram-spot-prices.json"
MARKET_DATA_FILE = ROOT / "data" / "raw" / "market_data.csv"
MARKET_DATA_METADATA_FILE = ROOT / "data" / "raw" / "market_data_sources.json"
YAHOO_CHART_URLS = (
    "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?range={range_value}&interval=1d",
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={range_value}&interval=1d",
)
FRED_GRAPH_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
FRED_API_URL = "https://api.stlouisfed.org/fred/series/observations"
NAVER_MARKET_INDEX_URL = "https://stock.naver.com/api/securityService/marketindex/{category}/{symbol}/prices"
NAVER_MARKET_INDEX_DETAIL_URL = (
    "https://stock.naver.com/api/securityService/marketindex/{category}/{symbol}"
)
NAVER_BOND_LIVE_URL = "https://stock.naver.com/api/securityService/economic/bond/{symbol}"
NAVER_CRYPTO_CANDLE_URL = (
    "https://stock.naver.com/api/coin/candle/{exchange}/{market}/{ticker}/{candle_type}"
)
USER_AGENT = "Mozilla/5.0 (compatible; market-lab-risk-dashboard/0.1)"
KST = timezone(timedelta(hours=9))
FRED_FETCH_ATTEMPTS = 3
FRED_FETCH_STATUS = {}

LOCAL_MARKET_YAHOO_COLUMNS = {
    "kospi": "KOSPI",
    "spx": "SPX",
    "sox": "SOX",
    "usdkrw": "USDKRW",
    "vix": "VIX",
    "us10y": "US10Y",
}

TICKERS = {
    "kospi": {"symbol": "^KS11", "label": "KOSPI"},
    "kosdaq": {"symbol": "^KQ11", "label": "KOSDAQ"},
    "spx": {"symbol": "^GSPC", "label": "S&P 500"},
    "usdkrw": {"symbol": "KRW=X", "label": "USD/KRW"},
    "vix": {"symbol": "^VIX", "label": "VIX"},
    "vix3m": {"symbol": "^VIX3M", "label": "Cboe 3-Month Volatility Index"},
    "vvix": {"symbol": "^VVIX", "label": "Cboe VIX Volatility Index"},
    "us10y": {"symbol": "^TNX", "label": "US 10Y"},
    "kodex200": {"symbol": "069500.KS", "label": "KODEX 200"},
    "kodex_leverage": {"symbol": "122630.KS", "label": "KODEX Leverage"},
    "sox": {"symbol": "^SOX", "label": "Philadelphia Semiconductor Index"},
    "nvda": {"symbol": "NVDA", "label": "NVIDIA"},
    "tsm": {"symbol": "TSM", "label": "TSMC ADR"},
    "avgo": {"symbol": "AVGO", "label": "Broadcom"},
    "amd": {"symbol": "AMD", "label": "AMD"},
    "mu": {"symbol": "MU", "label": "Micron"},
    "asml": {"symbol": "ASML", "label": "ASML ADR"},
    "aapl": {"symbol": "AAPL", "label": "Apple"},
    "msft": {"symbol": "MSFT", "label": "Microsoft"},
    "googl": {"symbol": "GOOGL", "label": "Alphabet"},
    "meta": {"symbol": "META", "label": "Meta Platforms"},
    "amzn": {"symbol": "AMZN", "label": "Amazon"},
    "samsung": {"symbol": "005930.KS", "label": "Samsung Electronics"},
    "hynix": {"symbol": "000660.KS", "label": "SK hynix"},
    "hanmi": {"symbol": "042700.KS", "label": "Hanmi Semiconductor"},
    "dbhitek": {"symbol": "000990.KS", "label": "DB HiTek"},
    "leeno": {"symbol": "058470.KQ", "label": "Leeno Industrial"},
    "hyg": {"symbol": "HYG", "label": "iShares High Yield Corporate Bond ETF"},
    "lqd": {"symbol": "LQD", "label": "iShares Investment Grade Corporate Bond ETF"},
    "eem": {"symbol": "EEM", "label": "iShares MSCI Emerging Markets ETF"},
    "rsp": {"symbol": "RSP", "label": "Invesco S&P 500 Equal Weight ETF"},
    "spy": {"symbol": "SPY", "label": "SPDR S&P 500 ETF"},
    "qqew": {"symbol": "QQEW", "label": "First Trust Nasdaq-100 Equal Weighted ETF"},
    "qqq": {"symbol": "QQQ", "label": "Invesco QQQ Trust"},
    "dbc": {"symbol": "DBC", "label": "Invesco DB Commodity Index Tracking Fund"},
    "dba": {"symbol": "DBA", "label": "Invesco DB Agriculture Fund"},
}

NAVER_SYMBOLS = {
    "samsung": {"symbol": "005930", "label": "Samsung Electronics"},
    "hynix": {"symbol": "000660", "label": "SK hynix"},
    "hanmi": {"symbol": "042700", "label": "Hanmi Semiconductor"},
    "dbhitek": {"symbol": "000990", "label": "DB HiTek"},
    "leeno": {"symbol": "058470", "label": "Leeno Industrial"},
    "kodex200": {"symbol": "069500", "label": "KODEX 200"},
    "kodex_leverage": {"symbol": "122630", "label": "KODEX Leverage"},
}

NAVER_DOMESTIC_INDEXES = {
    "kospi": {"symbol": "KOSPI", "label": "KOSPI"},
    "kosdaq": {"symbol": "KOSDAQ", "label": "KOSDAQ"},
}

FRED_SERIES = {
    "us2y": {"series_id": "DGS2", "local_column": "US2Y", "label": "US 2Y Treasury"},
    "us_yield_curve_10y2y": {
        "series_id": "T10Y2Y",
        "local_column": "US_YIELD_CURVE_10Y2Y",
        "label": "US 10Y-2Y Treasury Spread",
    },
    "us_high_yield_oas": {
        "series_id": "BAMLH0A0HYM2",
        "local_column": "US_HIGH_YIELD_OAS",
        "label": "US High Yield OAS",
    },
    "us_financial_stress_stlfsi": {
        "series_id": "STLFSI4",
        "local_column": "US_FINANCIAL_STRESS_STLFSI",
        "label": "St. Louis Fed Financial Stress Index",
        "max_local_age_days": 14,
    },
    "us_financial_conditions_nfci": {
        "series_id": "NFCI",
        "local_column": "US_FINANCIAL_CONDITIONS_NFCI",
        "label": "Chicago Fed National Financial Conditions Index",
        "max_local_age_days": 14,
    },
}

NAVER_MARKET_INDEXES = {
    "scfi": {
        "category": "transport",
        "symbol": ".SCFIDXSSE",
        "label": "상하이컨테이너 운임지수",
        "frequency": "weekly",
        "target_observations": 160,
        "min_observations": 60,
        "max_cache_age_days": 14,
    },
    "bdti": {
        "category": "transport",
        "symbol": ".BAID",
        "label": "BDTI 원유유조선지수",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "bdi": {
        "category": "transport",
        "symbol": ".BADI",
        "label": "BDI 건화물선지수",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "iron_ore": {
        "category": "metals",
        "symbol": "TIOc1",
        "label": "철광석 선물",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "copper": {
        "category": "metals",
        "symbol": "HGcv1",
        "label": "구리 선물",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "gold": {
        "category": "metals",
        "symbol": "GCcv1",
        "label": "국제 금 선물",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "brent": {
        "category": "energy",
        "symbol": "LCOcv1",
        "label": "브렌트유 선물",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "usdcny": {
        "category": "exchangeWorld",
        "symbol": "USDCNY",
        "label": "달러/중국 위안",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "usdjpy": {
        "category": "exchangeWorld",
        "symbol": "USDJPY",
        "label": "달러/일본 엔",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "eurusd": {
        "category": "exchangeWorld",
        "symbol": "EURUSD",
        "label": "유로/달러",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "usdkrw_naver": {
        "category": "exchange",
        "symbol": "FX_USDKRW",
        "label": "원/달러",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "us2y_naver": {
        "category": "bond",
        "symbol": "US2YT=RR",
        "label": "미국 국채 2년",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "us10y_naver": {
        "category": "bond",
        "symbol": "US10YT=RR",
        "label": "미국 국채 10년",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "fr10y_naver": {
        "category": "bond",
        "symbol": "FR10YT=RR",
        "label": "프랑스 국채 10년",
        "frequency": "daily",
        "target_observations": 850,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "de10y_naver": {
        "category": "bond",
        "symbol": "DE10YT=RR",
        "label": "독일 국채 10년",
        "frequency": "daily",
        "target_observations": 850,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "jp10y_naver": {
        "category": "bond",
        "symbol": "JP10YT=RR",
        "label": "일본 국채 10년",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "jp2y_naver": {
        "category": "bond",
        "symbol": "JP2YT=RR",
        "label": "일본 국채 2년",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "jp30y_naver": {
        "category": "bond",
        "symbol": "JP30YT=RR",
        "label": "일본 국채 30년",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "kr3y": {
        "category": "bond",
        "symbol": "KR3YT=RR",
        "label": "한국 국채 3년",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "kr10y": {
        "category": "bond",
        "symbol": "KR10YT=RR",
        "label": "한국 국채 10년",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
    "kr30y": {
        "category": "bond",
        "symbol": "KR30YT=RR",
        "label": "한국 국채 30년",
        "frequency": "daily",
        "target_observations": 780,
        "min_observations": 80,
        "max_cache_age_days": 7,
    },
}
NAVER_LATEST_INDEX_IDS = tuple(NAVER_MARKET_INDEXES)

NAVER_CRYPTO_DIRECTION_INDEXES = {
    "btc": {
        "provider": "naver-crypto",
        "category": "digital-assets",
        "exchange": "UPBIT",
        "market": "KRW",
        "ticker": "BTC",
        "symbol": "BTC/KRW",
        "label": "비트코인 (원화)",
        "frequency": "daily",
        "lookback_days": 1105,
        "target_observations": 1100,
        "min_observations": 365,
        "max_cache_age_days": 2,
    }
}
RATE_SPREAD_DIRECTION_INDEXES = {
    "fr_de_10y_spread": {
        "provider": "derived",
        "category": "bond-spread",
        "symbol": "FR10YT=RR - DE10YT=RR",
        "label": "프랑스-독일 10년",
        "frequency": "daily",
        "longSeries": "fr10y_naver",
        "shortSeries": "de10y_naver",
        "formula": "같은 관측일의 프랑스 10년 금리 - 독일 10년 금리",
        "unit": "percentagePoint",
    },
    "us_10y2y_spread": {
        "provider": "derived",
        "category": "bond-spread",
        "symbol": "US10YT=RR - US2YT=RR",
        "label": "미국 10Y-2Y",
        "frequency": "daily",
        "longSeries": "us10y_naver",
        "shortSeries": "us2y_naver",
        "formula": "미국 국채 10년 금리 - 2년 금리",
        "unit": "percentagePoint",
    },
    "kr_10y3y_spread": {
        "provider": "derived",
        "category": "bond-spread",
        "symbol": "KR10YT=RR - KR3YT=RR",
        "label": "한국 10Y-3Y",
        "frequency": "daily",
        "longSeries": "kr10y",
        "shortSeries": "kr3y",
        "formula": "한국 국채 10년 금리 - 3년 금리",
        "unit": "percentagePoint",
    },
    "kr_30y10y_spread": {
        "provider": "derived",
        "category": "bond-spread",
        "symbol": "KR30YT=RR - KR10YT=RR",
        "label": "한국 30Y-10Y",
        "frequency": "daily",
        "longSeries": "kr30y",
        "shortSeries": "kr10y",
        "formula": "한국 국채 30년 금리 - 10년 금리",
        "unit": "percentagePoint",
    },
    "jp_10y2y_spread": {
        "provider": "derived",
        "category": "bond-spread",
        "symbol": "JP10YT=RR - JP2YT=RR",
        "label": "일본 10Y-2Y",
        "frequency": "daily",
        "longSeries": "jp10y_naver",
        "shortSeries": "jp2y_naver",
        "formula": "일본 국채 10년 금리 - 2년 금리",
        "unit": "percentagePoint",
    },
    "jp_30y10y_spread": {
        "provider": "derived",
        "category": "bond-spread",
        "symbol": "JP30YT=RR - JP10YT=RR",
        "label": "일본 30Y-10Y",
        "frequency": "daily",
        "longSeries": "jp30y_naver",
        "shortSeries": "jp10y_naver",
        "formula": "일본 국채 30년 금리 - 10년 금리",
        "unit": "percentagePoint",
    },
}
MARKET_DIRECTION_INDEXES = {
    **NAVER_MARKET_INDEXES,
    **NAVER_CRYPTO_DIRECTION_INDEXES,
    **RATE_SPREAD_DIRECTION_INDEXES,
}
MARKET_LATEST_INDEX_IDS = tuple(MARKET_DIRECTION_INDEXES)

RISK_GROUPS = {
    "crash": {"label": "Crash Stress", "weight": 0.18},
    "overheating": {"label": "Overheating", "weight": 0.09},
    "liquidity": {"label": "Liquidity", "weight": 0.07},
    "flow": {"label": "Flow", "weight": 0.1},
    "macro": {"label": "Macro", "weight": 0.3},
    "ai_semi": {"label": "AI Semi", "weight": 0.26},
}

M7_COMPONENT_LABELS = {
    "m7_idio_loss_5d": "M7 시장대비 고유손실",
    "worst_member_loss_5d": "최약 종목 고유손실",
    "m7_median_drawdown_60d": "M7 중간 낙폭",
    "ig_credit_loss_5d": "투자등급 금리중립 약세",
    "hy_ig_relative_5d": "하이일드-투자등급 약세",
    "ofr_fsi": "OFR 금융시스템 스트레스",
}


def clamp(value, low=0.0, high=100.0):
    return max(low, min(high, value))


def round_score(value):
    return round(clamp(value), 1)


def load_m7_credit_proxy():
    if not M7_CREDIT_FILE.exists():
        print(
            f"{M7_CREDIT_FILE.relative_to(ROOT)} 파일이 없어 M7 관찰카드를 생략합니다.",
            flush=True,
        )
        return None
    try:
        payload = json.loads(M7_CREDIT_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"M7 프록시 파일을 읽지 못했습니다: {error}", flush=True)
        return None
    latest = payload.get("latest") or {}
    score = latest.get("score")
    if not isinstance(score, (int, float)) or not 0 <= score <= 100:
        print("M7 프록시 최신 점수가 없거나 0~100 범위를 벗어났습니다.", flush=True)
        return None
    if not isinstance(payload.get("series"), list):
        print("M7 프록시 시계열이 없어 관찰카드를 생략합니다.", flush=True)
        return None
    return payload


def load_kb_market_funds():
    if not KB_MARKET_FUNDS_FILE.exists():
        print(
            f"{KB_MARKET_FUNDS_FILE.relative_to(ROOT)} 파일이 없어 KB 시장자금 관찰카드를 생략합니다.",
            flush=True,
        )
        return None
    try:
        payload = json.loads(KB_MARKET_FUNDS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"KB 시장자금 파일을 읽지 못했습니다: {error}", flush=True)
        return None
    latest = payload.get("latest") or {}
    score = latest.get("score")
    if not isinstance(score, (int, float)) or not 0 <= score <= 100:
        print("KB 시장자금 최신 점수가 없거나 0~100 범위를 벗어났습니다.", flush=True)
        return None
    if not isinstance(payload.get("series"), list) or not payload["series"]:
        print("KB 시장자금 시계열이 없어 관찰카드를 생략합니다.", flush=True)
        return None
    return payload


def load_dram_spot_prices():
    if not DRAM_SPOT_PRICES_FILE.exists():
        print(
            f"{DRAM_SPOT_PRICES_FILE.relative_to(ROOT)} 파일이 없어 DRAM 관찰카드를 생략합니다.",
            flush=True,
        )
        return None
    try:
        payload = json.loads(DRAM_SPOT_PRICES_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"DRAM 현물가격 파일을 읽지 못했습니다: {error}", flush=True)
        return None
    latest = payload.get("latest") or {}
    score = latest.get("score")
    if not isinstance(score, (int, float)) or not 0 <= score <= 100:
        print("DRAM 현물가격 최신 점수가 없거나 0~100 범위를 벗어났습니다.", flush=True)
        return None
    if not isinstance(payload.get("series"), list) or not payload["series"]:
        print("DRAM 현물가격 시계열이 없어 관찰카드를 생략합니다.", flush=True)
        return None
    return payload


def m7_credit_indicator(payload):
    latest = payload["latest"]
    top_driver = latest.get("top_driver") or {}
    top_driver_label = M7_COMPONENT_LABELS.get(
        top_driver.get("id"), top_driver.get("id") or "가용 구성요소"
    )
    member_coverage = int(latest.get("member_coverage") or 0)
    coverage_pct = float(latest.get("coverage") or 0) * 100
    idio_loss_pct = float(latest.get("m7_idio_loss_5d") or 0) * 100
    worst_loss_pct = float(latest.get("worst_member_residual_5d") or 0) * 100
    ig_loss_pct = float(latest.get("ig_credit_loss_5d") or 0) * 100
    change_1d = float(latest.get("change_1d") or 0)
    trend = "up" if change_1d > 0.5 else "down" if change_1d < -0.5 else "flat"
    quality_label = {
        "complete": "정상",
        "partial": "대체 가격원",
        "stale": "지연",
        "unavailable": "산출불가",
    }.get(latest.get("quality"), latest.get("quality") or "-")
    return {
        "id": "m7_credit_stress_proxy",
        "name": "M7 Credit Stress Proxy",
        "category": "관찰/기업신용",
        "group": "macro",
        "role": "observation",
        "value": round_score(float(latest["score"])),
        "unit": "score",
        "weight": 0.0,
        "trend": trend,
        "asOf": latest.get("as_of"),
        "quality": latest.get("quality"),
        "detail": [
            (
                f"주도요인 {top_driver_label} "
                f"{float(top_driver.get('score') or 0):.1f}점"
            ),
            (
                f"M7 중간 잔차 5D {-idio_loss_pct:+.2f}% · "
                f"최약 {latest.get('worst_member') or '-'} {worst_loss_pct:+.2f}%"
            ),
            f"IG 금리중립 손실 5D {ig_loss_pct:+.2f}% · OFR FSI {float(latest.get('ofr_fsi') or 0):.2f}",
            (
                f"구성종목 {member_coverage}/7 · 점수 커버리지 {coverage_pct:.0f}% · "
                f"품질 {quality_label} · 기준일 {latest.get('as_of') or '-'}"
            ),
            latest.get("disclaimer"),
        ],
        "source": "기존 대시보드 가격 피드 · OFR FSI · U.S. Treasury",
    }


def kb_market_funds_indicator(payload):
    latest = payload["latest"]
    amounts = latest.get("amountsKrwBillion") or {}
    derived = latest.get("derived") or {}
    rows = payload.get("series") or []
    prior_score = float(rows[-2]["score"]) if len(rows) > 1 else float(latest["score"])
    score = float(latest["score"])
    raw_score = float(latest.get("rawScore", score))
    raw_gap = raw_score - score
    score_change = score - prior_score
    trend = "up" if score_change > 0.5 else "down" if score_change < -0.5 else "flat"

    def trillion(field):
        value = amounts.get(field)
        return float(value) / 1000 if isinstance(value, (int, float)) else math.nan

    def pct(field):
        value = derived.get(field)
        return float(value) if isinstance(value, (int, float)) else math.nan

    rate_row = next(
        (
            row
            for row in reversed(rows)
            if isinstance((row.get("derived") or {}).get("bbbAaSpreadPctp"), (int, float))
            and isinstance((row.get("derived") or {}).get("cpCdSpreadPctp"), (int, float))
        ),
        None,
    )
    rate_derived = (rate_row or {}).get("derived") or {}
    rates = (rate_row or {}).get("ratesPct") or {}
    bbb_aa = rate_derived.get("bbbAaSpreadPctp")
    cp_cd = rate_derived.get("cpCdSpreadPctp")
    spread_detail = (
        f"회사채 BBB-AA {float(bbb_aa):.3f}%p · CP-CD {float(cp_cd):.3f}%p"
        f" · KB {rate_row.get('date')}"
        if isinstance(bbb_aa, (int, float)) and isinstance(cp_cd, (int, float))
        else "국내 회사채·단기자금 스프레드 일부 미수집"
    )
    source_status = payload.get("sourceStatus") or {}
    reconciliation = payload.get("reconciliation") or {}
    kb_rows = [
        row
        for row in rows
        if "KB Securities OpenAPI" in (row.get("sourceProviders") or [])
    ]
    kb_last_date = kb_rows[-1].get("date") if kb_rows else "-"
    kb_status_detail = (
        f"KB {reconciliation.get('overlapDate') or '-'} 불일치 제외"
        if reconciliation.get("status") == "failed"
        else f"KB 보강일 {kb_last_date}"
    )
    return {
        "id": "kb_domestic_funding_watch",
        "name": "국내 레버리지·대기자금",
        "category": "관찰/수급·신용",
        "group": "flow",
        "role": "observation",
        "value": round_score(score),
        "unit": "score",
        "weight": 0.0,
        "trend": trend,
        "asOf": latest.get("date"),
        "quality": "bootstrap" if len(rows) < 60 else "history-normalized",
        "detail": [
            (
                f"고객예탁금 {trillion('customerDeposits'):.2f}조원 "
                f"({pct('customerDepositsChangePct'):+.2f}%) · 신용잔고 "
                f"{trillion('creditBalance'):.2f}조원 ({pct('creditBalanceChangePct'):+.2f}%)"
            ),
            (
                f"신용/예탁금 {pct('creditToDepositsPct'):.1f}% · 미수금 "
                f"{trillion('receivables'):.2f}조원 · 미수/예탁금 "
                f"{pct('receivablesToDepositsPct'):.2f}%"
            ),
            (
                f"5일 확인점수 {score:.1f} · 당일 원점수 {raw_score:.1f} "
                f"(확인점수 대비 {raw_gap:+.1f}점)"
            ),
            spread_detail,
            (
                f"FreeSIS 확정일 {latest.get('date') or '-'} · {kb_status_detail} · "
                f"누적 {len(rows)}일 · "
                f"{'고정 위험구간으로 초기 관찰' if len(rows) < 60 else 'expanding 혼합 정규화 후 과거방향 5일 EWM'}"
            ),
        ],
        "source": "금융투자협회 FreeSIS: 증시자금·신용공여 추이 · KB증권 OpenAPI: IVA10370 최종일",
        "sourceUrl": "https://freesis.kofia.or.kr/stat/main.do",
        "sourceUrls": [
            "https://freesis.kofia.or.kr/stat/main.do",
            "https://openapi.kbsec.com/apidoc_b2c",
        ],
        "sourceStatus": source_status,
        "metrics": {
            "customerDepositsKrwTrillion": round(trillion("customerDeposits"), 3),
            "creditBalanceKrwTrillion": round(trillion("creditBalance"), 3),
            "receivablesKrwTrillion": round(trillion("receivables"), 3),
            "creditToDepositsPct": round(pct("creditToDepositsPct"), 3),
            "receivablesToDepositsPct": round(pct("receivablesToDepositsPct"), 3),
            "rawScore": round(raw_score, 1),
            "rawScoreGap": round(raw_gap, 1),
            "corporateAa3yPct": rates.get("corporateAa3y"),
            "corporateBbb3yPct": rates.get("corporateBbb3y"),
            "cp91dPct": rates.get("cp91d"),
            "cd91dPct": rates.get("cd91d"),
        },
    }


def dram_spot_price_indicator(payload):
    latest = payload["latest"]
    products = {row["id"]: row for row in latest.get("products") or []}
    change_1d = float(latest.get("change1d") or 0)
    trend = "up" if change_1d > 0.5 else "down" if change_1d < -0.5 else "flat"

    def product_text(product_id):
        row = products.get(product_id) or {}
        return (
            f"{row.get('label') or product_id} ${float(row.get('priceUsd') or 0):.2f} · "
            f"20일 {float(row.get('return20dPct') or 0):+.1f}%"
        )

    high_gaps = [
        float(row.get("highGapPct") or 0)
        for row in products.values()
        if isinstance(row.get("highGapPct"), (int, float))
    ]
    average_high_gap = statistics.fmean(high_gaps) if high_gaps else math.nan
    official_count = int(
        (payload.get("qualityChecks") or {}).get("officialObservationCount") or 0
    )
    quality = "official-history"
    return {
        "id": "dram_spot_cycle_watch",
        "name": "DRAM 현물가격 사이클",
        "category": "관찰/반도체 가격",
        "group": "ai_semi",
        "role": "observation",
        "value": round_score(float(latest["score"])),
        "unit": "score",
        "weight": 0.0,
        "trend": trend,
        "asOf": latest.get("date"),
        "quality": quality,
        "detail": [
            f"{product_text('DDR5_16Gb')} · {product_text('DDR4_16Gb')}",
            (
                f"4개 제품 20일 상승 확산 {float(latest.get('positiveBreadthPct') or 0):.0f}% · "
                f"보유이력 고점 대비 평균 {average_high_gap:+.1f}%"
            ),
            (
                f"TrendForce 공식 관측 {official_count}개 · "
                f"{payload.get('historyStart') or '-'}~{latest.get('date') or '-'}"
            ),
        ],
        "source": "TrendForce 공식 공개 DRAM 현물가격",
        "sourceUrl": "https://www.trendforce.com/price/dram/lpddr_spot",
        "sourceUrls": [
            "https://www.trendforce.com/price/dram/lpddr_spot",
        ],
        "metrics": {
            "positiveBreadthPct": latest.get("positiveBreadthPct"),
            "averageHighGapPct": round(average_high_gap, 2) if math.isfinite(average_high_gap) else None,
            "rawScore": latest.get("rawScore"),
            "historyStart": payload.get("historyStart"),
        },
    }


def fetch_yahoo_chart(symbol, range_value="2y"):
    encoded_symbol = urllib.parse.quote(symbol, safe="")
    errors = []
    payload = None
    for url_template in YAHOO_CHART_URLS:
        request = urllib.request.Request(
            url_template.format(symbol=encoded_symbol, range_value=range_value),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except Exception as error:
            errors.append(f"{urllib.parse.urlparse(url_template).netloc}: {error}")

    if payload is None:
        raise RuntimeError(f"{symbol}: Yahoo Finance 조회 실패 ({'; '.join(errors)})")

    chart = payload.get("chart", {})
    if chart.get("error"):
        raise RuntimeError(f"{symbol}: {chart['error']}")

    result = chart["result"][0]
    timestamps = result.get("timestamp", [])
    quote = result["indicators"]["quote"][0]
    closes = quote.get("close", [])
    volumes = quote.get("volume", [])

    series = []
    for index, timestamp in enumerate(timestamps):
        close = closes[index] if index < len(closes) else None
        if close is None:
            continue
        volume = volumes[index] if index < len(volumes) else None
        series.append(
            {
                "date": datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat(),
                "close": float(close),
                "volume": int(volume) if isinstance(volume, (int, float)) else None,
            }
        )

    if len(series) < 80:
        raise RuntimeError(f"{symbol}: not enough observations ({len(series)})")
    return series


def load_history_yahoo_series_map():
    if not HISTORY_CACHE_FILE.exists():
        return {}
    try:
        payload = json.loads(HISTORY_CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"Yahoo 장기 캐시를 읽지 못했습니다: {error}", flush=True)
        return {}
    yahoo_map = payload.get("yahoo")
    return yahoo_map if isinstance(yahoo_map, dict) else {}


def fetch_yahoo_chart_with_fallback(symbol, cached_series=None, range_value="2y"):
    cached_series = cached_series if isinstance(cached_series, list) else []
    try:
        live_series = fetch_yahoo_chart(symbol, range_value=range_value)
    except Exception:
        if len(cached_series) < 80:
            raise
        print(
            f"Yahoo 저장값 대체: {symbol} (신규 조회 실패, 최신 {cached_series[-1]['date']})",
            flush=True,
        )
        return cached_series, "history-cache"

    if not cached_series or cached_series[-1].get("date", "") <= live_series[-1]["date"]:
        return live_series, "yahoo"

    live_start_date = live_series[0]["date"]
    merged = {
        point["date"]: point
        for point in cached_series
        if isinstance(point, dict)
        and point.get("date", "") >= live_start_date
        and isinstance(point.get("close"), (int, float))
    }
    merged.update({point["date"]: point for point in live_series})
    merged_series = [merged[date] for date in sorted(merged)]
    print(
        "Yahoo 저장값 보강: "
        f"{symbol} ({live_series[-1]['date']} -> {merged_series[-1]['date']})",
        flush=True,
    )
    return merged_series, "yahoo+history-cache"


def _merge_price_series(base_series, supplemental_series):
    merged = {
        point["date"]: point
        for point in base_series or []
        if isinstance(point, dict)
        and point.get("date")
        and isinstance(point.get("close"), (int, float))
    }
    merged.update(
        {
            point["date"]: point
            for point in supplemental_series or []
            if isinstance(point, dict)
            and point.get("date")
            and isinstance(point.get("close"), (int, float))
        }
    )
    return [merged[date] for date in sorted(merged)]


def load_verified_local_yahoo_series(data_file=None, metadata_file=None):
    """검증된 ML 원자료에서 대시보드 Yahoo 시계열의 최신 EOD를 읽습니다."""

    data_path = Path(data_file or MARKET_DATA_FILE)
    metadata_path = Path(metadata_file or MARKET_DATA_METADATA_FILE)
    if not data_path.exists() or not metadata_path.exists():
        return {}
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    sources = {
        str(source.get("column")): source
        for source in metadata.get("sources") or []
        if isinstance(source, dict)
    }
    allowed_columns = {
        column
        for column in LOCAL_MARKET_YAHOO_COLUMNS.values()
        if str((sources.get(column) or {}).get("status")) in {"ok", "supplemented"}
    }
    if not allowed_columns:
        return {}

    by_column = {column: [] for column in allowed_columns}
    try:
        with data_path.open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                date = str(row.get("date") or "")
                if not date:
                    continue
                for column in allowed_columns:
                    raw_value = row.get(column)
                    if raw_value in (None, "", "."):
                        continue
                    try:
                        close = float(raw_value)
                    except ValueError:
                        continue
                    if math.isfinite(close):
                        by_column[column].append(
                            {"date": date, "close": close, "volume": None}
                        )
    except OSError:
        return {}

    verified = {}
    for key, column in LOCAL_MARKET_YAHOO_COLUMNS.items():
        points = by_column.get(column) or []
        if not points:
            continue
        expected_last_date = str((sources.get(column) or {}).get("lastDate") or "")
        if expected_last_date and points[-1]["date"] != expected_last_date:
            continue
        verified[key] = points
    return verified


def supplement_yahoo_series_from_market_data(
    series_map,
    fetch_statuses,
    data_file=None,
    metadata_file=None,
):
    """Yahoo chart 응답이 늦을 때 동일 원천의 검증된 ML EOD로 최신일을 보강합니다."""

    augmented = dict(series_map)
    statuses = dict(fetch_statuses)
    local_series = load_verified_local_yahoo_series(data_file, metadata_file)
    for key, supplemental in local_series.items():
        current = augmented.get(key) or []
        if current and supplemental[-1]["date"] <= current[-1]["date"]:
            continue
        first_date = current[0]["date"] if current else ""
        recent_supplemental = [
            point for point in supplemental if not first_date or point["date"] >= first_date
        ]
        previous_date = current[-1]["date"] if current else "없음"
        augmented[key] = _merge_price_series(current, recent_supplemental)
        statuses[key] = f"{statuses.get(key, 'yahoo')}+market-data"
        print(
            f"Yahoo ML 원자료 EOD 보강: {TICKERS[key]['symbol']} "
            f"({previous_date} -> {augmented[key][-1]['date']})",
            flush=True,
        )
    return augmented, statuses


def update_market_history_cache(series_map, naver_map, fred_map, output_file=None):
    """현재 검증 시계열을 장기 캐시에 증분 병합해 아침 브리핑 날짜를 맞춥니다."""

    output_path = Path(output_file or HISTORY_CACHE_FILE)
    try:
        payload = json.loads(output_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    for section, fresh_map in (
        ("yahoo", series_map),
        ("naver", naver_map),
        ("fred", fred_map),
    ):
        existing_map = payload.get(section) if isinstance(payload.get(section), dict) else {}
        merged_map = dict(existing_map)
        for key, points in fresh_map.items():
            merged_map[key] = _merge_price_series(existing_map.get(key, []), points)
        payload[section] = merged_map
    all_dates = [
        point["date"]
        for section in ("yahoo", "naver", "fred")
        for points in payload[section].values()
        for point in points[:1]
    ]
    payload.update(
        {
            "schemaVersion": 2,
            "generatedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
            "source": "Yahoo Finance, Naver Finance equity, and FRED endpoints · verified incremental merge",
            "startDate": min(all_dates) if all_dates else payload.get("startDate"),
        }
    )
    output_path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")


def yahoo_snapshot_source(fetch_status):
    if "market-data" in str(fetch_status):
        return "Yahoo Finance + verified market_data.csv EOD"
    if fetch_status == "yahoo+naver":
        return "Yahoo Finance + Naver Finance index"
    if fetch_status == "yahoo+history-cache":
        return "Yahoo Finance + previous verified history cache"
    if fetch_status == "history-cache":
        return "Previous verified Yahoo Finance history cache"
    return "Yahoo Finance"


def fetch_naver_chart(symbol, lookback_days=760, start_date=None, end_date=None):
    end_date = end_date or datetime.now(KST).strftime("%Y%m%d")
    start_date = start_date or (datetime.now(KST) - timedelta(days=lookback_days)).strftime("%Y%m%d")
    params = urllib.parse.urlencode(
        {
            "symbol": symbol,
            "requestType": 1,
            "startTime": start_date,
            "endTime": end_date,
            "timeframe": "day",
        }
    )
    request = urllib.request.Request(
        f"https://api.finance.naver.com/siseJson.naver?{params}",
        headers={"User-Agent": USER_AGENT, "Accept": "text/plain"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        text = response.read().decode("utf-8", errors="ignore").strip()

    rows = ast.literal_eval(text)
    series = []
    for row in rows[1:]:
        if not isinstance(row, list) or len(row) < 7:
            continue
        date = datetime.strptime(str(row[0]), "%Y%m%d").date().isoformat()
        series.append(
            {
                "date": date,
                "close": float(row[4]),
                "volume": int(row[5]),
                "foreignOwnership": float(row[6]) if row[6] is not None else None,
            }
        )

    if len(series) < 80:
        raise RuntimeError(f"{symbol}: not enough Naver observations ({len(series)})")
    return series


def fetch_domestic_official_close_frame(date_key, *, market):
    """KRX 조회만 기존 breadth 전용 환경에 격리하고 JSON으로 결과를 받습니다."""
    interpreter = os.environ.get("KOSPI_BREADTH_PYTHON")
    if not interpreter:
        from pykrx import stock
        return stock.get_market_ohlcv(date_key, market=market)
    code = """
import contextlib
import sys
with contextlib.redirect_stdout(sys.stderr):
    from pykrx import stock
    frame = stock.get_market_ohlcv(sys.argv[1], market=sys.argv[2])
print(frame.to_json(orient="table"))
"""
    result = subprocess.run(
        [interpreter, "-c", code, date_key, market],
        capture_output=True, text=True, check=True, timeout=45,
    )
    import pandas as pd
    return pd.read_json(io.StringIO(result.stdout), orient="table")


def reconcile_domestic_eod_prices(series_map, naver_map, *, now=None, fetch_official=None):
    """전일 국내 종가 충돌은 KRX가 Yahoo와 일치할 때만 네이버 종가를 보정합니다."""
    today = (now or datetime.now(KST)).astimezone(KST).date()
    reconciled = dict(naver_map)
    evidence = []
    official_frames = {}
    for key in sorted(set(series_map) & set(naver_map) & set(NAVER_SYMBOLS) & set(TICKERS)):
        if not series_map[key] or not naver_map[key]:
            continue
        yahoo, naver = series_map[key][-1], naver_map[key][-1]
        symbol = TICKERS[key]["symbol"]
        ticker = NAVER_SYMBOLS[key]["symbol"]
        if symbol not in (f"{ticker}.KS", f"{ticker}.KQ") or yahoo["date"] != naver["date"]:
            continue
        observed = datetime.strptime(naver["date"], "%Y-%m-%d").date()
        prices = (yahoo.get("close"), naver.get("close"))
        if observed >= today or any(
            not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0
            for value in prices
        ):
            continue
        if abs(yahoo["close"] / naver["close"] - 1) * 100 <= 5:
            continue
        market = "KOSPI" if symbol.endswith(".KS") else "KOSDAQ"
        frame_key = (observed, market)
        try:
            if frame_key not in official_frames:
                if fetch_official is None:
                    fetch_official = fetch_domestic_official_close_frame
                official_frames[frame_key] = fetch_official(observed.strftime("%Y%m%d"), market=market)
            frame = official_frames[frame_key]
            if frame is None or not frame.index.is_unique or ticker not in frame.index:
                continue
            official_close = float(frame.loc[ticker, "종가"])
        except Exception as error:
            official_frames[frame_key] = None
            print(f"국내 종가 KRX 대조 불가: {key} · {type(error).__name__} · 기존 품질검증 유지", flush=True)
            continue
        # 같은 날짜의 독립 원천 두 곳이 사실상 동일한 경우만 허용합니다.
        if not math.isfinite(official_close) or official_close <= 0:
            continue
        if not math.isclose(yahoo["close"], official_close, rel_tol=0, abs_tol=0.01):
            continue
        verified_at = (now or datetime.now(KST)).isoformat()
        reconciled[key] = [*naver_map[key][:-1], {
            **naver, "close": official_close, "originalClose": naver["close"],
            "closeSource": "KRX verified EOD", "closeVerifiedAt": verified_at,
        }]
        evidence.append({
            "key": key, "ticker": ticker, "market": market, "date": naver["date"],
            "yahooClose": yahoo["close"], "naverOriginalClose": naver["close"],
            "krxClose": official_close, "verifiedAt": verified_at,
        })
        print(f"국내 종가 KRX 대조 보정: {key} {naver['date']} · Naver {naver['close']} -> KRX {official_close} · Yahoo 일치", flush=True)
    return reconciled, evidence


def supplement_domestic_index_series(series_map, max_workers=2):
    results = {}
    statuses = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(fetch_naver_chart, config["symbol"]): key
            for key, config in NAVER_DOMESTIC_INDEXES.items()
        }
        for future in as_completed(futures):
            key = futures[future]
            try:
                naver_series = future.result()
            except Exception as exc:
                statuses[key] = f"yahoo_only: {exc}"
                continue
            merged = {point["date"]: point for point in series_map[key]}
            merged.update({point["date"]: point for point in naver_series})
            results[key] = [merged[date] for date in sorted(merged)]
            statuses[key] = "yahoo+naver"

    for key in NAVER_DOMESTIC_INDEXES:
        if key in results:
            series_map[key] = results[key]
        statuses.setdefault(key, "yahoo_only")
    return series_map, statuses


def parse_naver_number(value):
    if value in (None, "", "-"):
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def fetch_naver_market_index_series(config, page_size=60):
    category = config["category"]
    symbol = config["symbol"]
    target_observations = int(config.get("target_observations", 780))
    max_pages = max(1, math.ceil(target_observations / page_size))
    encoded_symbol = urllib.parse.quote(symbol, safe="")
    observations = {}

    for page in range(1, max_pages + 1):
        params = urllib.parse.urlencode({"page": page, "pageSize": page_size})
        url = NAVER_MARKET_INDEX_URL.format(category=category, symbol=encoded_symbol)
        request = urllib.request.Request(
            f"{url}?{params}",
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))

        if not isinstance(payload, list):
            raise RuntimeError(f"{symbol}: Naver market index 응답 형식이 예상과 다릅니다.")
        if not payload:
            break

        for row in payload:
            traded_at = str(row.get("localTradedAt") or "")
            close = parse_naver_number(row.get("closePrice"))
            if len(traded_at) < 10 or close is None:
                continue
            date = traded_at[:10]
            observations[date] = {
                "date": date,
                "observedAt": traded_at,
                "close": close,
                "open": parse_naver_number(row.get("openPrice")),
                "high": parse_naver_number(row.get("highPrice")),
                "low": parse_naver_number(row.get("lowPrice")),
                "volume": None,
            }

        if len(payload) < page_size:
            break

    series = [observations[date] for date in sorted(observations)]
    if len(series) < int(config.get("min_observations", 80)):
        raise RuntimeError(f"{symbol}: not enough Naver market index observations ({len(series)})")
    return series[-target_observations:]


def _naver_previous_close(payload, current_value):
    for item in payload.get("marketIndexTotalInfos") or []:
        if item.get("code") == "lastClosePrice":
            previous_close = parse_naver_number(item.get("value"))
            if previous_close is not None:
                return previous_close
    fluctuations = parse_naver_number(payload.get("fluctuations"))
    return current_value - fluctuations if fluctuations is not None else None


def _naver_metal_close_date(payload, symbol, previous_close):
    """금속 상세 시세에서 전일 종가에 직접 붙은 현지 기준일만 인정한다."""
    if payload.get("reutersCode") != symbol or not math.isfinite(previous_close) or previous_close <= 0:
        return None
    quotes = [row for row in payload.get("marketIndexTotalInfos") or [] if row.get("code") == "lastClosePrice"]
    if len(quotes) != 1 or parse_naver_number(quotes[0].get("value")) != previous_close:
        return None
    try:
        day = datetime.strptime(str(quotes[0].get("keyDesc")), "%Y.%m.%d.").date()
        traded = datetime.fromisoformat(payload["localTradedAt"].replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if not traded.tzinfo or day > traded.date() or day > datetime.now(traded.tzinfo).date():
        return None
    # 거래가 드문 철광석은 종가와 마지막 체결일이 같을 수 있다.
    if day == traded.date() and parse_naver_number(payload.get("closePrice")) != previous_close:
        return None
    return day.isoformat()


def _naver_snapshot_display_status(payload):
    delay_name = str(payload.get("delayTimeName") or "").strip()
    if delay_name:
        return delay_name
    price_data_type = str(payload.get("priceDataType") or "")
    if price_data_type == "NOTICE_ROUND":
        return "실시간 고시"
    if price_data_type == "CLOSING_PRICE":
        return "마감"
    delay_time = payload.get("delayTime")
    if delay_time == 0 or payload.get("marketStatus") == "OPEN":
        return "실시간"
    return "최신"


def fetch_naver_market_index_latest_snapshot(config):
    category = config["category"]
    symbol = config["symbol"]
    encoded_symbol = urllib.parse.quote(symbol, safe="")
    if category == "bond":
        url = NAVER_BOND_LIVE_URL.format(symbol=encoded_symbol)
    else:
        url = NAVER_MARKET_INDEX_DETAIL_URL.format(
            category=category,
            symbol=encoded_symbol,
        )
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))

    if category == "exchange":
        payload = payload.get("exchangeInfo") or {}

    traded_at = str(payload.get("localTradedAt") or payload.get("localDate") or "")
    if category == "bond":
        current_value = parse_naver_number(payload.get("closePriceYield"))
        previous_close = parse_naver_number(payload.get("yieldToLastClosePrice"))
    else:
        current_value = parse_naver_number(payload.get("closePrice"))
        previous_close = (
            _naver_previous_close(payload, current_value)
            if current_value is not None
            else None
        )
    if len(traded_at) < 16 or current_value is None or previous_close is None:
        raise RuntimeError(f"{symbol}: Naver 최신값 응답에 필수값이 없습니다.")

    change = current_value - previous_close
    close_date = _naver_metal_close_date(payload, symbol, previous_close) if category == "metals" else None
    return {
        "date": traded_at[:10],
        "observedAt": traded_at,
        "close": current_value,
        "previousClose": previous_close,
        **({"previousCloseDate": close_date} if close_date else {}),
        "change": round(change, 6),
        "changeBps": round(change * 100, 2) if category == "bond" else None,
        "marketStatus": payload.get("marketStatus"),
        "delayTime": payload.get("delayTime"),
        "delayTimeName": payload.get("delayTimeName"),
        "priceDataType": payload.get("priceDataType"),
        "displayStatus": _naver_snapshot_display_status(payload),
        "source": "Naver Pay Securities latest market-index endpoint",
    }


def load_naver_market_index_cache_payload():
    if not NAVER_MARKET_INDEX_CACHE_FILE.exists():
        return {}
    try:
        payload = json.loads(NAVER_MARKET_INDEX_CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if payload.get("schemaVersion") != 1:
        return {}
    return payload


def load_naver_market_index_cache():
    return load_naver_market_index_cache_payload().get("series") or {}


def _is_recent_market_index_cache(series, max_age_days):
    try:
        last_date = datetime.strptime(series[-1]["date"], "%Y-%m-%d").date()
    except (IndexError, KeyError, TypeError, ValueError):
        return False
    return 0 <= (datetime.now(KST).date() - last_date).days <= max_age_days


def _is_recent_live_snapshot(snapshot, max_age_hours=36):
    try:
        observed_at = datetime.fromisoformat(str(snapshot["observedAt"]))
    except (KeyError, TypeError, ValueError):
        return False
    if observed_at.tzinfo is None:
        return False
    age = datetime.now(KST) - observed_at.astimezone(KST)
    return timedelta(0) <= age <= timedelta(hours=max_age_hours)


def _snapshot_is_newer(snapshot, confirmed):
    """동일 관측일은 양쪽의 시간대 포함 시각이 있을 때만 최신 여부를 판정합니다."""
    snapshot_date = str(snapshot.get("date") or "")
    confirmed_date = str(confirmed.get("date") or "")
    if not snapshot_date or snapshot_date < confirmed_date:
        return False
    if snapshot_date > confirmed_date:
        return True
    try:
        current = datetime.fromisoformat(str(snapshot.get("observedAt") or ""))
        previous = datetime.fromisoformat(str(confirmed.get("observedAt") or ""))
        return bool(current.tzinfo and previous.tzinfo and current > previous)
    except ValueError:
        return False


def fetch_naver_market_index_latest_snapshots(
    series_map,
    cached_snapshots=None,
    max_workers=6,
):
    cached_snapshots = cached_snapshots or {}
    snapshots = {}
    statuses = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(
                fetch_naver_market_index_latest_snapshot,
                NAVER_MARKET_INDEXES[key],
            ): key
            for key in NAVER_LATEST_INDEX_IDS
        }
        for future in as_completed(futures):
            key = futures[future]
            try:
                snapshot = future.result()
                statuses[key] = "live"
            except Exception as exc:
                cached = cached_snapshots.get(key) or {}
                if not _is_recent_live_snapshot(cached):
                    statuses[key] = f"unavailable: {exc}"
                    continue
                snapshot = dict(cached)
                statuses[key] = f"cache_fallback: {exc}"

            confirmed_rows = series_map.get(key) or []
            confirmed = confirmed_rows[-1] if confirmed_rows else {}
            confirmed_date = str(confirmed.get("date") or "")
            snapshot["confirmedDate"] = confirmed_date or None
            # 확정 이력은 보존하고, 같은 날에도 더 늦게 관측한 시세를 별도로 제공합니다.
            snapshot["isProvisional"] = bool(
                _snapshot_is_newer(snapshot, confirmed)
                and _is_recent_live_snapshot(snapshot)
            )
            snapshot["fetchStatus"] = statuses[key]
            snapshots[key] = snapshot

    return (
        {key: snapshots[key] for key in NAVER_LATEST_INDEX_IDS if key in snapshots},
        {key: statuses.get(key, "unavailable") for key in NAVER_LATEST_INDEX_IDS},
    )


def make_aligned_difference_series(first_series, second_series):
    """두 원천의 공통 관측일만 사용해 첫 번째 값에서 두 번째 값을 뺍니다."""
    first_by_date = {point["date"]: point["close"] for point in first_series}
    second_by_date = {point["date"]: point["close"] for point in second_series}
    return [
        {
            "date": date,
            "close": round(first_by_date[date] - second_by_date[date], 6),
            "volume": None,
        }
        for date in sorted(set(first_by_date).intersection(second_by_date))
    ]


def build_rate_spread_series(series_map):
    """공통 관측일의 국채금리로 만기 간·국가 간 금리차를 만듭니다."""
    augmented = dict(series_map)
    for key, config in RATE_SPREAD_DIRECTION_INDEXES.items():
        augmented.pop(key, None)
        long_series = augmented.get(config["longSeries"]) or []
        short_series = augmented.get(config["shortSeries"]) or []
        if long_series and short_series:
            augmented[key] = make_aligned_difference_series(long_series, short_series)
            long_by_date = {row["date"]: row for row in long_series}
            short_by_date = {row["date"]: row for row in short_series}
            for row in augmented[key]:
                # 동일 일자의 잠정 스프레드는 두 확정 금리보다 모두 늦어야 합니다.
                values = [source[row["date"]].get("observedAt", "") for source in (long_by_date, short_by_date)]
                try:
                    times = [datetime.fromisoformat(value) for value in values]
                    if all(value.tzinfo for value in times):
                        row["observedAt"] = values[times.index(max(times))]
                except ValueError:
                    pass
    return augmented


def build_rate_spread_live_snapshots(series_map, snapshots, statuses=None):
    """동일 관측일의 두 금리만 결합하고 오래된 파생값은 제거합니다."""
    augmented = dict(snapshots)
    augmented_statuses = dict(statuses or {})
    for key, config in RATE_SPREAD_DIRECTION_INDEXES.items():
        augmented.pop(key, None)
        augmented_statuses.pop(key, None)
        long_id = config["longSeries"]
        short_id = config["shortSeries"]
        long_snapshot = snapshots.get(long_id) or {}
        short_snapshot = snapshots.get(short_id) or {}
        if not long_snapshot or long_snapshot.get("date") != short_snapshot.get("date"):
            continue
        required = (
            long_snapshot.get("close"),
            short_snapshot.get("close"),
            long_snapshot.get("previousClose"),
            short_snapshot.get("previousClose"),
        )
        if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in required):
            continue

        close = long_snapshot["close"] - short_snapshot["close"]
        previous_close = long_snapshot["previousClose"] - short_snapshot["previousClose"]
        confirmed_rows = series_map.get(key) or []
        confirmed_date = confirmed_rows[-1]["date"] if confirmed_rows else None
        # 스프레드는 더 오래된 구성 금리의 관측시각으로 최신성을 평가합니다.
        try:
            source_times = [str(item.get("observedAt") or "") for item in (long_snapshot, short_snapshot)]
            parsed_times = [datetime.fromisoformat(value.replace("Z", "+00:00")) for value in source_times]
            if any(value.tzinfo is None for value in parsed_times):
                continue
            observed_at = source_times[parsed_times.index(min(parsed_times))]
        except ValueError:
            continue
        is_provisional = bool(
            long_snapshot.get("isProvisional") or short_snapshot.get("isProvisional")
        )
        source_statuses = [
            augmented_statuses.get(long_id, "unknown"),
            augmented_statuses.get(short_id, "unknown"),
        ]
        derived_status = f"derived: {' + '.join(source_statuses)}"
        augmented[key] = {
            "date": long_snapshot["date"],
            "observedAt": observed_at,
            "close": round(close, 6),
            "previousClose": round(previous_close, 6),
            "change": round(close - previous_close, 6),
            "changeBps": round((close - previous_close) * 100, 2),
            "marketStatus": (
                "OPEN"
                if "OPEN" in {long_snapshot.get("marketStatus"), short_snapshot.get("marketStatus")}
                else "CLOSED"
            ),
            "delayTime": None,
            "delayTimeName": None,
            "priceDataType": "INDICATIVE" if is_provisional else "CLOSING_PRICE",
            "displayStatus": "장중 계산" if is_provisional else "최근 EOD 계산",
            "source": f"Naver Pay Securities · {config['formula']}",
            "confirmedDate": confirmed_date,
            "isProvisional": is_provisional,
            "fetchStatus": derived_status,
        }
        augmented_statuses[key] = derived_status
    return augmented, augmented_statuses


def write_naver_market_index_cache(series_map, fetch_statuses, live_snapshots=None, live_statuses=None):
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    cached_payload = load_naver_market_index_cache_payload()
    cache_series = dict(series_map)
    cache_snapshots = dict(live_snapshots or {})
    cache_statuses = dict(live_statuses or {})
    for key in NAVER_CRYPTO_DIRECTION_INDEXES:
        cached_series = (cached_payload.get("series") or {}).get(key)
        cached_snapshot = (cached_payload.get("liveSnapshots") or {}).get(key)
        if cached_series:
            cache_series[key] = cached_series
            fetch_statuses[key] = (cached_payload.get("metadata") or {}).get(key, {}).get(
                "fetchStatus", "cache_fallback"
            )
        if cached_snapshot:
            cache_snapshots[key] = cached_snapshot
        if key in cache_series:
            cache_statuses[key] = (cached_payload.get("liveSnapshotStatuses") or {}).get(
                key, fetch_statuses.get(key, "cache_fallback")
            )

    cache_series = build_rate_spread_series(cache_series)
    for key, config in RATE_SPREAD_DIRECTION_INDEXES.items():
        if key in cache_series:
            fetch_statuses[key] = (
                f"derived: {config['longSeries']} - {config['shortSeries']}"
            )
    cache_snapshots, cache_statuses = build_rate_spread_live_snapshots(
        cache_series,
        cache_snapshots,
        cache_statuses,
    )

    metadata = {}
    for key, rows in cache_series.items():
        config = MARKET_DIRECTION_INDEXES.get(key)
        if not config or not rows:
            continue
        metadata[key] = {
            **config,
            "fetchStatus": fetch_statuses.get(key, "unknown"),
            "observations": len(rows),
            "firstDate": rows[0]["date"],
            "lastDate": rows[-1]["date"],
        }
    payload = {
        "schemaVersion": 1,
        "generatedAt": now,
        "source": "Naver Pay Securities market-index and crypto endpoints · 국채금리 스프레드 파생",
        "sourcePages": {
            "transport": "https://stock.naver.com/market/marketindex/transport",
            "metals": "https://stock.naver.com/market/marketindex/metals",
            "energy": "https://stock.naver.com/market/marketindex/energy",
            "bond": "https://stock.naver.com/market/marketindex/bondAndInterest/bond",
            "exchange": "https://stock.naver.com/marketindex/exchange/FX_USDKRW/price",
            "exchangeWorld": "https://stock.naver.com/market/marketindex/exchangeRate/exchangeWorld",
            "bitcoin": "https://stock.naver.com/market/crypto",
        },
        "metadata": metadata,
        "series": cache_series,
        "liveSnapshotsGeneratedAt": now,
        "liveSnapshots": cache_snapshots,
        "liveSnapshotStatuses": cache_statuses,
    }
    NAVER_MARKET_INDEX_CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")


def fetch_naver_crypto_direction_series(config, now=None):
    """네이버 가상자산 API에서 업비트 BTC/KRW 일봉을 조회한다."""
    now = (now or datetime.now(KST)).astimezone(KST)
    start = now - timedelta(days=int(config.get("lookback_days", 1105)))
    params = urllib.parse.urlencode(
        {
            "from": start.replace(hour=9, minute=0, second=0, microsecond=0).strftime(
                "%Y-%m-%dT%H:%M:%S"
            ),
            "to": now.strftime("%Y-%m-%dT%H:%M:%S"),
        }
    )
    url = NAVER_CRYPTO_CANDLE_URL.format(
        exchange=config["exchange"],
        market=config["market"],
        ticker=config["ticker"],
        candle_type="days",
    )
    request = urllib.request.Request(
        f"{url}?{params}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, list):
        raise RuntimeError("BTC/KRW: Naver 가상자산 응답 형식이 예상과 다릅니다.")
    return payload


def _parse_iso_datetime(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _prepare_naver_crypto_direction_series(
    series,
    config,
    fetch_status,
    cached_snapshot=None,
    now=None,
):
    """완료된 BTC 일봉과 진행 중인 09시 기준 일봉을 분리한다."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    observations = {}
    for point in series or []:
        traded_at = _parse_iso_datetime(point.get("tradeBaseAt"))
        close = parse_naver_number(point.get("closePrice"))
        if traded_at is None or close is None:
            continue
        date = traded_at.astimezone(timezone.utc).date().isoformat()
        observations[date] = {
            "date": date,
            "close": close,
            "open": parse_naver_number(point.get("openPrice")),
            "high": parse_naver_number(point.get("highPrice")),
            "low": parse_naver_number(point.get("lowPrice")),
            "volume": parse_naver_number(point.get("accumulatedTradingVolume")),
            "tradeBaseAt": point.get("tradeBaseAt"),
            "lastTradeAt": point.get("lastTradeAt"),
        }
    rows = [observations[date] for date in sorted(observations)]
    if len(rows) < int(config.get("min_observations", 80)):
        raise RuntimeError(f"{config['symbol']}: 방향성 차트 관측치 부족 ({len(rows)})")

    latest = rows[-1]
    latest_started_at = _parse_iso_datetime(latest.get("tradeBaseAt"))
    is_provisional = bool(
        latest_started_at is not None
        and now < latest_started_at.astimezone(timezone.utc) + timedelta(days=1)
    )
    confirmed = rows[:-1] if is_provisional else rows
    if not confirmed:
        raise RuntimeError(f"{config['symbol']}: 확정 일봉이 없습니다.")
    previous = confirmed[-1] if is_provisional else rows[-2]
    target = int(config.get("target_observations", len(confirmed)))
    confirmed = confirmed[-target:]

    observed_at = latest.get("lastTradeAt") or datetime.now(KST).isoformat(timespec="seconds")
    if str(fetch_status).startswith("cache_fallback") and cached_snapshot:
        observed_at = cached_snapshot.get("observedAt") or observed_at
    snapshot = {
        "date": latest["date"],
        "observedAt": observed_at,
        "close": latest["close"],
        "previousClose": previous["close"],
        "change": round(latest["close"] - previous["close"], 6),
        "changeBps": None,
        "marketStatus": "OPEN" if is_provisional else "CLOSED",
        "delayTime": None,
        "delayTimeName": None,
        "priceDataType": "INDICATIVE" if is_provisional else "CLOSING_PRICE",
        "displayStatus": "24시간 거래" if is_provisional else "최근 EOD",
        "source": "Naver Pay Securities crypto endpoint · Upbit BTC/KRW",
        "confirmedDate": confirmed[-1]["date"],
        "isProvisional": is_provisional,
        "fetchStatus": fetch_status,
    }
    return confirmed, snapshot


def refresh_naver_crypto_direction_cache():
    payload = load_naver_market_index_cache_payload()
    if not payload.get("series"):
        raise RuntimeError("시장 방향성 캐시가 없어 비트코인을 추가할 수 없습니다.")

    payload.setdefault("metadata", {})
    payload.setdefault("liveSnapshots", {})
    payload.setdefault("liveSnapshotStatuses", {})
    for key, config in NAVER_CRYPTO_DIRECTION_INDEXES.items():
        cached_rows = list((payload.get("series") or {}).get(key) or [])
        cached_snapshot = (payload.get("liveSnapshots") or {}).get(key) or {}
        try:
            series = fetch_naver_crypto_direction_series(config)
            fetch_status = "naver-crypto"
        except Exception as exc:
            if not _is_recent_market_index_cache(
                cached_rows, config["max_cache_age_days"]
            ):
                print(f"선택 지표 {config['symbol']} 조회 실패: {exc}", flush=True)
                continue
            fetch_status = f"cache_fallback: {exc}"
            payload["metadata"][key] = {
                **config,
                "fetchStatus": fetch_status,
                "observations": len(cached_rows),
                "firstDate": cached_rows[0]["date"],
                "lastDate": cached_rows[-1]["date"],
            }
            payload["liveSnapshotStatuses"][key] = fetch_status
            continue

        confirmed, snapshot = _prepare_naver_crypto_direction_series(
            series,
            config,
            fetch_status,
            cached_snapshot=cached_snapshot,
        )
        payload["series"][key] = confirmed
        payload["metadata"][key] = {
            **config,
            "fetchStatus": fetch_status,
            "observations": len(confirmed),
            "firstDate": confirmed[0]["date"],
            "lastDate": confirmed[-1]["date"],
        }
        payload["liveSnapshots"][key] = snapshot
        payload["liveSnapshotStatuses"][key] = fetch_status

    payload["source"] = "Naver Pay Securities market-index and crypto endpoints"
    payload.setdefault("sourcePages", {})["bitcoin"] = (
        "https://stock.naver.com/market/crypto"
    )
    payload["generatedAt"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    payload["liveSnapshotsGeneratedAt"] = payload["generatedAt"]
    NAVER_MARKET_INDEX_CACHE_FILE.write_text(
        json.dumps(payload, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return {
        key: payload["liveSnapshots"][key]
        for key in NAVER_CRYPTO_DIRECTION_INDEXES
        if key in payload["liveSnapshots"]
    }


def fetch_naver_market_indexes(max_workers=5):
    cached_payload = load_naver_market_index_cache_payload()
    cached = cached_payload.get("series") or {}
    results = {}
    fetch_statuses = {}
    failures = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(fetch_naver_market_index_series, config): key
            for key, config in NAVER_MARKET_INDEXES.items()
        }
        for future in as_completed(futures):
            key = futures[future]
            config = NAVER_MARKET_INDEXES[key]
            cached_metadata = (cached_payload.get("metadata") or {}).get(key) or {}
            same_source = all(cached_metadata.get(field) == config.get(field)
                              for field in ("category", "symbol", "frequency"))
            try:
                fresh_series = future.result()
                history = {}
                if same_source:
                    # 원천의 조회 시작일이 밀려도, 같은 출처에서 이미 수집한 앞쪽 이력은 보존합니다.
                    history = {
                        point["date"]: point for point in cached.get(key, [])
                        if point["date"] < fresh_series[0]["date"]
                    }
                history.update({point["date"]: point for point in fresh_series})
                target = int(config.get("target_observations", 780))
                results[key] = [history[day] for day in sorted(history)][-target:]
                fetch_statuses[key] = "live"
                if results[key][0]["date"] < fresh_series[0]["date"]:
                    fetch_statuses[key] = "live+history_preserved"
            except Exception as exc:
                failures[key] = exc
                results[key] = (cached.get(key) or []) if same_source else []
                fetch_statuses[key] = f"cache_fallback: {exc}"

    ordered_results = {key: results[key] for key in NAVER_MARKET_INDEXES}
    live_snapshots, live_statuses = fetch_naver_market_index_latest_snapshots(
        ordered_results,
        cached_payload.get("liveSnapshots") or {},
    )
    errors = []
    for key, exc in failures.items():
        config = NAVER_MARKET_INDEXES[key]
        rows = ordered_results[key]
        snapshot = live_snapshots.get(key) or {}
        day = snapshot.get("previousCloseDate")
        # 일별 이력이 로그인 전용으로 바뀌어도, 공개 상세의 명시된 전일 종가만 증분 보강한다.
        # 장중 체결가, 등락폭 역산값, 휴장일 추정값은 확정 시계열에 넣지 않는다.
        if (config["category"] == "metals" and live_statuses.get(key) == "live"
                and day and rows and day > rows[-1]["date"]):
            point = {"date": day, "close": snapshot["previousClose"], "source": "naver_detail_lastClosePrice",
                     "open": None, "high": None, "low": None, "volume": None}
            rows = (rows + [point])[-int(config["target_observations"]):]
            ordered_results[key] = rows
            snapshot["confirmedDate"] = day
            snapshot["isProvisional"] = _snapshot_is_newer(snapshot, point) and _is_recent_live_snapshot(snapshot)
        if (len(rows) < config["min_observations"]
                or not _is_recent_market_index_cache(rows, config["max_cache_age_days"])):
            last = rows[-1]["date"] if rows else "없음"
            errors.append(f"{config['symbol']} (최근 {last}, 허용 {config['max_cache_age_days']}일, {exc})")
        elif (rows[-1].get("source") == "naver_detail_lastClosePrice" and rows[-1]["date"] == day
              and rows[-1]["close"] == snapshot["previousClose"] and live_statuses.get(key) == "live"):
            fetch_statuses[key] = f"detail_fallback: 네이버 전일 종가 {day} · 일별 조회 {exc}"
    if errors:
        raise RuntimeError("Naver 일별 조회·종가 보강·최근 캐시 사용 실패: " + "; ".join(errors))
    ordered_statuses = {key: fetch_statuses[key] for key in NAVER_MARKET_INDEXES}
    write_naver_market_index_cache(ordered_results, ordered_statuses, live_snapshots, live_statuses)
    return ordered_results, ordered_statuses


def refresh_naver_market_index_latest_cache():
    payload = load_naver_market_index_cache_payload()
    series_map = payload.get("series") or {}
    if not series_map:
        raise RuntimeError("Naver 시장지표 EOD 캐시가 없어 실시간 금리를 갱신할 수 없습니다.")

    live_snapshots, live_statuses = fetch_naver_market_index_latest_snapshots(
        series_map,
        payload.get("liveSnapshots") or {},
    )
    for key in NAVER_CRYPTO_DIRECTION_INDEXES:
        cached_snapshot = (payload.get("liveSnapshots") or {}).get(key)
        if cached_snapshot:
            live_snapshots[key] = cached_snapshot
        if key in series_map:
            live_statuses[key] = (payload.get("liveSnapshotStatuses") or {}).get(
                key, "cache_fallback"
            )
    series_map = build_rate_spread_series(series_map)
    live_snapshots, live_statuses = build_rate_spread_live_snapshots(
        series_map,
        live_snapshots,
        live_statuses,
    )
    payload["series"] = series_map
    payload.setdefault("metadata", {})
    for key, config in RATE_SPREAD_DIRECTION_INDEXES.items():
        rows = series_map.get(key) or []
        if not rows:
            continue
        payload["metadata"][key] = {
            **config,
            "fetchStatus": live_statuses.get(key, "derived"),
            "observations": len(rows),
            "firstDate": rows[0]["date"],
            "lastDate": rows[-1]["date"],
        }
    payload["liveSnapshotsGeneratedAt"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    payload["liveSnapshots"] = live_snapshots
    payload["liveSnapshotStatuses"] = live_statuses
    NAVER_MARKET_INDEX_CACHE_FILE.write_text(
        json.dumps(payload, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return live_snapshots


def fetch_configured_series(configs, fetcher, max_workers=6):
    results = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(fetcher, config): key for key, config in configs.items()}
        for future in as_completed(futures):
            key = futures[future]
            try:
                results[key] = future.result()
            except Exception as exc:
                raise RuntimeError(f"{key}: 데이터 조회에 실패했습니다.") from exc
    return {key: results[key] for key in configs}


def load_local_env_value(name):
    """환경변수 또는 저장소의 비공개 .env에서 설정값을 읽습니다."""
    value = os.environ.get(name, "").strip()
    if value:
        return value

    env_file = ROOT / ".env"
    if not env_file.exists():
        return ""
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        if key.strip() == name:
            return raw_value.strip().strip('"').strip("'")
    return ""


def _fred_date_range(lookback_days=1100, start_date=None, end_date=None):
    end_date = end_date or datetime.now(KST).date()
    start_date = start_date or (end_date - timedelta(days=lookback_days))
    return start_date, end_date


def fetch_fred_api_series(series_id, api_key, lookback_days=1100, start_date=None, end_date=None):
    """공식 FRED observations API에서 시계열을 조회합니다."""
    if len(api_key) != 32 or not api_key.isalnum() or api_key.lower() != api_key:
        raise RuntimeError("FRED_API_KEY 형식이 올바르지 않습니다(32자 영문 소문자·숫자).")

    start_date, end_date = _fred_date_range(lookback_days, start_date, end_date)
    params = urllib.parse.urlencode(
        {
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "observation_start": start_date.isoformat(),
            "observation_end": end_date.isoformat(),
            "sort_order": "asc",
        }
    )
    request = urllib.request.Request(
        f"{FRED_API_URL}?{params}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8"))

    series = []
    for observation in payload.get("observations", []):
        raw_value = observation.get("value")
        if raw_value in (None, "", "."):
            continue
        try:
            close = float(raw_value)
        except (TypeError, ValueError):
            continue
        series.append(
            {
                "date": observation["date"],
                "close": close,
                "volume": None,
            }
        )

    if len(series) < 80:
        raise RuntimeError(f"{series_id}: FRED API 관측치가 부족합니다 ({len(series)})")
    return series


def fetch_fred_graph_series(series_id, lookback_days=1100, start_date=None, end_date=None):
    """API 장애 시 FRED 그래프 공개 CSV를 보조 경로로 조회합니다."""
    start_date, end_date = _fred_date_range(lookback_days, start_date, end_date)
    params = urllib.parse.urlencode(
        {
            "id": series_id,
            "cosd": start_date.isoformat(),
            "coed": end_date.isoformat(),
        }
    )
    url = f"{FRED_GRAPH_URL}?{params}"
    curl_result = subprocess.run(
        ["curl", "-fsSL", "--max-time", "12", "-A", USER_AGENT, url],
        check=False,
        capture_output=True,
        text=True,
    )
    if curl_result.returncode == 0 and curl_result.stdout.strip():
        csv_text = curl_result.stdout
    else:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/csv"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            csv_text = response.read().decode("utf-8", errors="ignore")

    series = []
    for row in csv.DictReader(io.StringIO(csv_text)):
        raw_value = row.get(series_id) or row.get("VALUE") or row.get("value")
        if raw_value in (None, "", "."):
            continue
        try:
            close = float(raw_value)
        except ValueError:
            continue
        series.append(
            {
                "date": row.get("DATE") or row["observation_date"],
                "close": close,
                "volume": None,
            }
        )

    if len(series) < 80:
        raise RuntimeError(f"{series_id}: FRED 공개 CSV 관측치가 부족합니다 ({len(series)})")
    return series


def fetch_fred_series(series_id, lookback_days=1100, start_date=None, end_date=None):
    """정식 FRED API를 우선 사용하고 공개 CSV를 보조 경로로 사용합니다."""
    api_key = load_local_env_value("FRED_API_KEY")
    api_error = None
    if api_key:
        try:
            series = fetch_fred_api_series(
                series_id,
                api_key,
                lookback_days=lookback_days,
                start_date=start_date,
                end_date=end_date,
            )
            FRED_FETCH_STATUS[series_id] = {
                "source": "fred_api",
                "status": "ok",
                "warning": None,
            }
            print(f"FRED 정식 API 사용: {series_id} ({series[-1]['date']})")
            return series
        except Exception as exc:
            api_error = str(exc).replace(api_key, "***")
            print(f"FRED 정식 API 조회 실패: {series_id} ({api_error}). 공개 CSV를 시도합니다.")

    try:
        series = fetch_fred_graph_series(
            series_id,
            lookback_days=lookback_days,
            start_date=start_date,
            end_date=end_date,
        )
        source_note = "API 키 미설정" if not api_key else f"API 실패: {api_error}"
        FRED_FETCH_STATUS[series_id] = {
            "source": "fred_csv",
            "status": "ok" if not api_key else "fallback",
            "warning": None if not api_key else source_note,
        }
        print(f"FRED 공개 CSV 사용: {series_id} ({source_note})")
        return series
    except Exception as csv_error:
        if api_error is not None:
            raise RuntimeError(
                f"{series_id}: FRED API와 공개 CSV 조회가 모두 실패했습니다 "
                f"(API: {api_error}; CSV: {csv_error})"
            ) from csv_error
        raise


def load_local_fred_series(column):
    market_data_file = ROOT / "data" / "raw" / "market_data.csv"
    if not market_data_file.exists():
        raise RuntimeError(f"{market_data_file.relative_to(ROOT)} 파일이 없어 FRED fallback을 사용할 수 없습니다.")

    series = []
    with market_data_file.open(encoding="utf-8") as file:
        for row in csv.DictReader(file):
            raw_value = row.get(column)
            if raw_value in (None, "", "."):
                continue
            try:
                close = float(raw_value)
            except ValueError:
                continue
            series.append({"date": row["date"], "close": close, "volume": None})

    if len(series) < 80:
        raise RuntimeError(f"{column}: not enough local FRED observations ({len(series)})")
    return series


def load_history_fred_series(config):
    if not HISTORY_CACHE_FILE.exists():
        raise RuntimeError(
            f"{HISTORY_CACHE_FILE.relative_to(ROOT)} 파일이 없어 장기 FRED fallback을 사용할 수 없습니다."
        )
    payload = json.loads(HISTORY_CACHE_FILE.read_text(encoding="utf-8"))
    series_key = next(
        (
            key
            for key, item in FRED_SERIES.items()
            if item["series_id"] == config["series_id"]
        ),
        None,
    )
    points = (payload.get("fred") or {}).get(series_key, [])
    series = []
    for point in points:
        try:
            series.append(
                {
                    "date": str(point["date"]),
                    "close": float(point["close"]),
                    "volume": None,
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    series.sort(key=lambda point: point["date"])
    if len(series) < 80:
        raise RuntimeError(f"{config['series_id']}: not enough history cache observations ({len(series)})")
    return series


def load_cached_fred_series(config):
    candidates = []
    errors = []
    for source, loader in [
        ("data/raw/market_data.csv", lambda: load_local_fred_series(config["local_column"])),
        ("data/market-history-cache.json", lambda: load_history_fred_series(config)),
    ]:
        try:
            candidates.append((loader(), source))
        except Exception as exc:
            errors.append(f"{source}: {exc}")
    if not candidates:
        raise RuntimeError("; ".join(errors))
    return max(candidates, key=lambda item: item[0][-1]["date"])


def fetch_fred_series_with_fallback(config, **fetch_kwargs):
    cached_series = None
    cached_source = None
    cache_error = None
    try:
        cached_series, cached_source = load_cached_fred_series(config)
    except Exception as exc:
        cache_error = exc

    direct_error = None
    for attempt in range(1, FRED_FETCH_ATTEMPTS + 1):
        try:
            return fetch_fred_series(config["series_id"], **fetch_kwargs)
        except Exception as exc:
            direct_error = exc
            if attempt < FRED_FETCH_ATTEMPTS:
                delay_seconds = 2 ** (attempt - 1)
                print(
                    f"FRED 조회 재시도 대기: {config['series_id']} "
                    f"({attempt}/{FRED_FETCH_ATTEMPTS}, {delay_seconds}초)"
                )
                time.sleep(delay_seconds)

    if cached_series is not None:
        warning = f"직접 조회 실패: {direct_error}"
        FRED_FETCH_STATUS[config["series_id"]] = {
            "source": "fred_cache",
            "status": "cached",
            "warning": warning,
        }
        print(
            f"FRED 직접 조회 실패: {config['series_id']} ({direct_error}). "
            f"{cached_source}의 저장값({cached_series[-1]['date']})을 사용합니다."
        )
        return cached_series
    if cache_error is not None:
        raise RuntimeError(
            f"FRED 직접 조회와 저장값 fallback이 모두 실패했습니다: "
            f"{config['series_id']} / {config['local_column']} ({cache_error})"
        ) from direct_error
    raise RuntimeError(f"FRED 조회에 실패했습니다: {config['series_id']}") from direct_error


def closes(series):
    return [point["close"] for point in series]


def pct_change(values, periods):
    if len(values) <= periods or values[-periods - 1] == 0:
        return 0.0
    return values[-1] / values[-periods - 1] - 1


def pct_change_at(values, periods, end_index):
    start_index = end_index - periods
    if start_index < 0 or values[start_index] == 0:
        return None
    return values[end_index] / values[start_index] - 1


def percentile_rank(sample, value):
    clean = [item for item in sample if item is not None and math.isfinite(item)]
    if not clean:
        return 50.0
    count = sum(1 for item in clean if item <= value)
    return 100 * count / len(clean)


def z_score(sample, value):
    clean = [item for item in sample if item is not None and math.isfinite(item)]
    if len(clean) < 2:
        return 0.0

    mean = statistics.fmean(clean)
    stdev = statistics.pstdev(clean)
    if stdev == 0:
        return 0.0
    return (value - mean) / stdev


def robust_z_score(sample, value):
    clean = sorted(item for item in sample if item is not None and math.isfinite(item))
    if len(clean) < 3:
        return 0.0

    median = statistics.median(clean)
    absolute_deviations = [abs(item - median) for item in clean]
    mad = statistics.median(absolute_deviations)
    if mad == 0:
        return 0.0
    return 0.6745 * (value - median) / mad


def z_score_to_percentile(z_value):
    return clamp(50 * (1 + math.erf(z_value / math.sqrt(2))))


def hybrid_standard_score(sample, value):
    percentile_score = percentile_rank(sample, value)
    z_percentile_score = z_score_to_percentile(z_score(sample, value))
    robust_z_percentile_score = z_score_to_percentile(robust_z_score(sample, value))
    return round_score(percentile_score * 0.4 + z_percentile_score * 0.3 + robust_z_percentile_score * 0.3)


def rolling_drawdowns(values, window=252):
    drawdowns = []
    for index, value in enumerate(values):
        start = max(0, index - window + 1)
        high = max(values[start : index + 1])
        drawdowns.append(0.0 if high == 0 else (1 - value / high) * 100)
    return drawdowns


def rolling_realized_vol(values, window=20):
    vols = []
    for index in range(len(values)):
        if index < window:
            vols.append(None)
            continue
        returns = []
        for point in range(index - window + 1, index + 1):
            previous = values[point - 1]
            if previous:
                returns.append(values[point] / previous - 1)
        vols.append(statistics.pstdev(returns) * math.sqrt(252) * 100 if len(returns) >= 2 else None)
    return vols


def rolling_positive_changes(values, periods=20):
    changes = []
    for index in range(len(values)):
        change = pct_change_at(values, periods, index)
        changes.append(max(0.0, change * 100) if change is not None else None)
    return changes


def rolling_negative_changes(values, periods=20):
    changes = []
    for index in range(len(values)):
        change = pct_change_at(values, periods, index)
        changes.append(max(0.0, -change * 100) if change is not None else None)
    return changes


def rolling_negative_point_changes(values, periods=20):
    changes = []
    for index, value in enumerate(values):
        if index < periods:
            changes.append(None)
            continue
        changes.append(max(0.0, values[index - periods] - value))
    return changes


def rolling_positive_point_changes(values, periods=20):
    changes = []
    for index, value in enumerate(values):
        if index < periods:
            changes.append(None)
            continue
        changes.append(max(0.0, value - values[index - periods]))
    return changes


def value_at(values, offset=0):
    index = len(values) - 1 - offset
    return values[max(0, index)]


def score_from_metrics(metrics):
    return round_score(sum(value * weight for value, weight in metrics))


def trend_from_scores(current, prior):
    if current - prior > 3:
        return "up"
    if prior - current > 3:
        return "down"
    return "flat"


def equity_stress_score(series):
    values = closes(series)
    drawdowns = rolling_drawdowns(values)
    vols = rolling_realized_vol(values)
    negative_changes = rolling_negative_changes(values)

    drawdown_score = hybrid_standard_score(drawdowns[-252:], drawdowns[-1])
    vol_score = hybrid_standard_score([value for value in vols[-252:] if value is not None], vols[-1])
    momentum_score = hybrid_standard_score([value for value in negative_changes[-252:] if value is not None], negative_changes[-1])
    score = score_from_metrics([(drawdown_score, 0.4), (vol_score, 0.35), (momentum_score, 0.25)])

    prior_offset = min(20, len(values) - 2)
    prior_score = score_from_metrics(
        [
            (hybrid_standard_score(drawdowns[-252:], value_at(drawdowns, prior_offset)), 0.4),
            (hybrid_standard_score([value for value in vols[-252:] if value is not None], value_at(vols, prior_offset)), 0.35),
            (
                hybrid_standard_score(
                    [value for value in negative_changes[-252:] if value is not None],
                    value_at(negative_changes, prior_offset),
                ),
                0.25,
            ),
        ]
    )

    return {
        "score": score,
        "trend": trend_from_scores(score, prior_score),
        "metrics": {
            "last": values[-1],
            "drawdownPct": round(drawdowns[-1], 2),
            "return20dPct": round(pct_change(values, 20) * 100, 2),
            "realizedVol20dPct": round(vols[-1], 2),
        },
    }


def equity_stress_score_at(series, end_index):
    if end_index < 60:
        return None

    values = closes(series[: end_index + 1])
    drawdowns = rolling_drawdowns(values)
    vols = rolling_realized_vol(values)
    negative_changes = rolling_negative_changes(values)

    if vols[-1] is None or negative_changes[-1] is None:
        return None

    return score_from_metrics(
        [
            (hybrid_standard_score(drawdowns[-252:], drawdowns[-1]), 0.4),
            (hybrid_standard_score([value for value in vols[-252:] if value is not None], vols[-1]), 0.35),
            (
                hybrid_standard_score(
                    [value for value in negative_changes[-252:] if value is not None],
                    negative_changes[-1],
                ),
                0.25,
            ),
        ]
    )


def equity_stress_score_from_components(drawdowns, vols, negative_changes, end_index):
    if end_index < 60 or vols[end_index] is None or negative_changes[end_index] is None:
        return None

    start_index = max(0, end_index - 251)
    return score_from_metrics(
        [
            (hybrid_standard_score(drawdowns[start_index : end_index + 1], drawdowns[end_index]), 0.4),
            (
                hybrid_standard_score(
                    [value for value in vols[start_index : end_index + 1] if value is not None],
                    vols[end_index],
                ),
                0.35,
            ),
            (
                hybrid_standard_score(
                    [value for value in negative_changes[start_index : end_index + 1] if value is not None],
                    negative_changes[end_index],
                ),
                0.25,
            ),
        ]
    )


def equity_stress_component_points(series):
    values = closes(series)
    drawdowns = rolling_drawdowns(values)
    vols = rolling_realized_vol(values)
    negative_changes = rolling_negative_changes(values)
    points = []
    for index, point in enumerate(series):
        score = equity_stress_score_from_components(drawdowns, vols, negative_changes, index)
        if score is not None:
            points.append({"date": point["date"], "value": score})
    return points


def level_and_change_score(series, change_periods=20):
    values = closes(series)
    positive_changes = rolling_positive_changes(values, change_periods)
    level_score = hybrid_standard_score(values[-504:], values[-1])
    change_score = hybrid_standard_score([value for value in positive_changes[-252:] if value is not None], positive_changes[-1])
    score = score_from_metrics([(level_score, 0.55), (change_score, 0.45)])

    prior_offset = min(change_periods, len(values) - 2)
    prior_score = score_from_metrics(
        [
            (hybrid_standard_score(values[-504:], value_at(values, prior_offset)), 0.55),
            (
                hybrid_standard_score(
                    [value for value in positive_changes[-252:] if value is not None],
                    value_at(positive_changes, prior_offset),
                ),
                0.45,
            ),
        ]
    )

    return {
        "score": score,
        "trend": trend_from_scores(score, prior_score),
        "metrics": {
            "last": values[-1],
            "return20dPct": round(pct_change(values, change_periods) * 100, 2),
            "levelPercentile": round(level_score, 1),
        },
    }


def level_and_change_score_at(series, end_index, change_periods=20):
    if end_index < 60:
        return None

    values = closes(series[: end_index + 1])
    positive_changes = rolling_positive_changes(values, change_periods)
    if positive_changes[-1] is None:
        return None

    return score_from_metrics(
        [
            (hybrid_standard_score(values[-504:], values[-1]), 0.55),
            (
                hybrid_standard_score(
                    [value for value in positive_changes[-252:] if value is not None],
                    positive_changes[-1],
                ),
                0.45,
            ),
        ]
    )


def level_and_change_component_points(series, change_periods=20):
    values = closes(series)
    positive_changes = rolling_positive_changes(values, change_periods)
    points = []
    for index, point in enumerate(series):
        if index < 60 or positive_changes[index] is None:
            continue
        level_start = max(0, index - 503)
        change_start = max(0, index - 251)
        score = score_from_metrics(
            [
                (
                    hybrid_standard_score(values[level_start : index + 1], values[index]),
                    0.55,
                ),
                (
                    hybrid_standard_score(
                        [
                            value
                            for value in positive_changes[change_start : index + 1]
                            if value is not None
                        ],
                        positive_changes[index],
                    ),
                    0.45,
                ),
            ]
        )
        points.append({"date": point["date"], "value": score})
    return points


def level_and_point_change_score(series, change_periods=20, direction="up"):
    values = closes(series)
    if direction not in ("up", "down"):
        raise ValueError(f"지원하지 않는 direction입니다: {direction}")

    risk_levels = values if direction == "up" else [-value for value in values]
    point_changes = (
        rolling_positive_point_changes(values, change_periods)
        if direction == "up"
        else rolling_negative_point_changes(values, change_periods)
    )
    level_score = hybrid_standard_score(risk_levels[-504:], risk_levels[-1])
    change_score = hybrid_standard_score([value for value in point_changes[-252:] if value is not None], point_changes[-1])
    score = score_from_metrics([(level_score, 0.55), (change_score, 0.45)])

    prior_offset = min(change_periods, len(values) - 2)
    prior_score = score_from_metrics(
        [
            (hybrid_standard_score(risk_levels[-504:], value_at(risk_levels, prior_offset)), 0.55),
            (
                hybrid_standard_score(
                    [value for value in point_changes[-252:] if value is not None],
                    value_at(point_changes, prior_offset),
                ),
                0.45,
            ),
        ]
    )

    point_change = values[-1] - values[-change_periods - 1] if len(values) > change_periods else 0.0
    return {
        "score": score,
        "trend": trend_from_scores(score, prior_score),
        "metrics": {
            "last": values[-1],
            "changePoints": round(point_change, 3),
            "riskLevelPercentile": round(level_score, 1),
            "changePeriods": change_periods,
        },
    }


def level_and_point_change_score_at(series, end_index, change_periods=20, direction="up"):
    if end_index < max(60, change_periods):
        return None

    values = closes(series[: end_index + 1])
    if direction not in ("up", "down"):
        raise ValueError(f"지원하지 않는 direction입니다: {direction}")

    risk_levels = values if direction == "up" else [-value for value in values]
    point_changes = (
        rolling_positive_point_changes(values, change_periods)
        if direction == "up"
        else rolling_negative_point_changes(values, change_periods)
    )
    if point_changes[-1] is None:
        return None

    return score_from_metrics(
        [
            (hybrid_standard_score(risk_levels[-504:], risk_levels[-1]), 0.55),
            (
                hybrid_standard_score(
                    [value for value in point_changes[-252:] if value is not None],
                    point_changes[-1],
                ),
                0.45,
            ),
        ]
    )


def level_and_point_change_component_points(series, change_periods=20, direction="up"):
    if direction not in ("up", "down"):
        raise ValueError(f"지원하지 않는 direction입니다: {direction}")

    values = closes(series)
    risk_levels = values if direction == "up" else [-value for value in values]
    point_changes = (
        rolling_positive_point_changes(values, change_periods)
        if direction == "up"
        else rolling_negative_point_changes(values, change_periods)
    )
    points = []
    for index, point in enumerate(series):
        if index < max(60, change_periods) or point_changes[index] is None:
            continue
        level_start = max(0, index - 503)
        change_start = max(0, index - 251)
        score = score_from_metrics(
            [
                (
                    hybrid_standard_score(
                        risk_levels[level_start : index + 1], risk_levels[index]
                    ),
                    0.55,
                ),
                (
                    hybrid_standard_score(
                        [
                            value
                            for value in point_changes[change_start : index + 1]
                            if value is not None
                        ],
                        point_changes[index],
                    ),
                    0.45,
                ),
            ]
        )
        points.append({"date": point["date"], "value": score})
    return points


def change_pressure_component_points(
    series, change_periods=20, direction="up", point_change=False
):
    if direction not in ("up", "down"):
        raise ValueError(f"지원하지 않는 direction입니다: {direction}")

    values = closes(series)
    if point_change:
        changes = (
            rolling_positive_point_changes(values, change_periods)
            if direction == "up"
            else rolling_negative_point_changes(values, change_periods)
        )
    else:
        changes = (
            rolling_positive_changes(values, change_periods)
            if direction == "up"
            else rolling_negative_changes(values, change_periods)
        )

    points = []
    for index, point in enumerate(series):
        if index < max(60, change_periods) or changes[index] is None:
            continue
        start = max(0, index - 251)
        sample = [value for value in changes[start : index + 1] if value is not None]
        score = 0.0 if changes[index] <= 0 else hybrid_standard_score(sample, changes[index])
        points.append(
            {
                "date": point["date"],
                "value": score,
            }
        )
    return points


def make_ratio_series(numerator_series, denominator_series):
    numerator_by_date = {point["date"]: point["close"] for point in numerator_series}
    denominator_by_date = {point["date"]: point["close"] for point in denominator_series}
    dates = sorted(set(numerator_by_date).intersection(denominator_by_date))
    return [
        {
            "date": date,
            "close": numerator_by_date[date] / denominator_by_date[date],
            "volume": None,
        }
        for date in dates
        if denominator_by_date[date] != 0
    ]


def make_product_series(first_series, second_series):
    first_by_date = {point["date"]: point["close"] for point in first_series}
    second_by_date = {point["date"]: point["close"] for point in second_series}
    dates = sorted(set(first_by_date).union(second_by_date))
    first_value = None
    second_value = None
    products = []
    for date in dates:
        first_value = first_by_date.get(date, first_value)
        second_value = second_by_date.get(date, second_value)
        if first_value is None or second_value is None:
            continue
        products.append(
            {
                "date": date,
                "close": first_value * second_value,
                "volume": None,
            }
        )
    return products


def make_difference_series(first_series, second_series):
    first_by_date = {point["date"]: point["close"] for point in first_series}
    second_by_date = {point["date"]: point["close"] for point in second_series}
    dates = sorted(set(first_by_date).union(second_by_date))
    first_value = None
    second_value = None
    differences = []
    for date in dates:
        first_value = first_by_date.get(date, first_value)
        second_value = second_by_date.get(date, second_value)
        if first_value is None or second_value is None:
            continue
        differences.append(
            {
                "date": date,
                "close": first_value - second_value,
                "volume": None,
            }
        )
    return differences


def close_asof(series, date):
    for point in reversed(series):
        if point["date"] <= date:
            return point["close"]
    return None


def pearson_correlation(first_values, second_values):
    if len(first_values) != len(second_values) or len(first_values) < 2:
        return None

    first_mean = statistics.fmean(first_values)
    second_mean = statistics.fmean(second_values)
    first_centered = [value - first_mean for value in first_values]
    second_centered = [value - second_mean for value in second_values]
    denominator = math.sqrt(
        sum(value**2 for value in first_centered) * sum(value**2 for value in second_centered)
    )
    if denominator == 0:
        return None
    return sum(first * second for first, second in zip(first_centered, second_centered)) / denominator


def compare_series_quality(reference_series, candidate_series, limit=252):
    reference_by_date = {point["date"]: point["close"] for point in reference_series}
    candidate_by_date = {point["date"]: point["close"] for point in candidate_series}
    dates = sorted(set(reference_by_date).intersection(candidate_by_date))[-limit:]
    if not dates:
        return {"overlapCount": 0}

    differences = [candidate_by_date[date] - reference_by_date[date] for date in dates]
    absolute_differences = [abs(value) for value in differences]
    reference_values = [reference_by_date[date] for date in dates]
    candidate_values = [candidate_by_date[date] for date in dates]
    reference_changes = [current - prior for prior, current in zip(reference_values, reference_values[1:])]
    candidate_changes = [current - prior for prior, current in zip(candidate_values, candidate_values[1:])]
    level_correlation = pearson_correlation(reference_values, candidate_values)
    change_correlation = pearson_correlation(reference_changes, candidate_changes)
    return {
        "overlapCount": len(dates),
        "firstDate": dates[0],
        "lastDate": dates[-1],
        "levelCorrelation": round(level_correlation, 4) if level_correlation is not None else None,
        "dailyChangeCorrelation": round(change_correlation, 4) if change_correlation is not None else None,
        "meanDifferenceBp": round(statistics.fmean(differences) * 100, 3),
        "meanAbsoluteDifferenceBp": round(statistics.fmean(absolute_differences) * 100, 3),
        "maxAbsoluteDifferenceBp": round(max(absolute_differences) * 100, 3),
        "referenceLast": round(reference_by_date[dates[-1]], 4),
        "candidateLast": round(candidate_by_date[dates[-1]], 4),
    }


def rolling_average(values, window):
    averages = []
    for index, _ in enumerate(values):
        start = max(0, index - window + 1)
        sample = values[start : index + 1]
        averages.append(statistics.fmean(sample) if sample else None)
    return averages


VOLUME_KEYS = ("samsung", "hynix", "hanmi", "kodex200", "kodex_leverage")


def volume_pressure_score(series, same_hour_average=None):
    volumes = [point["volume"] for point in series if point.get("volume") is not None]
    averages = rolling_average(volumes, 60)
    # 오늘의 괴리율만 동시간대 기준으로 대체하고 일별 분포와 원거래량은 보존한다.
    if same_hour_average is not None:
        averages[-1] = same_hour_average
    pressure = []
    for volume, average in zip(volumes, averages):
        if average is None or average <= 0:
            pressure.append(None)
        else:
            pressure.append(abs(volume / average - 1) * 100)

    score = hybrid_standard_score([value for value in pressure[-252:] if value is not None], pressure[-1])
    prior_offset = min(20, len(pressure) - 2)
    prior_score = hybrid_standard_score(
        [value for value in pressure[-252:] if value is not None],
        value_at(pressure, prior_offset),
    )
    return {
        "score": score,
        "trend": trend_from_scores(score, prior_score),
        "metrics": {
            "lastVolume": volumes[-1],
            "volumeVs60dAvgPct": round((volumes[-1] / averages[-1] - 1) * 100, 2),
        },
    }


def volume_pressure_score_at(series, end_index):
    if end_index < 60:
        return None
    volumes = [point["volume"] for point in series[: end_index + 1] if point.get("volume") is not None]
    averages = rolling_average(volumes, 60)
    pressure = [
        abs(volume / average - 1) * 100 if average is not None and average > 0 else None
        for volume, average in zip(volumes, averages)
    ]
    if pressure[-1] is None:
        return None
    return hybrid_standard_score([value for value in pressure[-252:] if value is not None], pressure[-1])


def basket_volume_pressure_score(naver_map, keys, references=None):
    scored = [volume_pressure_score(naver_map[key], (references or {}).get(key)) for key in keys]
    score = round_score(sum(item["score"] for item in scored) / len(scored))
    prior_proxy = round_score(
        sum(item["score"] - (4 if item["trend"] == "down" else -4 if item["trend"] == "up" else 0) for item in scored)
        / len(scored)
    )
    return {
        "score": score,
        "trend": trend_from_scores(score, prior_proxy),
        "metrics": {
            "maxVolumeVs60dAvgPct": max(item["metrics"]["volumeVs60dAvgPct"] for item in scored),
            "avgVolumeVs60dAvgPct": round(statistics.fmean(item["metrics"]["volumeVs60dAvgPct"] for item in scored), 2),
        },
    }


def current_volume_pressure(naver_map, context, previous_close):
    if not context or context["basis"] == "sameHour":
        result = basket_volume_pressure_score(naver_map, VOLUME_KEYS, (context or {}).get("averages"))
        metrics = result["metrics"]
        basis = (f"{context['hour']}시 누적량 · 동시간대 {context['sampleCount']}일" if context else "60일")
        result["detail"] = (
            f"주요 반도체·KODEX ETF 거래량의 {basis} 평균 대비 평균 괴리 "
            f"{fmt_pct(metrics['avgVolumeVs60dAvgPct'])}, 최대 괴리 {fmt_pct(metrics['maxVolumeVs60dAvgPct'])}"
        )
        return result

    if previous_close:
        score = previous_close["indicators"]["trading_activity_heat"]["value"]
        basis = "게시 마감 점수 유지"
    else:
        daily = {key: [p for p in naver_map[key] if p["date"] < context["date"]] for key in VOLUME_KEYS}
        score = basket_volume_pressure_score(daily, VOLUME_KEYS)["score"]
        basis = "직전 일봉 재계산"
    return {"score": score, "trend": trend_from_scores(score, score),
            "detail": f"동시간대 거래량 비교 보류 · {context['referenceDate']} {basis}"}


def basket_volume_timeseries(naver_map, keys, limit=120, step=1):
    indexes = {key: index_by_date(naver_map[key]) for key in keys}
    points = []
    for date in sampled_recent(common_dates(naver_map, keys), limit, step):
        scores = [volume_pressure_score_at(naver_map[key], indexes[key][date]) for key in keys]
        if any(score is None for score in scores):
            continue
        points.append({"date": date, "value": round_score(sum(scores) / len(scores))})
    return points


def foreign_ownership_pressure_score(naver_map, keys):
    scored = []
    details = []
    for key in keys:
        series = naver_map[key]
        ownership = [point["foreignOwnership"] for point in series if point.get("foreignOwnership") is not None]
        drops = rolling_negative_point_changes(ownership, 20)
        score = hybrid_standard_score([value for value in drops[-252:] if value is not None], drops[-1])
        prior_offset = min(20, len(drops) - 2)
        prior_score = hybrid_standard_score([value for value in drops[-252:] if value is not None], value_at(drops, prior_offset))
        scored.append({"score": score, "trend": trend_from_scores(score, prior_score)})
        details.append(
            {
                "key": key,
                "last": ownership[-1],
                "change20d": round(ownership[-1] - ownership[-21], 2) if len(ownership) > 21 else 0,
            }
        )

    score = round_score(sum(item["score"] for item in scored) / len(scored))
    prior_proxy = round_score(
        sum(item["score"] - (4 if item["trend"] == "down" else -4 if item["trend"] == "up" else 0) for item in scored)
        / len(scored)
    )
    return {
        "score": score,
        "trend": trend_from_scores(score, prior_proxy),
        "metrics": {
            "details": details,
            "max20dDropPctp": abs(min(item["change20d"] for item in details)),
        },
    }


def foreign_ownership_pressure_score_at(naver_map, keys, date):
    indexes = {key: index_by_date(naver_map[key]) for key in keys}
    scores = []
    for key in keys:
        index = indexes[key][date]
        if index < 60:
            return None
        ownership = [
            point["foreignOwnership"]
            for point in naver_map[key][: index + 1]
            if point.get("foreignOwnership") is not None
        ]
        drops = rolling_negative_point_changes(ownership, 20)
        if drops[-1] is None:
            return None
        scores.append(hybrid_standard_score([value for value in drops[-252:] if value is not None], drops[-1]))
    return round_score(sum(scores) / len(scores))


def foreign_ownership_timeseries(naver_map, keys, limit=120, step=1):
    points = []
    for date in sampled_recent(common_dates(naver_map, keys), limit, step):
        score = foreign_ownership_pressure_score_at(naver_map, keys, date)
        if score is None:
            continue
        points.append({"date": date, "value": score})
    return points


def semiconductor_global_score(series_map):
    asset_keys = ("sox", "nvda", "tsm", "avgo", "amd", "mu", "asml")
    scored_assets = [equity_stress_score(series_map[key]) for key in asset_keys]
    score = round_score(sum(item["score"] for item in scored_assets) / len(scored_assets))
    prior_proxy = round_score(
        sum(item["score"] - (4 if item["trend"] == "down" else -4 if item["trend"] == "up" else 0) for item in scored_assets)
        / len(scored_assets)
    )
    sox_values = closes(series_map["sox"])

    return {
        "score": score,
        "trend": trend_from_scores(score, prior_proxy),
        "metrics": {
            "soxLast": sox_values[-1],
            "soxReturn20dPct": round(pct_change(sox_values, 20) * 100, 2),
            "nvdaScore": scored_assets[1]["score"],
            "tsmScore": scored_assets[2]["score"],
            "basketSize": len(asset_keys),
        },
    }


def single_name_semiconductor_leverage_points(series_map):
    keys = ("samsung", "hynix")
    all_keys = ("kospi", *keys)
    indexes = {key: index_by_date(series_map[key]) for key in all_keys}
    values = {key: closes(series_map[key]) for key in all_keys}
    vols = {key: rolling_realized_vol(values[key]) for key in all_keys}
    stress_components = {
        key: {
            "drawdowns": rolling_drawdowns(values[key]),
            "negative_changes": rolling_negative_changes(values[key]),
        }
        for key in keys
    }
    ratio_history = {key: [] for key in keys}
    points = []

    for date in common_dates(series_map, all_keys):
        kospi_index = indexes["kospi"][date]
        stock_indexes = {key: indexes[key][date] for key in keys}
        if min([kospi_index, *stock_indexes.values()]) < 60:
            continue

        stock_scores = [
            equity_stress_score_from_components(
                stress_components[key]["drawdowns"],
                vols[key],
                stress_components[key]["negative_changes"],
                stock_indexes[key],
            )
            for key in keys
        ]
        if any(score is None for score in stock_scores):
            continue

        current_ratios = {}
        ratio_scores = []
        for key in keys:
            stock_vol = vols[key][stock_indexes[key]]
            kospi_vol = vols["kospi"][kospi_index]
            if stock_vol is None or kospi_vol is None or kospi_vol <= 0:
                continue
            ratio = stock_vol / kospi_vol
            ratio_history[key].append(ratio)
            current_ratios[key] = ratio
            ratio_scores.append(hybrid_standard_score(ratio_history[key][-252:], ratio))

        if len(ratio_scores) != len(keys):
            continue

        points.append(
            {
                "date": date,
                "value": score_from_metrics(
                    [
                        (statistics.fmean(stock_scores), 0.45),
                        (max(stock_scores), 0.25),
                        (statistics.fmean(ratio_scores), 0.3),
                    ]
                ),
                "metrics": {
                    "samsungLast": values["samsung"][stock_indexes["samsung"]],
                    "hynixLast": values["hynix"][stock_indexes["hynix"]],
                    "samsungReturn20dPct": round(
                        (pct_change_at(values["samsung"], 20, stock_indexes["samsung"]) or 0) * 100,
                        2,
                    ),
                    "hynixReturn20dPct": round(
                        (pct_change_at(values["hynix"], 20, stock_indexes["hynix"]) or 0) * 100,
                        2,
                    ),
                    "samsungVolRatioToKospi": round(current_ratios["samsung"], 2),
                    "hynixVolRatioToKospi": round(current_ratios["hynix"], 2),
                    "samsungStressScore": stock_scores[0],
                    "hynixStressScore": stock_scores[1],
                },
            }
        )

    return points


def single_name_semiconductor_leverage_timeseries(series_map, limit=120, step=1):
    sampled_dates = set(sampled_recent(common_dates(series_map, ("kospi", "samsung", "hynix")), limit, step))
    return [
        {"date": point["date"], "value": point["value"]}
        for point in single_name_semiconductor_leverage_points(series_map)
        if point["date"] in sampled_dates
    ]


def single_name_semiconductor_leverage_score(series_map):
    points = single_name_semiconductor_leverage_points(series_map)
    if not points:
        raise RuntimeError("삼성전자·SK하이닉스 단일종목 레버리지 점수를 계산할 공통 날짜가 없습니다.")

    latest = points[-1]
    prior = points[max(0, len(points) - 21)]

    return {
        "score": latest["value"],
        "trend": trend_from_scores(latest["value"], prior["value"]),
        "metrics": latest["metrics"],
    }


def bigtech_ai_demand_pressure_points(series_map):
    demand_keys = ("aapl", "msft", "googl", "meta", "amzn")
    memory_keys = ("samsung", "hynix", "mu")
    all_keys = (*demand_keys, *memory_keys)
    indexes = {key: index_by_date(series_map[key]) for key in all_keys}
    values = {key: closes(series_map[key]) for key in all_keys}
    vols = {key: rolling_realized_vol(values[key]) for key in demand_keys}
    stress_components = {
        key: {
            "drawdowns": rolling_drawdowns(values[key]),
            "negative_changes": rolling_negative_changes(values[key]),
        }
        for key in demand_keys
    }
    gap_history = []
    points = []

    for date in common_dates(series_map, all_keys):
        demand_indexes = {key: indexes[key][date] for key in demand_keys}
        memory_indexes = {key: indexes[key][date] for key in memory_keys}
        if min([*demand_indexes.values(), *memory_indexes.values()]) < 60:
            continue

        demand_scores = [
            equity_stress_score_from_components(
                stress_components[key]["drawdowns"],
                vols[key],
                stress_components[key]["negative_changes"],
                demand_indexes[key],
            )
            for key in demand_keys
        ]
        if any(score is None for score in demand_scores):
            continue

        demand_returns = [
            (pct_change_at(values[key], 20, demand_indexes[key]) or 0) * 100
            for key in demand_keys
        ]
        memory_returns = [
            (pct_change_at(values[key], 20, memory_indexes[key]) or 0) * 100
            for key in memory_keys
        ]
        demand_return = statistics.fmean(demand_returns)
        memory_return = statistics.fmean(memory_returns)
        cost_pressure_gap = memory_return - demand_return
        positive_gap = max(0.0, cost_pressure_gap)
        gap_history.append(positive_gap)
        gap_score = hybrid_standard_score(gap_history[-252:], positive_gap)

        points.append(
            {
                "date": date,
                "value": score_from_metrics(
                    [
                        (statistics.fmean(demand_scores), 0.45),
                        (demand_scores[0], 0.25),
                        (gap_score, 0.3),
                    ]
                ),
                "metrics": {
                    "appleLast": values["aapl"][demand_indexes["aapl"]],
                    "appleReturn20dPct": round(demand_returns[0], 2),
                    "bigtechReturn20dPct": round(demand_return, 2),
                    "memorySupplierReturn20dPct": round(memory_return, 2),
                    "costPressureGapPct": round(cost_pressure_gap, 2),
                    "appleStressScore": demand_scores[0],
                    "gapScore": gap_score,
                },
            }
        )

    return points


def bigtech_ai_demand_pressure_timeseries(series_map, limit=120, step=1):
    sampled_dates = set(
        sampled_recent(
            common_dates(series_map, ("aapl", "msft", "googl", "meta", "amzn", "samsung", "hynix", "mu")),
            limit,
            step,
        )
    )
    return [
        {"date": point["date"], "value": point["value"]}
        for point in bigtech_ai_demand_pressure_points(series_map)
        if point["date"] in sampled_dates
    ]


def bigtech_ai_demand_pressure_score(series_map):
    points = bigtech_ai_demand_pressure_points(series_map)
    if not points:
        raise RuntimeError("빅테크 AI 수요 우려 점수를 계산할 공통 날짜가 없습니다.")

    latest = points[-1]
    prior = points[max(0, len(points) - 21)]
    return {
        "score": latest["value"],
        "trend": trend_from_scores(latest["value"], prior["value"]),
        "metrics": latest["metrics"],
    }


def _component_score_points(series, score_at_fn):
    points = []
    for index, point in enumerate(series):
        score = score_at_fn(series, index)
        if score is None:
            continue
        points.append({"date": point["date"], "value": score})
    return points


def _asof_score(points, date):
    latest = None
    for point in points:
        if point["date"] <= date:
            latest = point["value"]
        else:
            break
    return latest


def _weighted_asof_score_points(component_points, limit=120, step=1):
    dates = sorted({point["date"] for config in component_points.values() for point in config["points"]})
    points = []
    for date in sampled_recent(dates, limit, step):
        weighted_sum = 0.0
        total_weight = 0.0
        for config in component_points.values():
            score = _asof_score(config["points"], date)
            if score is None:
                total_weight = 0.0
                break
            weighted_sum += score * config["weight"]
            total_weight += config["weight"]
        if total_weight <= 0:
            continue
        points.append({"date": date, "value": round_score(weighted_sum / total_weight)})
    return points


def _latest_composite_score(points, error_message, prior_observations=20):
    if not points:
        raise RuntimeError(error_message)
    latest = points[-1]
    prior = points[max(0, len(points) - prior_observations - 1)]
    return latest, trend_from_scores(latest["value"], prior["value"])


def shipping_cost_pressure_component_points(market_index_map, limit=120, step=1):
    cost_components = {
        "scfi": {
            "weight": 0.65,
            "points": level_and_change_component_points(
                market_index_map["scfi"], change_periods=4
            ),
        },
        "bdti": {
            "weight": 0.35,
            "points": level_and_change_component_points(
                market_index_map["bdti"], change_periods=20
            ),
        },
    }
    cost_points = _weighted_asof_score_points(cost_components, limit=10000, step=1)
    demand_points = level_and_change_component_points(
        market_index_map["bdi"], change_periods=20
    )
    dates = sorted({point["date"] for point in [*cost_points, *demand_points]})
    points = []
    for date in sampled_recent(dates, limit, step):
        cost_score = _asof_score(cost_points, date)
        demand_score = _asof_score(demand_points, date)
        if cost_score is None or demand_score is None:
            continue
        divergence = max(0.0, cost_score - demand_score)
        points.append(
            {
                "date": date,
                "value": score_from_metrics([(cost_score, 0.3), (divergence, 0.7)]),
            }
        )
    return points


def shipping_cost_pressure_score(market_index_map):
    points = shipping_cost_pressure_component_points(market_index_map, limit=504)
    latest, trend = _latest_composite_score(points, "운임 비용-수요 괴리 점수를 계산할 데이터가 없습니다.")
    scfi = level_and_change_score(market_index_map["scfi"], change_periods=4)
    bdti = level_and_change_score(market_index_map["bdti"], change_periods=20)
    bdi = level_and_change_score(market_index_map["bdi"], change_periods=20)
    cost_score = score_from_metrics([(scfi["score"], 0.65), (bdti["score"], 0.35)])
    divergence = max(0.0, cost_score - bdi["score"])
    return {
        "score": latest["value"],
        "trend": trend,
        "metrics": {
            "scfiLast": scfi["metrics"]["last"],
            "scfiChange4ObsPct": scfi["metrics"]["return20dPct"],
            "bdtiLast": bdti["metrics"]["last"],
            "bdtiChange20ObsPct": bdti["metrics"]["return20dPct"],
            "bdiLast": bdi["metrics"]["last"],
            "bdiChange20ObsPct": bdi["metrics"]["return20dPct"],
            "costPressureScore": cost_score,
            "bdiDemandScore": bdi["score"],
            "costDemandDivergence": round_score(divergence),
        },
    }


def china_demand_fx_component_points(market_index_map, limit=120, step=1):
    component_points = {
        "usdcny": {
            "weight": 0.55,
            "points": level_and_change_component_points(
                market_index_map["usdcny"], change_periods=20
            ),
        },
        "iron_ore": {
            "weight": 0.45,
            "points": equity_stress_component_points(market_index_map["iron_ore"]),
        },
    }
    return _weighted_asof_score_points(component_points, limit=limit, step=step)


def china_demand_fx_score(market_index_map):
    points = china_demand_fx_component_points(market_index_map, limit=504)
    latest, trend = _latest_composite_score(points, "중국 경기·위안화 압력 점수를 계산할 데이터가 없습니다.")
    usdcny = level_and_change_score(market_index_map["usdcny"], change_periods=20)
    iron_ore = equity_stress_score(market_index_map["iron_ore"])
    copper_gold = make_ratio_series(market_index_map["copper"], market_index_map["gold"])
    copper_gold_values = closes(copper_gold)
    return {
        "score": latest["value"],
        "trend": trend,
        "metrics": {
            "usdcnyLast": usdcny["metrics"]["last"],
            "usdcnyChange20ObsPct": usdcny["metrics"]["return20dPct"],
            "ironOreLast": iron_ore["metrics"]["last"],
            "ironOreReturn20ObsPct": iron_ore["metrics"]["return20dPct"],
            "copperGoldRatioScaled": round(copper_gold_values[-1] * 1000, 4),
            "copperGoldReturn20ObsPct": round(pct_change(copper_gold_values, 20) * 100, 2),
        },
    }


def yen_carry_unwind_component_points(series_map, market_index_map, limit=120, step=1):
    yen_points = change_pressure_component_points(
        market_index_map["usdjpy"], change_periods=5, direction="down"
    )
    vix_points = change_pressure_component_points(
        series_map["vix"], change_periods=5, direction="up"
    )
    spx_points = change_pressure_component_points(
        series_map["spx"], change_periods=5, direction="down"
    )
    dates = sorted({point["date"] for point in [*yen_points, *vix_points, *spx_points]})
    points = []
    for date in sampled_recent(dates, limit, step):
        yen_score = _asof_score(yen_points, date)
        vix_score = _asof_score(vix_points, date)
        spx_score = _asof_score(spx_points, date)
        if yen_score is None or vix_score is None or spx_score is None:
            continue
        confirmation = 0.45 + 0.35 * vix_score / 100 + 0.2 * spx_score / 100
        points.append({"date": date, "value": round_score(yen_score * confirmation)})
    return points


def yen_carry_unwind_score(series_map, market_index_map):
    points = yen_carry_unwind_component_points(series_map, market_index_map, limit=504)
    latest, trend = _latest_composite_score(points, "엔 캐리 청산 관찰점수를 계산할 데이터가 없습니다.", 5)
    as_of = latest["date"]
    usdjpy_values = closes(market_index_map["usdjpy"])
    vix_values = closes(series_map["vix"])
    spx_values = closes(series_map["spx"])
    return {
        "score": latest["value"],
        "trend": trend,
        "metrics": {
            "asOf": as_of,
            "usdjpyLast": close_asof(market_index_map["usdjpy"], as_of),
            "usdjpyReturn5ObsPct": round(pct_change(usdjpy_values, 5) * 100, 2),
            "vixLast": close_asof(series_map["vix"], as_of),
            "vixReturn5ObsPct": round(pct_change(vix_values, 5) * 100, 2),
            "spxLast": close_asof(series_map["spx"], as_of),
            "spxReturn5ObsPct": round(pct_change(spx_values, 5) * 100, 2),
        },
    }


def korea_us_rate_fx_component_points(series_map, market_index_map, limit=120, step=1):
    rate_spread = make_difference_series(market_index_map["kr3y"], market_index_map["us2y_naver"])
    component_points = {
        "spread_narrowing": {
            "weight": 0.55,
            "points": change_pressure_component_points(
                rate_spread, change_periods=20, direction="down", point_change=True
            ),
        },
        "krw_weakness": {
            "weight": 0.45,
            "points": change_pressure_component_points(
                series_map["usdkrw"], change_periods=20, direction="up"
            ),
        },
    }
    return _weighted_asof_score_points(component_points, limit=limit, step=step)


def korea_us_rate_fx_score(series_map, market_index_map):
    rate_spread = make_difference_series(market_index_map["kr3y"], market_index_map["us2y_naver"])
    points = korea_us_rate_fx_component_points(series_map, market_index_map, limit=504)
    latest, trend = _latest_composite_score(points, "한미 금리차·원화 관찰점수를 계산할 데이터가 없습니다.")
    as_of = latest["date"]
    spread_values = closes(rate_spread)
    usdkrw_values = closes(series_map["usdkrw"])
    return {
        "score": latest["value"],
        "trend": trend,
        "metrics": {
            "asOf": as_of,
            "kr3yLast": close_asof(market_index_map["kr3y"], as_of),
            "us2yLast": close_asof(market_index_map["us2y_naver"], as_of),
            "rateSpreadLastPctp": close_asof(rate_spread, as_of),
            "rateSpreadChange20ObsPctp": round(spread_values[-1] - spread_values[-21], 3),
            "usdkrwLast": close_asof(series_map["usdkrw"], as_of),
            "usdkrwReturn20ObsPct": round(pct_change(usdkrw_values, 20) * 100, 2),
        },
    }


def france_germany_spread_points(market_index_map, limit=850, step=1):
    """프랑스 상대 금리부담을 과거 관측치만으로 표준화합니다."""
    spread = make_aligned_difference_series(
        market_index_map.get("fr10y_naver", []), market_index_map.get("de10y_naver", [])
    )
    points = level_and_point_change_component_points(spread, change_periods=20)
    return points[-limit::step]


def france_germany_spread_indicator(market_index_map):
    """국가 간 금리차 관찰카드이며 종합점수 가중치는 0입니다."""
    spread = make_aligned_difference_series(
        market_index_map.get("fr10y_naver", []), market_index_map.get("de10y_naver", [])
    )
    points = france_germany_spread_points(market_index_map)
    if not points:
        return None
    latest, trend = _latest_composite_score(points, "프랑스·독일 공통 금리 이력 부족")
    as_of = latest["date"]
    france = close_asof(market_index_map["fr10y_naver"], as_of)
    germany = close_asof(market_index_map["de10y_naver"], as_of)
    values = closes(spread)
    spread_bp = values[-1] * 100
    change_bp = (values[-1] - values[-21]) * 100
    return {
        "id": "france_germany_spread_watch",
        "name": "프랑스·독일 국채금리차 부담",
        "category": "관찰/유럽 국채",
        "group": "macro",
        "role": "observation",
        "value": latest["value"],
        "unit": "score",
        "weight": 0.0,
        "trend": trend,
        "asOf": as_of,
        "metrics": {
            "asOf": as_of, "fr10yPct": france, "de10yPct": germany,
            "spreadBp": round(spread_bp, 2), "spreadChange20ObsBp": round(change_bp, 2),
        },
        "detail": (
            f"{as_of} EOD · 프랑스 {france:.3f}% · 독일 {germany:.3f}%. "
            f"프랑스-독일 {spread_bp:+.1f}bp · 20거래일 변화 {change_bp:+.1f}bp. "
            "독일 대비 프랑스의 상대 금리부담 관찰 · 종합점수 미반영 · CDS·부도확률과 별개"
        ),
        "source": "Naver market index: FR10YT=RR, DE10YT=RR",
    }


def japan_us_rate_spread_component_points(market_index_map, limit=120, step=1):
    rate_spread = make_difference_series(
        market_index_map["us10y_naver"], market_index_map["jp10y_naver"]
    )
    component_points = {
        "short_narrowing": {
            "weight": 0.4,
            "points": change_pressure_component_points(
                rate_spread, change_periods=5, direction="down", point_change=True
            ),
        },
        "medium_narrowing": {
            "weight": 0.6,
            "points": change_pressure_component_points(
                rate_spread, change_periods=20, direction="down", point_change=True
            ),
        },
    }
    return _weighted_asof_score_points(component_points, limit=limit, step=step)


def japan_us_rate_spread_score(market_index_map):
    rate_spread = make_difference_series(
        market_index_map["us10y_naver"], market_index_map["jp10y_naver"]
    )
    points = japan_us_rate_spread_component_points(market_index_map, limit=504)
    latest, trend = _latest_composite_score(
        points, "미·일 10년 금리차 관찰점수를 계산할 데이터가 없습니다."
    )
    as_of = latest["date"]
    spread_values = closes(rate_spread)
    return {
        "score": latest["value"],
        "trend": trend,
        "metrics": {
            "asOf": as_of,
            "us10yLast": close_asof(market_index_map["us10y_naver"], as_of),
            "jp10yLast": close_asof(market_index_map["jp10y_naver"], as_of),
            "rateSpreadLastPctp": close_asof(rate_spread, as_of),
            "rateSpreadChange5ObsPctp": round(spread_values[-1] - spread_values[-6], 3),
            "rateSpreadChange20ObsPctp": round(spread_values[-1] - spread_values[-21], 3),
        },
    }


def volatility_term_structure_component_points(series_map, limit=120, step=1):
    vix_curve = make_ratio_series(series_map["vix"], series_map["vix3m"])
    components = {
        "vix_curve": {
            "weight": 0.65,
            "points": level_and_change_component_points(vix_curve, change_periods=5),
        },
        "vvix": {
            "weight": 0.35,
            "points": level_and_change_component_points(series_map["vvix"], change_periods=5),
        },
    }
    return _weighted_asof_score_points(components, limit=limit, step=step)


def volatility_term_structure_score(series_map):
    points = volatility_term_structure_component_points(series_map, limit=504)
    latest, trend = _latest_composite_score(
        points, "옵션 헤지·변동성 기간구조 점수를 계산할 데이터가 없습니다.", 5
    )
    as_of = latest["date"]
    vix_curve = [
        point
        for point in make_ratio_series(series_map["vix"], series_map["vix3m"])
        if point["date"] <= as_of
    ]
    vvix = [point for point in series_map["vvix"] if point["date"] <= as_of]
    curve_values = closes(vix_curve)
    vvix_values = closes(vvix)
    return {
        "score": latest["value"],
        "trend": trend,
        "metrics": {
            "asOf": as_of,
            "vixLast": close_asof(series_map["vix"], as_of),
            "vix3mLast": close_asof(series_map["vix3m"], as_of),
            "vixToVix3mRatio": round(curve_values[-1], 4),
            "vixCurveReturn5ObsPct": round(pct_change(curve_values, 5) * 100, 2),
            "vvixLast": close_asof(series_map["vvix"], as_of),
            "vvixReturn5ObsPct": round(pct_change(vvix_values, 5) * 100, 2),
        },
    }


def us_market_breadth_component_points(series_map, limit=120, step=1):
    rsp_spy = make_ratio_series(series_map["rsp"], series_map["spy"])
    qqew_qqq = make_ratio_series(series_map["qqew"], series_map["qqq"])
    components = {
        "sp500_breadth": {
            "weight": 0.55,
            "points": change_pressure_component_points(
                rsp_spy, change_periods=20, direction="down"
            ),
        },
        "nasdaq_breadth": {
            "weight": 0.45,
            "points": change_pressure_component_points(
                qqew_qqq, change_periods=20, direction="down"
            ),
        },
    }
    return _weighted_asof_score_points(components, limit=limit, step=step)


def us_market_breadth_score(series_map):
    points = us_market_breadth_component_points(series_map, limit=504)
    latest, trend = _latest_composite_score(
        points, "미국 증시 폭 악화 점수를 계산할 데이터가 없습니다."
    )
    as_of = latest["date"]
    rsp_spy = [
        point
        for point in make_ratio_series(series_map["rsp"], series_map["spy"])
        if point["date"] <= as_of
    ]
    qqew_qqq = [
        point
        for point in make_ratio_series(series_map["qqew"], series_map["qqq"])
        if point["date"] <= as_of
    ]
    rsp_spy_values = closes(rsp_spy)
    qqew_qqq_values = closes(qqew_qqq)
    return {
        "score": latest["value"],
        "trend": trend,
        "metrics": {
            "asOf": as_of,
            "rspSpyRatio": round(rsp_spy_values[-1], 4),
            "rspSpyReturn20ObsPct": round(pct_change(rsp_spy_values, 20) * 100, 2),
            "qqewQqqRatio": round(qqew_qqq_values[-1], 4),
            "qqewQqqReturn20ObsPct": round(pct_change(qqew_qqq_values, 20) * 100, 2),
        },
    }


def broad_reinflation_component_points(series_map, limit=120, step=1):
    components = {
        "broad_commodities": {
            "weight": 0.55,
            "points": level_and_change_component_points(
                series_map["dbc"], change_periods=20
            ),
        },
        "agriculture": {
            "weight": 0.45,
            "points": level_and_change_component_points(
                series_map["dba"], change_periods=20
            ),
        },
    }
    return _weighted_asof_score_points(components, limit=limit, step=step)


def broad_reinflation_score(series_map):
    points = broad_reinflation_component_points(series_map, limit=504)
    latest, trend = _latest_composite_score(
        points, "원자재·농산물 재인플레이션 점수를 계산할 데이터가 없습니다."
    )
    as_of = latest["date"]
    dbc = [point for point in series_map["dbc"] if point["date"] <= as_of]
    dba = [point for point in series_map["dba"] if point["date"] <= as_of]
    dbc_values = closes(dbc)
    dba_values = closes(dba)
    return {
        "score": latest["value"],
        "trend": trend,
        "metrics": {
            "asOf": as_of,
            "dbcLast": dbc_values[-1],
            "dbcReturn5ObsPct": round(pct_change(dbc_values, 5) * 100, 2),
            "dbcReturn20ObsPct": round(pct_change(dbc_values, 20) * 100, 2),
            "dbaLast": dba_values[-1],
            "dbaReturn5ObsPct": round(pct_change(dba_values, 5) * 100, 2),
            "dbaReturn20ObsPct": round(pct_change(dba_values, 20) * 100, 2),
        },
    }


def energy_import_cost_series(series_map, market_index_map):
    return make_product_series(market_index_map["brent"], series_map["usdkrw"])


def energy_import_cost_score(series_map, market_index_map):
    series = energy_import_cost_series(series_map, market_index_map)
    score = level_and_change_score(series, change_periods=20)
    as_of = series[-1]["date"]
    return {
        "score": score["score"],
        "trend": score["trend"],
        "metrics": {
            "asOf": as_of,
            "krwPerBarrel": score["metrics"]["last"],
            "krwPerBarrelChange20ObsPct": score["metrics"]["return20dPct"],
            "brentLast": close_asof(market_index_map["brent"], as_of),
            "usdkrwLast": close_asof(series_map["usdkrw"], as_of),
        },
    }


def us_credit_spread_score(fred_map):
    score = level_and_point_change_score(fred_map["us_high_yield_oas"], change_periods=20, direction="up")
    return {
        "score": score["score"],
        "trend": score["trend"],
        "metrics": {
            "highYieldOasLast": score["metrics"]["last"],
            "highYieldOasChange20Obs": score["metrics"]["changePoints"],
            "highYieldOasRiskPercentile": score["metrics"]["riskLevelPercentile"],
        },
    }


def us_credit_spread_score_at(fred_map, date):
    indexes = index_by_date(fred_map["us_high_yield_oas"])
    eligible_dates = [item for item in indexes if item <= date]
    if not eligible_dates:
        return None
    return level_and_point_change_score_at(
        fred_map["us_high_yield_oas"],
        indexes[max(eligible_dates)],
        change_periods=20,
        direction="up",
    )


def us_credit_spread_timeseries(fred_map, limit=120, step=1):
    return score_points_timeseries(
        level_and_point_change_component_points(
            fred_map["us_high_yield_oas"], change_periods=20, direction="up"
        ),
        limit,
        step,
    )


def us_financial_conditions_component_points(fred_map, limit=120, step=1):
    component_points = {
        "stlfsi": {
            "weight": 0.3,
            "points": level_and_point_change_component_points(
                fred_map["us_financial_stress_stlfsi"], change_periods=4, direction="up"
            ),
        },
        "nfci": {
            "weight": 0.3,
            "points": level_and_point_change_component_points(
                fred_map["us_financial_conditions_nfci"], change_periods=4, direction="up"
            ),
        },
        "us2y": {
            "weight": 0.2,
            "points": level_and_point_change_component_points(
                fred_map["us2y"], change_periods=20, direction="up"
            ),
        },
        "curve": {
            "weight": 0.2,
            "points": level_and_point_change_component_points(
                fred_map["us_yield_curve_10y2y"], change_periods=20, direction="down"
            ),
        },
    }
    return _weighted_asof_score_points(component_points, limit=limit, step=step)


def us_financial_conditions_score(fred_map):
    points = us_financial_conditions_component_points(fred_map, limit=504, step=1)
    if not points:
        raise RuntimeError("미국 금융여건 긴축 압력 점수를 계산할 FRED 공통 데이터가 없습니다.")

    latest = points[-1]
    prior = points[max(0, len(points) - 21)]
    stlfsi = level_and_point_change_score(fred_map["us_financial_stress_stlfsi"], change_periods=4, direction="up")
    nfci = level_and_point_change_score(fred_map["us_financial_conditions_nfci"], change_periods=4, direction="up")
    us2y = level_and_point_change_score(fred_map["us2y"], change_periods=20, direction="up")
    curve = level_and_point_change_score(fred_map["us_yield_curve_10y2y"], change_periods=20, direction="down")

    return {
        "score": latest["value"],
        "trend": trend_from_scores(latest["value"], prior["value"]),
        "metrics": {
            "stlfsiLast": stlfsi["metrics"]["last"],
            "stlfsiChange4Obs": stlfsi["metrics"]["changePoints"],
            "nfciLast": nfci["metrics"]["last"],
            "nfciChange4Obs": nfci["metrics"]["changePoints"],
            "us2yLast": us2y["metrics"]["last"],
            "us2yChange20Obs": us2y["metrics"]["changePoints"],
            "curveLast": curve["metrics"]["last"],
            "curveChange20Obs": curve["metrics"]["changePoints"],
        },
    }


def index_by_date(series):
    return {point["date"]: index for index, point in enumerate(series)}


def common_dates(series_map, keys):
    date_sets = [{point["date"] for point in series_map[key]} for key in keys]
    return sorted(set.intersection(*date_sets))


def sampled_recent(values, limit, step=1):
    recent = values[-limit:]
    if step <= 1 or len(recent) <= 1:
        return recent
    sampled = []
    for value in recent:
        try:
            ordinal = datetime.strptime(value, "%Y-%m-%d").date().toordinal()
        except (TypeError, ValueError):
            ordinal = len(sampled)
        if ordinal % step == 0:
            sampled.append(value)
    if not sampled:
        sampled = [recent[-1]]
    elif sampled[-1] != recent[-1]:
        sampled.append(recent[-1])
    return sampled


def score_points_timeseries(points, limit=120, step=1):
    sampled_dates = set(sampled_recent([point["date"] for point in points], limit, step))
    return [point for point in points if point["date"] in sampled_dates]


def single_indicator_timeseries(series, score_fn, limit=120, step=1):
    points = []
    start_index = max(0, len(series) - limit)
    indexes = []
    for index in range(start_index, len(series)):
        if step <= 1:
            indexes.append(index)
            continue
        ordinal = datetime.strptime(series[index]["date"], "%Y-%m-%d").date().toordinal()
        if ordinal % step == 0:
            indexes.append(index)
    if indexes and indexes[-1] != len(series) - 1:
        indexes.append(len(series) - 1)
    if not indexes and series:
        indexes.append(len(series) - 1)
    for index in indexes:
        point = series[index]
        score = score_fn(series, index)
        if score is None:
            continue
        points.append({"date": point["date"], "value": score})
    return points


def global_ai_timeseries(series_map, limit=120, step=1):
    keys = ("sox", "nvda", "tsm", "avgo", "amd", "mu", "asml")
    score_maps = {
        key: {point["date"]: point["value"] for point in equity_stress_component_points(series_map[key])}
        for key in keys
    }
    points = []
    for date in sampled_recent(common_dates(series_map, keys), limit, step):
        scores = [score_maps[key].get(date) for key in keys]
        if any(score is None for score in scores):
            continue
        points.append({"date": date, "value": round_score(sum(scores) / len(scores))})
    return points


def korea_ai_timeseries(series_map, limit=120, step=1):
    keys = ("kospi", "samsung", "hynix", "hanmi", "dbhitek", "leeno")
    indexes = {key: index_by_date(series_map[key]) for key in keys}
    score_maps = {
        key: {point["date"]: point["value"] for point in equity_stress_component_points(series_map[key])}
        for key in keys
        if key != "kospi"
    }
    points = []

    for date in sampled_recent(common_dates(series_map, keys), limit, step):
        kospi_index = indexes["kospi"][date]
        asset_indexes = [indexes[key][date] for key in keys if key != "kospi"]
        if min([kospi_index, *asset_indexes]) < 60:
            continue

        asset_scores = [score_maps[key].get(date) for key in keys if key != "kospi"]
        if any(score is None for score in asset_scores):
            continue

        kospi_values = closes(series_map["kospi"][: kospi_index + 1])
        asset_returns = [
            pct_change(closes(series_map[key][: indexes[key][date] + 1]), 60) * 100
            for key in keys
            if key != "kospi"
        ]
        kospi_60d = pct_change(kospi_values, 60) * 100
        crowding_score = clamp(abs(statistics.fmean(asset_returns) - kospi_60d) / 30 * 100)

        points.append(
            {
                "date": date,
                "value": score_from_metrics([(statistics.fmean(asset_scores), 0.7), (crowding_score, 0.3)]),
            }
        )
    return points


def build_timeseries(
    series_map,
    naver_map,
    fred_map,
    market_index_map=None,
    m7_credit_proxy=None,
    kb_market_funds=None,
    dram_spot_prices=None,
    limit=120,
    step=1,
):
    timeseries = {
        "kospi_price_stress": score_points_timeseries(
            equity_stress_component_points(series_map["kospi"]), limit=limit, step=step
        ),
        "kosdaq_growth_stress": score_points_timeseries(
            equity_stress_component_points(series_map["kosdaq"]), limit=limit, step=step
        ),
        "usdkrw_fx_pressure": score_points_timeseries(
            level_and_change_component_points(series_map["usdkrw"]), limit=limit, step=step
        ),
        "global_volatility_pressure": score_points_timeseries(
            level_and_change_component_points(series_map["vix"]), limit=limit, step=step
        ),
        "rates_pressure": score_points_timeseries(
            level_and_change_component_points(series_map["us10y"]), limit=limit, step=step
        ),
        "us_credit_spread_stress": us_credit_spread_timeseries(fred_map, limit=limit, step=step),
        "us_financial_conditions_stress": us_financial_conditions_component_points(
            fred_map, limit=limit, step=step
        ),
        "global_ai_semiconductor_stress": global_ai_timeseries(series_map, limit=limit, step=step),
        "bigtech_ai_demand_pressure": bigtech_ai_demand_pressure_timeseries(
            series_map, limit=limit, step=step
        ),
        "korea_ai_semiconductor_concentration": korea_ai_timeseries(series_map, limit=limit, step=step),
        "foreign_ownership_pressure": foreign_ownership_timeseries(
            naver_map, ("samsung", "hynix", "hanmi"), limit=limit, step=step
        ),
        "trading_activity_heat": basket_volume_timeseries(
            naver_map,
            VOLUME_KEYS,
            limit=limit,
            step=step,
        ),
        "single_name_semiconductor_leverage": single_name_semiconductor_leverage_timeseries(
            series_map, limit=limit, step=step
        ),
        "global_credit_proxy_stress": score_points_timeseries(
            equity_stress_component_points(
                make_ratio_series(series_map["hyg"], series_map["lqd"])
            ),
            limit=limit,
            step=step,
        ),
        "emerging_market_stress": score_points_timeseries(
            equity_stress_component_points(series_map["eem"]), limit=limit, step=step
        ),
        "volatility_term_structure_watch": volatility_term_structure_component_points(
            series_map, limit=limit, step=step
        ),
        "us_market_breadth_watch": us_market_breadth_component_points(
            series_map, limit=limit, step=step
        ),
        "broad_reinflation_watch": broad_reinflation_component_points(
            series_map, limit=limit, step=step
        ),
    }
    if market_index_map:
        timeseries.update(
            {
                "shipping_cost_pressure": shipping_cost_pressure_component_points(
                    market_index_map, limit=limit, step=step
                ),
                "china_demand_fx_stress": china_demand_fx_component_points(
                    market_index_map, limit=limit, step=step
                ),
                "energy_import_cost_pressure": score_points_timeseries(
                    level_and_change_component_points(
                        energy_import_cost_series(series_map, market_index_map)
                    ),
                    limit=limit,
                    step=step,
                ),
                "yen_carry_unwind_watch": yen_carry_unwind_component_points(
                    series_map, market_index_map, limit=limit, step=step
                ),
                "korea_us_rate_fx_watch": korea_us_rate_fx_component_points(
                    series_map, market_index_map, limit=limit, step=step
                ),
                "japan_us_rate_spread_watch": japan_us_rate_spread_component_points(
                    market_index_map, limit=limit, step=step
                ),
            }
        )
    if m7_credit_proxy:
        timeseries["m7_credit_stress_proxy"] = [
            {
                "date": point["date"],
                "value": round_score(float(point["combined_score"])),
            }
            for point in m7_credit_proxy.get("series", [])
            if point.get("date")
            and isinstance(point.get("combined_score"), (int, float))
        ][-limit::step]
    if kb_market_funds:
        timeseries["kb_domestic_funding_watch"] = [
            {
                "date": point["date"],
                "value": round_score(float(point["score"])),
            }
            for point in kb_market_funds.get("series", [])
            if point.get("date") and isinstance(point.get("score"), (int, float))
        ][-limit::step]
    if dram_spot_prices:
        # 짧은 공개 이력은 2025년 이후 전부 보존해 YTD·1Y 전환에서도 잘리지 않게 합니다.
        timeseries["dram_spot_cycle_watch"] = [
            {
                "date": point["date"],
                "value": round_score(float(point["score"])),
            }
            for point in dram_spot_prices.get("series", [])
            if point.get("date") >= "2025-01-01"
            and isinstance(point.get("score"), (int, float))
        ][::step]
    european_points = france_germany_spread_points(market_index_map or {}, limit=limit, step=step)
    if european_points:
        timeseries["france_germany_spread_watch"] = european_points
    return timeseries


def korean_ai_semiconductor_score(series_map):
    asset_keys = ("samsung", "hynix", "hanmi", "dbhitek", "leeno")
    asset_scores = [equity_stress_score(series_map[key]) for key in asset_keys]
    kospi_values = closes(series_map["kospi"])
    asset_values = {key: closes(series_map[key]) for key in asset_keys}

    kospi_60d = pct_change(kospi_values, 60) * 100
    asset_60d = [pct_change(values, 60) * 100 for values in asset_values.values()]
    semi_relative_60d = statistics.fmean(asset_60d) - kospi_60d
    crowding_score = clamp(abs(semi_relative_60d) / 30 * 100)
    average_asset_score = statistics.fmean(item["score"] for item in asset_scores)
    score = score_from_metrics([(average_asset_score, 0.7), (crowding_score, 0.3)])
    prior_proxy = score_from_metrics(
        [
            (
                statistics.fmean(
                    item["score"] - (4 if item["trend"] == "down" else -4 if item["trend"] == "up" else 0)
                    for item in asset_scores
                ),
                0.7,
            ),
            (crowding_score, 0.3),
        ]
    )

    return {
        "score": score,
        "trend": trend_from_scores(score, prior_proxy),
        "metrics": {
            "samsungLast": asset_values["samsung"][-1],
            "hynixLast": asset_values["hynix"][-1],
            "basketSize": len(asset_keys),
            "kospiReturn60dPct": round(kospi_60d, 2),
            "semiRelative60dPct": round(semi_relative_60d, 2),
            "crowdingScore": round(crowding_score, 1),
        },
    }


def fmt_number(value):
    return f"{value:,.2f}"


def fmt_pct(value):
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}%"


def enrich_indicators(indicators):
    total_weight = sum(indicator["weight"] for indicator in indicators)
    if total_weight <= 0:
        return indicators, []

    enriched = []
    for indicator in indicators:
        contribution = indicator["value"] * indicator["weight"] / total_weight
        enriched.append(
            {
                **indicator,
                "contribution": round(contribution, 2),
                "contributionPct": round(indicator["weight"] / total_weight * 100, 1),
            }
        )

    group_scores = []
    for group_id, config in RISK_GROUPS.items():
        members = [indicator for indicator in enriched if indicator["group"] == group_id]
        scored_members = [indicator for indicator in members if indicator["weight"] > 0]
        if not scored_members:
            continue
        group_weight = sum(indicator["weight"] for indicator in scored_members)
        group_score = (
            sum(indicator["value"] * indicator["weight"] for indicator in scored_members)
            / group_weight
        )
        group_contribution = sum(indicator["contribution"] for indicator in scored_members)
        group_scores.append(
            {
                "id": group_id,
                "label": config["label"],
                "score": round_score(group_score),
                "weight": round(group_weight / total_weight, 3),
                "contribution": round(group_contribution, 2),
                "indicatorCount": len(scored_members),
                "observationCount": len(members) - len(scored_members),
            }
        )

    return enriched, sorted(group_scores, key=lambda group: group["contribution"], reverse=True)


def build_observation_journal(indicators):
    by_id = {indicator["id"]: indicator for indicator in indicators}

    def score(indicator_id):
        return float(by_id[indicator_id]["value"])

    def tone(value):
        if value >= 75:
            return "danger"
        if value >= 60:
            return "caution"
        if value >= 40:
            return "watch"
        return "good"

    def status(value):
        if value >= 75:
            return "부담 높음"
        if value >= 60:
            return "주의"
        if value >= 40:
            return "관찰"
        return "확산 미확인"

    def components(specs):
        return sorted(
            [
                {
                    "id": indicator_id,
                    "name": by_id[indicator_id]["name"],
                    "value": round_score(score(indicator_id)),
                    "weight": weight,
                    "contribution": round(score(indicator_id) * weight, 2),
                }
                for indicator_id, weight in specs
            ],
            key=lambda item: item["contribution"],
            reverse=True,
        )

    def composite_score(specs):
        return score_from_metrics(
            [(score(indicator_id), weight) for indicator_id, weight in specs]
        )

    ai_specs = [
        ("bigtech_ai_demand_pressure", 0.55),
        ("global_ai_semiconductor_stress", 0.25),
        ("korea_ai_semiconductor_concentration", 0.2),
    ]
    reinflation_specs = [
        ("energy_import_cost_pressure", 0.45),
        ("broad_reinflation_watch", 0.55),
    ]
    rates_specs = [
        ("rates_pressure", 0.6),
        ("us_financial_conditions_stress", 0.4),
    ]
    flow_specs = [
        ("volatility_term_structure_watch", 0.45),
        ("us_market_breadth_watch", 0.35),
        ("trading_activity_heat", 0.2),
    ]
    ai_score = composite_score(ai_specs)
    reinflation_score = composite_score(reinflation_specs)
    rates_score = composite_score(rates_specs)
    flow_score = composite_score(flow_specs)

    journal = [
        {
            "id": "ai-roi",
            "title": "AI 투자 ROI 회의론",
            "status": status(ai_score),
            "score": round_score(ai_score),
            "tone": tone(ai_score),
            "decision": "기존 가중지표 유지",
            "components": components(ai_specs),
            "evidence": [
                f"빅테크 AI 수요 우려 {score('bigtech_ai_demand_pressure'):.1f}",
                f"글로벌 AI 반도체 {score('global_ai_semiconductor_stress'):.1f}",
                f"한국 AI 반도체 {score('korea_ai_semiconductor_concentration'):.1f}",
            ],
            "assessment": (
                "반도체 가격 스트레스와 빅테크 수요 신호를 분리합니다. 반도체 조정이 크더라도 "
                "빅테크 수요 신호가 동반 악화되지 않으면 ROI 붕괴로 단정하지 않습니다. "
                "실적·CAPEX·매출 추정치 데이터가 없는 현재는 가중치를 늘리지 않습니다."
            ),
            "operation": "실적 발표 뒤 수요지표와 반도체 가격신호의 동행 여부 재점검",
        },
        {
            "id": "geopolitics-reinflation",
            "title": "지정학·재인플레이션",
            "status": status(reinflation_score),
            "score": round_score(reinflation_score),
            "tone": tone(reinflation_score),
            "decision": "관찰지표 보강",
            "components": components(reinflation_specs),
            "evidence": [
                f"원화 환산 에너지 비용 {score('energy_import_cost_pressure'):.1f}",
                f"원자재·농산물 재인플레이션 {score('broad_reinflation_watch'):.1f}",
            ],
            "assessment": (
                "유가 단일 상승과 광의 물가 확산을 분리합니다. 원자재·농산물의 5일 흐름이 꺾여도 "
                "20일 누적압력이 높으면 즉시 해소로 보지 않습니다."
            ),
            "operation": "DBC·DBA 관찰카드 유지 · 기존 에너지 가중치 변경 없음",
        },
        {
            "id": "macro-rates",
            "title": "매크로 금리 불확실성",
            "status": status(rates_score),
            "score": round_score(rates_score),
            "tone": tone(rates_score),
            "decision": "기존 가중지표 유지",
            "components": components(rates_specs),
            "evidence": [
                f"글로벌 금리 압력 {score('rates_pressure'):.1f}",
                f"미국 금융여건 {score('us_financial_conditions_stress'):.1f}",
            ],
            "assessment": (
                "시장금리 레벨과 금융여건을 함께 봅니다. 지정학 완화가 예상되더라도 실제 금리와 "
                "금융여건 점수가 낮아지기 전에는 부담 완화를 선반영하지 않습니다."
            ),
            "operation": "금리·금융여건 기존 가중치 유지 · 방향성 패널 잠정값 병행",
        },
        {
            "id": "flow-deleveraging",
            "title": "옵션 헤지·디레버리징",
            "status": status(flow_score),
            "score": round_score(flow_score),
            "tone": tone(flow_score),
            "decision": "관찰지표 보강",
            "components": components(flow_specs),
            "evidence": [
                f"옵션 기간구조 {score('volatility_term_structure_watch'):.1f}",
                f"미국 증시 폭 악화 {score('us_market_breadth_watch'):.1f}",
                f"거래 유동성 {score('trading_activity_heat'):.1f}",
            ],
            "assessment": (
                "VIX 기간구조와 동일가중 상대성과로 공포와 하락 확산을 교차 확인합니다. "
                "동일가중 상대성과가 강하면 대형 기술주 조정은 확인하되 시장 전반 디레버리징으로 "
                "판정하지 않습니다. 딜러 델타·감마, 기관 포지션과 IPO 자금흡수의 직접 관측값은 아닙니다."
            ),
            "operation": "신규 2개 카드는 가중치 0 · OOS와 내부 포지션 대조 전 승격 금지",
        },
        {
            "id": "china-memory-capex",
            "title": "중국 메모리 상장·CAPEX",
            "status": "직접 데이터 부족",
            "score": None,
            "tone": "muted",
            "decision": "직접 점수화 보류",
            "components": [],
            "evidence": [
                "TrendForce DRAM 최신값은 연결 · 장기 공식 이력은 자체 적재 중",
                "기업별 상장 조달액·설비투자 집행 시계열 미연결",
                "반도체 주가카드는 간접 가격신호로만 사용",
            ],
            "assessment": (
                "중국 공급 확대 가설은 중요하지만 주가 proxy를 다시 점수화하면 AI·반도체 그룹과 "
                "중복됩니다. 신뢰 가능한 산업 데이터가 연결될 때까지 별도 리스크카드로 만들지 않습니다."
            ),
            "operation": "TrendForce·기업 공시·내부 산업자료 연결 후보로 관리",
        },
    ]
    if "kb_domestic_funding_watch" in by_id:
        funding_specs = [
            ("kb_domestic_funding_watch", 0.5),
            ("foreign_ownership_pressure", 0.3),
            ("trading_activity_heat", 0.2),
        ]
        funding_score = composite_score(funding_specs)
        journal.insert(
            3,
            {
                "id": "domestic-funding-leverage",
                "title": "국내 레버리지·대기자금",
                "status": status(funding_score),
                "score": round_score(funding_score),
                "tone": tone(funding_score),
                "decision": "직접 시장통계 관찰",
                "components": components(funding_specs),
                "evidence": [
                    f"KB 신용·예탁금 {score('kb_domestic_funding_watch'):.1f}",
                    f"외국인 보유비중 이탈 {score('foreign_ownership_pressure'):.1f}",
                    f"거래 유동성 {score('trading_activity_heat'):.1f}",
                ],
                "assessment": (
                    "신용잔고가 예탁금보다 빠르게 늘고 미수금 비중까지 높아지면 반대매매 취약성이 "
                    "커진 것으로 봅니다. 다만 급락 뒤 신용잔고 감소는 부담 완화가 아니라 강제 청산의 "
                    "결과일 수 있어 외국인 수급·거래량·시장 breadth와 함께 확인합니다."
                ),
                "operation": "연결일 이후 일별 누적 · 60개 관측과 OOS 검증 전 가중치 0 유지",
            },
        )
    return journal


def build_indicators(
    series_map,
    naver_map,
    fred_map,
    market_index_map,
    m7_credit_proxy=None,
    kb_market_funds=None,
    dram_spot_prices=None,
    volume_context=None,
    previous_close=None,
):
    kospi = equity_stress_score(series_map["kospi"])
    kosdaq = equity_stress_score(series_map["kosdaq"])
    usdkrw = level_and_change_score(series_map["usdkrw"])
    vix = level_and_change_score(series_map["vix"])
    us10y = level_and_change_score(series_map["us10y"])
    us_credit_spread = us_credit_spread_score(fred_map)
    us_financial_conditions = us_financial_conditions_score(fred_map)
    shipping_cost = shipping_cost_pressure_score(market_index_map)
    china_demand_fx = china_demand_fx_score(market_index_map)
    energy_import_cost = energy_import_cost_score(series_map, market_index_map)
    yen_carry_unwind = yen_carry_unwind_score(series_map, market_index_map)
    korea_us_rate_fx = korea_us_rate_fx_score(series_map, market_index_map)
    japan_us_rate_spread = japan_us_rate_spread_score(market_index_map)
    volatility_term_structure = volatility_term_structure_score(series_map)
    us_market_breadth = us_market_breadth_score(series_map)
    broad_reinflation = broad_reinflation_score(series_map)
    global_ai = semiconductor_global_score(series_map)
    bigtech_demand = bigtech_ai_demand_pressure_score(series_map)
    korea_ai = korean_ai_semiconductor_score(series_map)
    foreign_ownership = foreign_ownership_pressure_score(naver_map, ("samsung", "hynix", "hanmi"))
    trading_activity = current_volume_pressure(naver_map, volume_context, previous_close)
    single_name_leverage = single_name_semiconductor_leverage_score(series_map)
    global_credit = equity_stress_score(make_ratio_series(series_map["hyg"], series_map["lqd"]))
    emerging_market = equity_stress_score(series_map["eem"])

    indicators = [
        {
            "id": "kospi_price_stress",
            "name": "KOSPI 가격 스트레스",
            "category": "한국주식",
            "group": "crash",
            "value": kospi["score"],
            "unit": "score",
            "weight": 0.11,
            "trend": kospi["trend"],
            "detail": (
                f"KOSPI {fmt_number(kospi['metrics']['last'])}, 20일 수익률 {fmt_pct(kospi['metrics']['return20dPct'])}, "
                f"20일 변동성 {fmt_pct(kospi['metrics']['realizedVol20dPct'])}, 고점대비 -{kospi['metrics']['drawdownPct']:.2f}%"
            ),
            "source": "Yahoo Finance chart: ^KS11",
        },
        {
            "id": "kosdaq_growth_stress",
            "name": "KOSDAQ 성장주 스트레스",
            "category": "한국주식",
            "group": "crash",
            "value": kosdaq["score"],
            "unit": "score",
            "weight": 0.07,
            "trend": kosdaq["trend"],
            "detail": (
                f"KOSDAQ {fmt_number(kosdaq['metrics']['last'])}, 20일 수익률 {fmt_pct(kosdaq['metrics']['return20dPct'])}, "
                f"20일 변동성 {fmt_pct(kosdaq['metrics']['realizedVol20dPct'])}"
            ),
            "source": "Yahoo Finance chart: ^KQ11",
        },
        {
            "id": "usdkrw_fx_pressure",
            "name": "원/달러 환율 압력",
            "category": "외환",
            "group": "macro",
            "value": usdkrw["score"],
            "unit": "score",
            "weight": 0.06,
            "trend": usdkrw["trend"],
            "detail": (
                f"USD/KRW {fmt_number(usdkrw['metrics']['last'])}, 20일 변화율 {fmt_pct(usdkrw['metrics']['return20dPct'])}, "
                f"2년 분위 {usdkrw['metrics']['levelPercentile']:.1f}"
            ),
            "source": "Yahoo Finance chart: KRW=X",
        },
        {
            "id": "global_volatility_pressure",
            "name": "글로벌 변동성 압력",
            "category": "변동성",
            "group": "macro",
            "value": vix["score"],
            "unit": "score",
            "weight": 0.05,
            "trend": vix["trend"],
            "detail": (
                f"VIX {fmt_number(vix['metrics']['last'])}, 20일 변화율 {fmt_pct(vix['metrics']['return20dPct'])}, "
                f"2년 분위 {vix['metrics']['levelPercentile']:.1f}"
            ),
            "source": "Yahoo Finance chart: ^VIX",
        },
        {
            "id": "rates_pressure",
            "name": "글로벌 금리 압력",
            "category": "금리",
            "group": "macro",
            "value": us10y["score"],
            "unit": "score",
            "weight": 0.03,
            "trend": us10y["trend"],
            "detail": (
                f"미 10년 금리 proxy {fmt_number(us10y['metrics']['last'])}, 20일 변화율 "
                f"{fmt_pct(us10y['metrics']['return20dPct'])}, 2년 분위 {us10y['metrics']['levelPercentile']:.1f}"
            ),
            "source": "Yahoo Finance chart: ^TNX",
        },
        {
            "id": "us_credit_spread_stress",
            "name": "미국 신용스프레드 스트레스",
            "category": "신용/크레딧",
            "group": "macro",
            "value": us_credit_spread["score"],
            "unit": "score",
            "weight": 0.05,
            "trend": us_credit_spread["trend"],
            "detail": (
                f"미국 하이일드 OAS {us_credit_spread['metrics']['highYieldOasLast']:.2f}%, "
                f"최근 20개 관측치 변화 {us_credit_spread['metrics']['highYieldOasChange20Obs']:+.2f}%p, "
                f"위험분위 {us_credit_spread['metrics']['highYieldOasRiskPercentile']:.1f}"
            ),
            "source": "FRED: BAMLH0A0HYM2",
        },
        {
            "id": "us_financial_conditions_stress",
            "name": "미국 금융여건 긴축 압력",
            "category": "금융여건",
            "group": "macro",
            "value": us_financial_conditions["score"],
            "unit": "score",
            "weight": 0.03,
            "trend": us_financial_conditions["trend"],
            "detail": (
                f"STLFSI {us_financial_conditions['metrics']['stlfsiLast']:.2f}, "
                f"NFCI {us_financial_conditions['metrics']['nfciLast']:.2f}, "
                f"미 2년 {us_financial_conditions['metrics']['us2yLast']:.2f}%, "
                f"10Y-2Y {us_financial_conditions['metrics']['curveLast']:.2f}%p"
            ),
            "source": "FRED: STLFSI4, NFCI, DGS2, T10Y2Y",
        },
        {
            "id": "shipping_cost_pressure",
            "name": "운임 비용-수요 괴리",
            "category": "운임/공급망",
            "group": "macro",
            "value": shipping_cost["score"],
            "unit": "score",
            "weight": 0.02,
            "trend": shipping_cost["trend"],
            "detail": (
                f"SCFI {fmt_number(shipping_cost['metrics']['scfiLast'])}, 최근 4개 주간 관측치 변화 "
                f"{fmt_pct(shipping_cost['metrics']['scfiChange4ObsPct'])}, BDTI "
                f"{fmt_number(shipping_cost['metrics']['bdtiLast'])}, 최근 20개 관측치 변화 "
                f"{fmt_pct(shipping_cost['metrics']['bdtiChange20ObsPct'])}, BDI "
                f"{fmt_number(shipping_cost['metrics']['bdiLast'])}, 최근 20개 관측치 변화 "
                f"{fmt_pct(shipping_cost['metrics']['bdiChange20ObsPct'])}. 비용압력 "
                f"{shipping_cost['metrics']['costPressureScore']:.1f}에서 BDI 수요점수 "
                f"{shipping_cost['metrics']['bdiDemandScore']:.1f}을 비교한 괴리는 "
                f"{shipping_cost['metrics']['costDemandDivergence']:.1f}입니다."
            ),
            "source": "Naver market index: .SCFIDXSSE, .BAID, .BADI",
        },
        {
            "id": "china_demand_fx_stress",
            "name": "중국 경기·위안화 압력",
            "category": "중국/원자재",
            "group": "macro",
            "value": china_demand_fx["score"],
            "unit": "score",
            "weight": 0.03,
            "trend": china_demand_fx["trend"],
            "detail": (
                f"USD/CNY {china_demand_fx['metrics']['usdcnyLast']:.4f}, 최근 20개 관측치 변화 "
                f"{fmt_pct(china_demand_fx['metrics']['usdcnyChange20ObsPct'])}, 철광석 "
                f"{fmt_number(china_demand_fx['metrics']['ironOreLast'])}, 최근 20개 관측치 수익률 "
                f"{fmt_pct(china_demand_fx['metrics']['ironOreReturn20ObsPct'])}, 구리/금 상대비율(×1000) "
                f"{china_demand_fx['metrics']['copperGoldRatioScaled']:.4f}, 20개 관측치 변화 "
                f"{fmt_pct(china_demand_fx['metrics']['copperGoldReturn20ObsPct'])}. "
                "위안화 약세와 중국 수요 민감 원자재 하락이 함께 나타날 때 한국 수출주 부담을 높게 봅니다."
            ),
            "source": "Naver market index: USDCNY, TIOc1, HGcv1, GCcv1",
        },
        {
            "id": "energy_import_cost_pressure",
            "name": "원화 환산 에너지 수입비용",
            "category": "에너지/환율",
            "group": "macro",
            "value": energy_import_cost["score"],
            "unit": "score",
            "weight": 0.02,
            "trend": energy_import_cost["trend"],
            "detail": (
                f"브렌트유 ${energy_import_cost['metrics']['brentLast']:.2f}, USD/KRW "
                f"{fmt_number(energy_import_cost['metrics']['usdkrwLast'])}, 원화 환산 배럴당 비용 "
                f"{fmt_number(energy_import_cost['metrics']['krwPerBarrel'])}원, 최근 20개 관측치 변화 "
                f"{fmt_pct(energy_import_cost['metrics']['krwPerBarrelChange20ObsPct'])}. "
                "유가와 원화 약세가 동시에 기업 마진·물가·금리 부담으로 전이되는 경로를 측정합니다."
            ),
            "source": "Naver market index: LCOcv1; Yahoo Finance: KRW=X",
        },
        {
            "id": "yen_carry_unwind_watch",
            "name": "엔 캐리 청산 압력",
            "category": "관찰/글로벌 수급",
            "group": "macro",
            "role": "observation",
            "value": yen_carry_unwind["score"],
            "unit": "score",
            "weight": 0.0,
            "trend": yen_carry_unwind["trend"],
            "detail": (
                f"USD/JPY {yen_carry_unwind['metrics']['usdjpyLast']:.2f}, 5개 관측치 변화 "
                f"{fmt_pct(yen_carry_unwind['metrics']['usdjpyReturn5ObsPct'])}, VIX "
                f"{yen_carry_unwind['metrics']['vixLast']:.2f}·5개 관측치 "
                f"{fmt_pct(yen_carry_unwind['metrics']['vixReturn5ObsPct'])}, SPX 5개 관측치 "
                f"{fmt_pct(yen_carry_unwind['metrics']['spxReturn5ObsPct'])}. 엔화 급강세·VIX 상승·"
                "SPX 하락의 동시 발생을 보는 연구 관찰점수이며 종합점수에는 반영하지 않습니다."
            ),
            "source": "Naver market index: USDJPY; Yahoo Finance: ^VIX, ^GSPC",
        },
        {
            "id": "korea_us_rate_fx_watch",
            "name": "한미 금리차·원화 압력",
            "category": "관찰/금리·외환",
            "group": "macro",
            "role": "observation",
            "value": korea_us_rate_fx["score"],
            "unit": "score",
            "weight": 0.0,
            "trend": korea_us_rate_fx["trend"],
            "detail": (
                f"한국 3년 {korea_us_rate_fx['metrics']['kr3yLast']:.3f}%, 미국 2년 "
                f"{korea_us_rate_fx['metrics']['us2yLast']:.3f}%, 금리차 "
                f"{korea_us_rate_fx['metrics']['rateSpreadLastPctp']:+.3f}%p·20개 관측치 변화 "
                f"{korea_us_rate_fx['metrics']['rateSpreadChange20ObsPctp']:+.3f}%p, USD/KRW "
                f"{fmt_number(korea_us_rate_fx['metrics']['usdkrwLast'])}·20개 관측치 "
                f"{fmt_pct(korea_us_rate_fx['metrics']['usdkrwReturn20ObsPct'])}. 금리차 축소와 원화 약세의 "
                "동시 발생을 보는 연구 관찰점수이며 종합점수에는 반영하지 않습니다."
            ),
            "source": "Naver market index: KR3YT=RR, US2YT=RR; Yahoo Finance: KRW=X",
        },
        {
            "id": "japan_us_rate_spread_watch",
            "name": "미·일 10년 금리차 축소",
            "category": "관찰/금리·외환",
            "group": "macro",
            "role": "observation",
            "value": japan_us_rate_spread["score"],
            "unit": "score",
            "weight": 0.0,
            "trend": japan_us_rate_spread["trend"],
            "detail": (
                f"미국 10년 {japan_us_rate_spread['metrics']['us10yLast']:.3f}%, 일본 10년 "
                f"{japan_us_rate_spread['metrics']['jp10yLast']:.3f}%, 미국-일본 금리차 "
                f"{japan_us_rate_spread['metrics']['rateSpreadLastPctp']:+.3f}%p. "
                f"5개 관측치 변화 {japan_us_rate_spread['metrics']['rateSpreadChange5ObsPctp']:+.3f}%p, "
                f"20개 관측치 변화 {japan_us_rate_spread['metrics']['rateSpreadChange20ObsPctp']:+.3f}%p. "
                "금리차 축소에 따른 달러 캐리 매력 저하와 엔화 강세·자금 환류 가능성을 보는 "
                "연구 관찰점수이며 종합점수에는 반영하지 않습니다."
            ),
            "source": "Naver market index: US10YT=RR, JP10YT=RR",
        },
        {
            "id": "volatility_term_structure_watch",
            "name": "옵션 헤지·변동성 기간구조",
            "category": "관찰/옵션·수급",
            "group": "macro",
            "role": "observation",
            "value": volatility_term_structure["score"],
            "unit": "score",
            "weight": 0.0,
            "trend": volatility_term_structure["trend"],
            "detail": (
                f"VIX {volatility_term_structure['metrics']['vixLast']:.2f}, VIX3M "
                f"{volatility_term_structure['metrics']['vix3mLast']:.2f}, 단기/3개월 비율 "
                f"{volatility_term_structure['metrics']['vixToVix3mRatio']:.3f}, VVIX "
                f"{volatility_term_structure['metrics']['vvixLast']:.2f}·5개 관측치 "
                f"{fmt_pct(volatility_term_structure['metrics']['vvixReturn5ObsPct'])}. "
                "단기 변동성이 3개월 변동성을 웃돌고 VVIX가 함께 오를수록 옵션 헤지 수요와 "
                "딜러 감마 부담이 커진 것으로 봅니다. 직접 델타 헷지 물량은 아니며 종합점수에는 반영하지 않습니다."
            ),
            "source": "Yahoo Finance chart: ^VIX, ^VIX3M, ^VVIX",
        },
        {
            "id": "us_market_breadth_watch",
            "name": "미국 증시 폭 악화",
            "category": "관찰/시장 폭",
            "group": "macro",
            "role": "observation",
            "value": us_market_breadth["score"],
            "unit": "score",
            "weight": 0.0,
            "trend": us_market_breadth["trend"],
            "detail": (
                f"RSP/SPY 20개 관측치 상대성과 "
                f"{fmt_pct(us_market_breadth['metrics']['rspSpyReturn20ObsPct'])}, "
                f"QQEW/QQQ 상대성과 {fmt_pct(us_market_breadth['metrics']['qqewQqqReturn20ObsPct'])}. "
                "동일가중 지수가 시가총액가중 지수보다 약해질 때 하락이 대형주 일부에서 시장 전반으로 "
                "확산된 것으로 봅니다. IPO 자금흡수나 기계적 매도량을 직접 측정하는 값은 아닙니다."
            ),
            "source": "Yahoo Finance chart: RSP, SPY, QQEW, QQQ",
        },
        {
            "id": "broad_reinflation_watch",
            "name": "원자재·농산물 재인플레이션",
            "category": "관찰/물가",
            "group": "macro",
            "role": "observation",
            "value": broad_reinflation["score"],
            "unit": "score",
            "weight": 0.0,
            "trend": broad_reinflation["trend"],
            "detail": (
                f"광의 원자재 DBC 20개 관측치 {fmt_pct(broad_reinflation['metrics']['dbcReturn20ObsPct'])}"
                f"·최근 5개 {fmt_pct(broad_reinflation['metrics']['dbcReturn5ObsPct'])}, 농산물 DBA "
                f"20개 관측치 {fmt_pct(broad_reinflation['metrics']['dbaReturn20ObsPct'])}"
                f"·최근 5개 {fmt_pct(broad_reinflation['metrics']['dbaReturn5ObsPct'])}. "
                "유가 단일 충격이 농산물과 광의 원자재로 번지는지 보는 선물 ETF proxy이며 "
                "종합점수에는 반영하지 않습니다."
            ),
            "source": "Yahoo Finance chart: DBC, DBA",
        },
        {
            "id": "global_ai_semiconductor_stress",
            "name": "글로벌 AI 반도체 스트레스",
            "category": "AI 반도체",
            "group": "ai_semi",
            "value": global_ai["score"],
            "unit": "score",
            "weight": 0.1,
            "trend": global_ai["trend"],
            "detail": (
                f"{global_ai['metrics']['basketSize']}개 글로벌 AI 반도체 basket, SOX {fmt_number(global_ai['metrics']['soxLast'])}, SOX 20일 수익률 "
                f"{fmt_pct(global_ai['metrics']['soxReturn20dPct'])}, NVDA 점수 {global_ai['metrics']['nvdaScore']:.1f}, "
                f"TSM 점수 {global_ai['metrics']['tsmScore']:.1f}"
            ),
            "source": "Yahoo Finance chart: ^SOX, NVDA, TSM, AVGO, AMD, MU, ASML",
        },
        {
            "id": "bigtech_ai_demand_pressure",
            "name": "빅테크 AI 수요 우려",
            "category": "AI 수요",
            "group": "ai_semi",
            "value": bigtech_demand["score"],
            "unit": "score",
            "weight": 0.06,
            "trend": bigtech_demand["trend"],
            "detail": (
                f"Apple {fmt_number(bigtech_demand['metrics']['appleLast'])}, Apple 20일 수익률 "
                f"{fmt_pct(bigtech_demand['metrics']['appleReturn20dPct'])}, 빅테크 바스켓 "
                f"{fmt_pct(bigtech_demand['metrics']['bigtechReturn20dPct'])}, 메모리 공급자 바스켓 "
                f"{fmt_pct(bigtech_demand['metrics']['memorySupplierReturn20dPct'])}, 비용압력 격차 "
                f"{fmt_pct(bigtech_demand['metrics']['costPressureGapPct'])}"
            ),
            "source": "Yahoo Finance chart: AAPL, MSFT, GOOGL, META, AMZN, 005930.KS, 000660.KS, MU",
        },
        {
            "id": "korea_ai_semiconductor_concentration",
            "name": "한국 AI 반도체 쏠림/스트레스",
            "category": "AI 반도체",
            "group": "ai_semi",
            "value": korea_ai["score"],
            "unit": "score",
            "weight": 0.1,
            "trend": korea_ai["trend"],
            "detail": (
                f"{korea_ai['metrics']['basketSize']}개 한국 반도체 basket, 삼성전자 {fmt_number(korea_ai['metrics']['samsungLast'])}, "
                f"SK하이닉스 {fmt_number(korea_ai['metrics']['hynixLast'])}, "
                f"반도체 60일 상대성과 {fmt_pct(korea_ai['metrics']['semiRelative60dPct'])}, "
                f"쏠림점수 {korea_ai['metrics']['crowdingScore']:.1f}"
            ),
            "source": "Yahoo Finance chart: 005930.KS, 000660.KS, 042700.KS, 000990.KS, 058470.KQ, ^KS11",
        },
        {
            "id": "foreign_ownership_pressure",
            "name": "외국인 소진율 이탈 압력",
            "category": "수급",
            "group": "flow",
            "value": foreign_ownership["score"],
            "unit": "score",
            "weight": 0.1,
            "trend": foreign_ownership["trend"],
            "detail": (
                f"대형 메모리 2개사·수급 민감 장비주 한미반도체의 외국인소진율 20일 %p 변화 기준, "
                f"최대 이탈폭 {foreign_ownership['metrics']['max20dDropPctp']:.2f}%p"
            ),
            "source": "Naver Finance chart: 005930, 000660, 042700",
        },
        {
            "id": "trading_activity_heat",
            "name": "거래량 과열/위축 압력",
            "category": "유동성",
            "group": "liquidity",
            "value": trading_activity["score"],
            "unit": "score",
            "weight": 0.07,
            "trend": trading_activity["trend"],
            "detail": trading_activity["detail"],
            **({"volumeBasis": volume_context} if volume_context else {}),
            "source": "Naver Finance chart: 005930, 000660, 042700, 069500, 122630",
        },
        {
            "id": "single_name_semiconductor_leverage",
            "name": "삼성전자·하이닉스 단일종목 레버리지",
            "category": "단일종목/레버리지",
            "group": "overheating",
            "value": single_name_leverage["score"],
            "unit": "score",
            "weight": 0.04,
            "trend": single_name_leverage["trend"],
            "detail": (
                f"삼성전자 {fmt_number(single_name_leverage['metrics']['samsungLast'])}, "
                f"SK하이닉스 {fmt_number(single_name_leverage['metrics']['hynixLast'])}, "
                f"20일 수익률 삼성 {fmt_pct(single_name_leverage['metrics']['samsungReturn20dPct'])}·"
                f"하이닉스 {fmt_pct(single_name_leverage['metrics']['hynixReturn20dPct'])}, "
                f"KOSPI 대비 변동성 배율 삼성 {single_name_leverage['metrics']['samsungVolRatioToKospi']:.2f}x·"
                f"하이닉스 {single_name_leverage['metrics']['hynixVolRatioToKospi']:.2f}x"
            ),
            "source": "Yahoo Finance chart: 005930.KS, 000660.KS, ^KS11",
        },
        {
            "id": "global_credit_proxy_stress",
            "name": "글로벌 신용스프레드 proxy",
            "category": "신용/크레딧",
            "group": "macro",
            "value": global_credit["score"],
            "unit": "score",
            "weight": 0.01,
            "trend": global_credit["trend"],
            "detail": (
                f"HYG/LQD 상대가격 기준, 20일 수익률 {fmt_pct(global_credit['metrics']['return20dPct'])}, "
                f"고점대비 -{global_credit['metrics']['drawdownPct']:.2f}%"
            ),
            "source": "Yahoo Finance chart: HYG, LQD",
        },
        {
            "id": "emerging_market_stress",
            "name": "신흥국 위험선호 스트레스",
            "category": "글로벌",
            "group": "overheating",
            "value": emerging_market["score"],
            "unit": "score",
            "weight": 0.05,
            "trend": emerging_market["trend"],
            "detail": (
                f"EEM {fmt_number(emerging_market['metrics']['last'])}, 20일 수익률 "
                f"{fmt_pct(emerging_market['metrics']['return20dPct'])}, 고점대비 "
                f"-{emerging_market['metrics']['drawdownPct']:.2f}%"
            ),
            "source": "Yahoo Finance chart: EEM",
        },
    ]
    if m7_credit_proxy:
        indicators.append(m7_credit_indicator(m7_credit_proxy))
    european_indicator = france_germany_spread_indicator(market_index_map)
    if european_indicator:
        indicators.append(european_indicator)
    if kb_market_funds:
        indicators.append(kb_market_funds_indicator(kb_market_funds))
    if dram_spot_prices:
        indicators.append(dram_spot_price_indicator(dram_spot_prices))
    return indicators


def update_dashboard(
    series_map,
    fred_map,
    market_index_map,
    indicators,
    m7_credit_proxy=None,
    kb_market_funds=None,
    dram_spot_prices=None,
):
    dashboard = json.loads(DASHBOARD_FILE.read_text(encoding="utf-8"))
    generated_at = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
    as_of = max(
        [point["date"] for series in series_map.values() for point in series[-1:]]
        + [point["date"] for series in fred_map.values() for point in series[-1:]]
        + [point["date"] for series in market_index_map.values() for point in series[-1:]]
    )
    enriched_indicators, group_scores = enrich_indicators(indicators)

    dashboard["metadata"]["asOf"] = as_of
    dashboard["metadata"]["generatedAt"] = generated_at
    dashboard["metadata"]["source"] = (
        "Yahoo Finance, Naver Finance equity/market-index, FRED, and KB Securities OpenAPI endpoints"
    )

    market = next(section for section in dashboard["sections"] if section["id"] == "market")
    market["description"] = (
        "KOSPI/KOSDAQ, 원달러 환율, 글로벌 변동성·금리·크레딧, 미국 신용스프레드·금융여건, "
        "운임 비용-수요 괴리·중국 경기/위안화·원화 환산 에너지 수입비용, "
        "외국인 보유비중, 거래량, "
        "대형 반도체 단일종목 레버리지성 스트레스, 빅테크 AI 수요 우려, "
        "AI 반도체 밸류체인 가격 신호를 표준화한 시장 조기경보 모듈입니다. 엔 캐리 청산, "
        "한미 금리차·원화 압력, 미·일 10년 금리차, 옵션 기간구조, 미국 증시 폭, 국내 신용·예탁금, "
        "M7 공개시장 신용스트레스 프록시, DRAM 현물가격 사이클과 광의 "
        "재인플레이션은 종합점수와 분리한 연구 관찰카드로 제공합니다."
    )
    market["model"]["version"] = "market-risk-v12-dram-spot-observation"
    market["model"]["methodology"] = (
        "각 시계열의 최대 2년 히스토리에서 레벨, 20개 관측치 변화율, 20일 실현변동성, 252일 고점대비 낙폭을 "
        "분위수 점수, z-score 정규분포 변환 점수, median/MAD 기반 robust z-score 변환 점수로 "
        "각각 0~100 표준화합니다. 주간 SCFI는 4개 관측치 변화를 사용하며, 자산군 간 복합지표는 "
        "관측일이 다른 시계열을 미래값 없이 직전 가용값으로 결합합니다. weight 0의 연구 관찰카드는 "
        "점수 흐름만 제공하고 종합점수·위험군 점수·상위 위험지표 집계에서는 제외합니다."
    )
    market["model"]["normalization"] = {
        "percentileWeight": 0.4,
        "zScoreWeight": 0.3,
        "robustZScoreWeight": 0.3,
        "zScoreMapping": "normalCDF",
        "robustZScore": "median/MAD",
        "scoreRange": "0-100",
    }
    market["model"]["riskGroups"] = RISK_GROUPS
    market["model"]["dataSources"] = [
        "Yahoo Finance chart endpoint",
        "Naver Finance chart endpoint",
        "Naver market-index transport, metals, energy, bond, exchange, exchangeWorld endpoints",
        "KOSPI/KOSDAQ price series",
        "USD/KRW, VIX, US 10Y proxy",
        "FRED US 2Y, 10Y-2Y spread, high yield OAS, STLFSI, NFCI",
        "SOX, NVIDIA, TSMC ADR, Broadcom, AMD, Micron, ASML",
        "Apple, Microsoft, Alphabet, Meta Platforms, Amazon",
        "Samsung Electronics, SK hynix, Hanmi Semiconductor, DB HiTek, Leeno Industrial",
        "Naver foreign ownership ratio and trading volume",
        "HYG/LQD credit proxy, EEM emerging market proxy",
        "SCFI, BDTI, BDI, Brent, iron ore, copper, gold, USD/KRW, USD/CNY, USD/JPY, US/JP/KR Treasury yields",
        "VIX3M, VVIX, RSP/SPY, QQEW/QQQ, DBC/DBA observation proxies",
        "M7 adjusted prices, IGIB/LQD/HYG/IEF, OFR FSI, U.S. Treasury yield curve",
        "KB Securities OpenAPI IVA10370 customer deposits, credit balance, receivables, MMF, and Korean money-market rates",
        "TrendForce official DRAM spot session averages stored daily",
    ]
    market["model"]["references"] = [
        {
            "label": "Bank of Korea FSI/FVI composite index approach",
            "url": "https://www.bok.or.kr/portal/bbs/B0000347/view.do?menuNo=201106&nttId=10077975&pageIndex=1",
        },
        {
            "label": "Yahoo Finance chart endpoint",
            "url": "https://query2.finance.yahoo.com/v8/finance/chart/%5EKS11?range=2y&interval=1d",
        },
        {
            "label": "Naver Finance chart endpoint",
            "url": "https://api.finance.naver.com/siseJson.naver?symbol=005930&requestType=1&timeframe=day",
        },
        {
            "label": "Naver transport market indexes",
            "url": "https://stock.naver.com/market/marketindex/transport",
        },
        {
            "label": "Naver metals market indexes",
            "url": "https://stock.naver.com/market/marketindex/metals",
        },
        {
            "label": "Naver energy market indexes",
            "url": "https://stock.naver.com/market/marketindex/energy",
        },
        {
            "label": "Naver bond market indexes",
            "url": "https://stock.naver.com/market/marketindex/bondAndInterest/bond",
        },
        {
            "label": "Naver USD/KRW market index",
            "url": "https://stock.naver.com/marketindex/exchange/FX_USDKRW/price",
        },
        {
            "label": "Naver international FX market indexes",
            "url": "https://stock.naver.com/market/marketindex/exchangeRate/exchangeWorld",
        },
        {
            "label": "FRED high yield OAS",
            "url": "https://fred.stlouisfed.org/series/BAMLH0A0HYM2",
        },
        {
            "label": "FRED financial conditions and stress indices",
            "url": "https://fred.stlouisfed.org/series/NFCI",
        },
        {
            "label": "Cboe VIX product complex and volatility indexes",
            "url": "https://www.cboe.com/tradable-products/vix/",
        },
        {
            "label": "Cboe VIX3M index dashboard",
            "url": "https://www.cboe.com/us/indices/dashboard/VIX3M/",
        },
        {
            "label": "Invesco RSP equal-weight ETF",
            "url": "https://www.invesco.com/us/financial-products/etfs/product-detail?productId=RSP",
        },
        {
            "label": "Invesco commodity ETF overview",
            "url": "https://www.invesco.com/us/en/solutions/invesco-etfs/commodity-investing.html",
        },
        {
            "label": "OFR Financial Stress Index",
            "url": "https://www.financialresearch.gov/financial-stress-index/",
        },
        {
            "label": "U.S. Treasury daily yield curve XML feed",
            "url": "https://home.treasury.gov/treasury-daily-interest-rate-xml-feed",
        },
        {
            "label": "KOFIA FreeSIS market funds history",
            "url": "https://freesis.kofia.or.kr/stat/main.do",
        },
        {
            "label": "KB Securities OpenAPI IVA10370 latest market funds",
            "url": "https://openapi.kbsec.com/apidoc_b2c",
        },
        {
            "label": "TrendForce 공식 DRAM 현물가격",
            "url": "https://www.trendforce.com/price/dram/lpddr_spot",
        },
    ]
    market["m7CreditProxy"] = (
        {
            "name": m7_credit_proxy.get("name"),
            "latest": m7_credit_proxy.get("latest"),
            "members": m7_credit_proxy.get("members"),
            "methodology": m7_credit_proxy.get("methodology"),
            "disclaimer": m7_credit_proxy.get("disclaimer"),
        }
        if m7_credit_proxy
        else None
    )
    market["kbMarketFunds"] = (
        {
            "name": kb_market_funds.get("name"),
            "latest": kb_market_funds.get("latest"),
            "source": kb_market_funds.get("source"),
            "sourceStatus": kb_market_funds.get("sourceStatus"),
            "reconciliation": kb_market_funds.get("reconciliation"),
            "historyDiagnostics": kb_market_funds.get("historyDiagnostics"),
            "methodology": kb_market_funds.get("methodology"),
            "limitations": kb_market_funds.get("limitations"),
        }
        if kb_market_funds
        else None
    )
    market["dramSpotPrices"] = (
        {
            "latest": dram_spot_prices.get("latest"),
            "sources": dram_spot_prices.get("sources"),
            "qualityChecks": dram_spot_prices.get("qualityChecks"),
            "methodology": dram_spot_prices.get("methodology"),
            "limitations": dram_spot_prices.get("limitations"),
        }
        if dram_spot_prices
        else None
    )
    market["groupScores"] = group_scores
    market["indicators"] = enriched_indicators
    market["observationJournal"] = build_observation_journal(enriched_indicators)
    market["actions"] = [
        "scripts/update_market_risk.py를 일 단위로 실행해 data/risk-dashboard.json과 market-risk-snapshot.json을 갱신합니다.",
        "점수 75 이상 또는 핵심 지표 2개 이상 경고 시 투자위원회 보고 대상을 자동 지정합니다.",
        "연구 관찰카드는 OOS 개선이 확인되기 전까지 종합점수와 고위험 지표 수에 포함하지 않습니다.",
        "M7 Credit Stress Proxy는 실제 CDS가 아니며 데이터 품질과 선행성을 검증한 뒤에만 가중 승격합니다.",
        "국내 신용·예탁금 관찰카드는 FreeSIS 5년 원장과 KB 최종일을 대조하고 OOS 검증 전에는 가중치 0을 유지합니다.",
        "DRAM 현물가격은 TrendForce 공식 최신값만 일별 적재하며, 공식 관측 21개 전에는 점수를 산출하지 않습니다.",
        "시장 의견의 완화·반등 전망은 점수에 선반영하지 않고 실제 가격·금리·기간구조의 확인 신호로 검증합니다.",
        "운영 배포에서는 Yahoo/Naver proxy를 KRX, 한국은행 ECOS, 금융투자협회, 내부 포지션/외국인 수급 데이터로 교체할 수 있습니다.",
    ]

    DASHBOARD_FILE.write_text(json.dumps(dashboard, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_snapshot(
    series_map,
    naver_map,
    fred_map,
    market_index_map,
    market_index_statuses,
    indicators,
    yahoo_fetch_statuses,
    m7_credit_proxy=None,
    kb_market_funds=None,
    dram_spot_prices=None,
    domestic_price_reconciliations=None,
):
    enriched_indicators, group_scores = enrich_indicators(indicators)
    snapshot = {
        "generatedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "source": "Yahoo Finance, Naver Finance, FRED, KOFIA FreeSIS, and KB Securities OpenAPI endpoints",
        "domesticPriceReconciliations": domestic_price_reconciliations or [],
        "yahooSymbols": {
            key: {
                "symbol": config["symbol"],
                "label": config["label"],
                "lastDate": series_map[key][-1]["date"],
                "lastClose": round(series_map[key][-1]["close"], 4),
                "observations": len(series_map[key]),
                "fetchStatus": yahoo_fetch_statuses.get(key, "yahoo"),
                "source": yahoo_snapshot_source(yahoo_fetch_statuses.get(key, "yahoo")),
            }
            for key, config in TICKERS.items()
        },
        "naverSymbols": {
            key: {
                "symbol": config["symbol"],
                "label": config["label"],
                "lastDate": naver_map[key][-1]["date"],
                "lastClose": round(naver_map[key][-1]["close"], 4),
                "lastVolume": naver_map[key][-1]["volume"],
                "lastForeignOwnership": naver_map[key][-1]["foreignOwnership"],
                "lastCloseSource": naver_map[key][-1].get("closeSource", "Naver Finance"),
                "originalLastClose": naver_map[key][-1].get("originalClose"),
                "observations": len(naver_map[key]),
            }
            for key, config in NAVER_SYMBOLS.items()
        },
        "fredSeries": {
            key: {
                "seriesId": config["series_id"],
                "label": config["label"],
                "lastDate": fred_map[key][-1]["date"],
                "lastClose": round(fred_map[key][-1]["close"], 4),
                "observations": len(fred_map[key]),
                "fetchSource": (FRED_FETCH_STATUS.get(config["series_id"]) or {}).get("source", "unknown"),
                "fetchStatus": (FRED_FETCH_STATUS.get(config["series_id"]) or {}).get("status", "unknown"),
                "fetchWarning": (FRED_FETCH_STATUS.get(config["series_id"]) or {}).get("warning"),
            }
            for key, config in FRED_SERIES.items()
        },
        "naverMarketIndexes": {
            key: {
                "category": config["category"],
                "symbol": config["symbol"],
                "label": config["label"],
                "frequency": config["frequency"],
                "fetchStatus": market_index_statuses[key],
                "firstDate": market_index_map[key][0]["date"],
                "lastDate": market_index_map[key][-1]["date"],
                "lastClose": round(market_index_map[key][-1]["close"], 4),
                "observations": len(market_index_map[key]),
            }
            for key, config in NAVER_MARKET_INDEXES.items()
        },
        "qualityChecks": {
            "naverUs2yVsFredDgs2": compare_series_quality(
                fred_map["us2y"], market_index_map["us2y_naver"]
            )
        },
        "m7CreditProxy": (
            {
                "latest": m7_credit_proxy.get("latest"),
                "sources": m7_credit_proxy.get("sources"),
            }
            if m7_credit_proxy
            else None
        ),
        "kbMarketFunds": (
            {
                "provider": "금융투자협회 FreeSIS + KB증권 OpenAPI",
                "api": "STATSCU0100000060·0070 + IVA10370",
                "label": "국내 증시주변자금 원장",
                "lastDate": kb_market_funds["latest"].get("date"),
                "retrievedAt": kb_market_funds["latest"].get("retrievedAt"),
                "observations": len(kb_market_funds.get("series") or []),
                "fetchStatus": kb_market_funds.get("fetchStatus") or "direct",
                "scoreStatus": (
                    "history-normalized"
                    if len(kb_market_funds.get("series") or []) >= 60
                    else "bootstrap-observation"
                ),
                "amountUnit": (kb_market_funds.get("source") or {}).get("amountUnit"),
                "firstDate": (kb_market_funds.get("series") or [{}])[0].get("date"),
                "sourceStatus": kb_market_funds.get("sourceStatus"),
                "reconciliation": kb_market_funds.get("reconciliation"),
                "sources": [
                    {
                        "provider": "금융투자협회 FreeSIS",
                        "label": "증시자금·신용공여 일별 원장",
                        "lastDate": kb_market_funds["latest"].get("date"),
                        "observations": len(kb_market_funds.get("series") or []),
                        "fetchStatus": (kb_market_funds.get("sourceStatus") or {}).get(
                            "kofiaHistory", "unknown"
                        ),
                    },
                    {
                        "provider": "KB증권 OpenAPI",
                        "label": "IVA10370 최종일 보강",
                        "lastDate": (
                            (kb_market_funds.get("reconciliation") or {}).get("overlapDate")
                            if (kb_market_funds.get("reconciliation") or {}).get("status")
                            == "failed"
                            else next(
                                (
                                    row.get("date")
                                    for row in reversed(kb_market_funds.get("series") or [])
                                    if "KB Securities OpenAPI"
                                    in (row.get("sourceProviders") or [])
                                ),
                                None,
                            )
                        ),
                        "observations": sum(
                            "KB Securities OpenAPI" in (row.get("sourceProviders") or [])
                            for row in kb_market_funds.get("series") or []
                        ),
                        "fetchStatus": (kb_market_funds.get("sourceStatus") or {}).get(
                            "kbLatest", "unknown"
                        ),
                    },
                ],
            }
            if kb_market_funds
            else None
        ),
        "dramSpotPrices": (
            {
                "provider": "TrendForce 공식 최신값",
                "label": "DRAM 현물가격 사이클",
                "lastDate": dram_spot_prices["latest"].get("date"),
                "firstDate": dram_spot_prices.get("historyStart"),
                "observations": len(dram_spot_prices.get("series") or []),
                "fetchStatus": (dram_spot_prices.get("sources") or {}).get(
                    "officialLatest", {}
                ).get("status", "unknown"),
                "qualityChecks": dram_spot_prices.get("qualityChecks"),
                "sources": dram_spot_prices.get("sources"),
            }
            if dram_spot_prices
            else None
        ),
        "groupScores": group_scores,
        "indicators": enriched_indicators,
    }
    SNAPSHOT_FILE.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def attach_published_comparison(timeseries, indicators, previous_close):
    """가중 구성이 일치할 때만 전일 게시값을 쓰고 과거 일봉은 다시 쓰지 않는다."""
    if previous_close:
        weights = {i["id"]: i["weight"] for i in indicators if i["weight"] > 0}
        prior = previous_close["indicators"]
        if weights == {key: item["weight"] for key, item in prior.items()}:
            timeseries["previousClose"] = previous_close
            current, _ = enrich_indicators(indicators)
            timeseries["changeFromClose"] = round(sum(i["contribution"] for i in current) - previous_close["score"], 2)
    activity = next(i for i in indicators if i["id"] == "trading_activity_heat")
    basis = activity.get("volumeBasis")
    if basis and basis.get("date"):
        points = timeseries["series"][activity["id"]]
        latest = {"date": basis["date"], "value": activity["value"]}
        if points and points[-1]["date"] == latest["date"]:
            points[-1] = latest
        elif not points or points[-1]["date"] < latest["date"]:
            points.append(latest)


def write_timeseries(
    series_map,
    naver_map,
    fred_map,
    market_index_map,
    m7_credit_proxy=None,
    kb_market_funds=None,
    dram_spot_prices=None,
    indicators=None,
    previous_close=None,
):
    timeseries = {
        "generatedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "source": "Yahoo Finance, Naver Finance, FRED, KOFIA FreeSIS, and KB Securities OpenAPI endpoints",
        "window": "recent 120 observations per indicator",
        "unit": "risk score",
        "series": build_timeseries(
            series_map,
            naver_map,
            fred_map,
            market_index_map,
            m7_credit_proxy=m7_credit_proxy,
            kb_market_funds=kb_market_funds,
            dram_spot_prices=dram_spot_prices,
        ),
    }
    if indicators:
        attach_published_comparison(timeseries, indicators, previous_close)
    TIMESERIES_FILE.write_text(json.dumps(timeseries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    if __package__:
        from .market_publication_history import volume_context
    else:
        from market_publication_history import volume_context
    m7_credit_proxy = load_m7_credit_proxy()
    kb_market_funds = load_kb_market_funds()
    dram_spot_prices = load_dram_spot_prices()
    print("Yahoo Finance 시계열을 조회합니다.", flush=True)
    cached_yahoo_map = load_history_yahoo_series_map()
    cached_yahoo_by_symbol = {
        config["symbol"]: cached_yahoo_map.get(key, [])
        for key, config in TICKERS.items()
    }
    yahoo_results = fetch_configured_series(
        TICKERS,
        lambda config: fetch_yahoo_chart_with_fallback(
            config["symbol"],
            cached_yahoo_by_symbol.get(config["symbol"]),
        ),
        max_workers=6,
    )
    series_map = {key: result[0] for key, result in yahoo_results.items()}
    yahoo_fetch_statuses = {key: result[1] for key, result in yahoo_results.items()}
    series_map, domestic_index_statuses = supplement_domestic_index_series(series_map)
    yahoo_fetch_statuses.update(domestic_index_statuses)
    print("Naver 주식·시장지표 시계열을 조회합니다.", flush=True)
    volume_time = datetime.now(KST)
    naver_map = fetch_configured_series(
        NAVER_SYMBOLS, lambda config: fetch_naver_chart(config["symbol"]), max_workers=4
    )
    naver_map, domestic_price_reconciliations = reconcile_domestic_eod_prices(series_map, naver_map)
    market_index_map, market_index_statuses = fetch_naver_market_indexes()
    refresh_naver_crypto_direction_cache()
    print("FRED 금융여건 시계열을 조회합니다.", flush=True)
    fred_map = fetch_configured_series(
        FRED_SERIES, fetch_fred_series_with_fallback, max_workers=3
    )
    series_map, yahoo_fetch_statuses = supplement_yahoo_series_from_market_data(
        series_map,
        yahoo_fetch_statuses,
    )
    update_market_history_cache(series_map, naver_map, fred_map)
    previous_close, volume_basis = volume_context(ROOT, naver_map, volume_time, VOLUME_KEYS)
    indicators = build_indicators(
        series_map,
        naver_map,
        fred_map,
        market_index_map,
        m7_credit_proxy=m7_credit_proxy,
        kb_market_funds=kb_market_funds,
        dram_spot_prices=dram_spot_prices,
        volume_context=volume_basis,
        previous_close=previous_close,
    )
    update_dashboard(
        series_map,
        fred_map,
        market_index_map,
        indicators,
        m7_credit_proxy=m7_credit_proxy,
        kb_market_funds=kb_market_funds,
        dram_spot_prices=dram_spot_prices,
    )
    write_snapshot(
        series_map,
        naver_map,
        fred_map,
        market_index_map,
        market_index_statuses,
        indicators,
        yahoo_fetch_statuses,
        m7_credit_proxy,
        kb_market_funds,
        dram_spot_prices,
        domestic_price_reconciliations,
    )
    write_timeseries(
        series_map,
        naver_map,
        fred_map,
        market_index_map,
        m7_credit_proxy=m7_credit_proxy,
        kb_market_funds=kb_market_funds,
        dram_spot_prices=dram_spot_prices,
        indicators=indicators,
        previous_close=previous_close,
    )
    refresh_market_observations()

    total_weight = sum(indicator["weight"] for indicator in indicators)
    weighted_score = sum(indicator["value"] * indicator["weight"] for indicator in indicators) / total_weight
    print(f"Updated market risk indicators: {round_score(weighted_score)} / 100")
    print(f"Wrote {DASHBOARD_FILE.relative_to(ROOT)}")
    print(f"Wrote {SNAPSHOT_FILE.relative_to(ROOT)}")
    print(f"Wrote {TIMESERIES_FILE.relative_to(ROOT)}")


def refresh_market_observations():
    """관찰 전용 원천은 별도 모듈에서 갱신하고 기존 가중점수는 보존합니다."""
    if __package__:
        from .market_watch import refresh_market_watch
    else:
        from market_watch import refresh_market_watch
    result = refresh_market_watch(sys.modules[__name__])
    print(f"조달·실질금리·원유 관찰 갱신: {result}", flush=True)


def check_fred_api():
    """산출물을 쓰지 않고 FRED API 키와 DGS2 조회를 점검합니다."""
    api_key = load_local_env_value("FRED_API_KEY")
    if not api_key:
        raise SystemExit("FRED_API_KEY가 없습니다. 저장소 .env에 설정하세요.")
    try:
        series = fetch_fred_api_series("DGS2", api_key, lookback_days=180)
    except Exception as exc:
        safe_error = str(exc).replace(api_key, "***")
        raise SystemExit(f"FRED 정식 API 연결 실패: {safe_error}") from None
    latest = series[-1]
    print(
        f"FRED 정식 API 연결 정상: DGS2 {latest['date']} {latest['close']:.4f} "
        f"· 최근 관측치 {len(series)}개"
    )


def parse_args():
    parser = argparse.ArgumentParser(description="시장리스크 데이터를 갱신합니다.")
    parser.add_argument(
        "--refresh-live-only",
        action="store_true",
        help="기존 EOD 캐시는 유지하고 시장지표 최신 스냅샷만 갱신합니다.",
    )
    parser.add_argument(
        "--refresh-observations-only",
        action="store_true",
        help="가중점수 재계산 없이 조달·실질금리 관찰과 유럽 은행주 보조값만 갱신합니다.",
    )
    parser.add_argument(
        "--check-fred-api",
        action="store_true",
        help="FRED_API_KEY와 공식 DGS2 조회만 점검하고 종료합니다.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    if args.check_fred_api:
        check_fred_api()
    elif args.refresh_observations_only:
        refresh_market_observations()
    elif args.refresh_live_only:
        snapshots = refresh_naver_market_index_latest_cache()
        snapshots.update(refresh_naver_crypto_direction_cache())
        labels = ", ".join(
            f"{MARKET_DIRECTION_INDEXES[key]['label']} {snapshot['close']}"
            for key, snapshot in snapshots.items()
            if snapshot.get("isProvisional")
        )
        print(f"시장지표 장중 스냅샷 갱신: {labels or '새 잠정값 없음'}")
    else:
        main()
