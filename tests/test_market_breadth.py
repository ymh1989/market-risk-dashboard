from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from kospi_risk import krx_auth, market_breadth
from kospi_risk.data_loader import load_frame
from kospi_risk.krx_auth import KrxAuthenticationError
from kospi_risk.market_breadth import (
    add_market_state_flags,
    calculate_breadth_metrics,
    calculate_direct_flow_metrics,
    fetch_kospi_breadth,
    fetch_kospi_investor_flows,
    fetch_kospi_index,
    fetch_kospi_program_flows,
    merge_vkospi,
    plot_breadth_dashboard,
    sanity_check_breadth,
    update_breadth_data,
    validate_breadth_quality,
)


def daily_ohlcv(changes: list[float], start_close: int = 10_000) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "종가": [start_close + index * 10 for index in range(len(changes))],
            "등락률": changes,
        },
        index=[f"{index + 1:06d}" for index in range(len(changes))],
    )


def test_fetch_kospi_breadth_skips_holidays_and_continues_after_failure():
    calls: dict[str, int] = {}

    def fetcher(date_key: str) -> pd.DataFrame:
        calls[date_key] = calls.get(date_key, 0) + 1
        if date_key == "20260102":
            return daily_ohlcv([1.2, -0.5, 0.0, np.nan])
        if date_key == "20260105":
            return pd.DataFrame()
        if date_key == "20260106":
            raise RuntimeError("임시 KRX 오류")
        return daily_ohlcv([2.0, 1.0, -1.0, 0.0])

    result = fetch_kospi_breadth(
        "2026-01-02",
        "2026-01-07",
        retries=2,
        sleep_seconds=0,
        ohlcv_fetcher=fetcher,
        sleep_fn=lambda _: None,
    )

    assert result["date"].dt.strftime("%Y-%m-%d").tolist() == ["2026-01-02", "2026-01-07"]
    assert result.iloc[0][["up", "down", "flat", "total"]].tolist() == [1, 1, 1, 3]
    assert calls["20260106"] == 2
    assert result.attrs["empty_dates"] == ["2026-01-05"]
    assert result.attrs["failed_dates"][0]["date"] == "2026-01-06"


@pytest.mark.parametrize("configured", [False, True])
def test_public_statistics_skip_login_at_import_and_request(monkeypatch, capsys, configured):
    keys = ("KRX_ID", "KRX_PW")
    for key in keys:
        if configured:
            monkeypatch.setenv(key, "unused")
        else:
            monkeypatch.delenv(key, raising=False)

    def query(*args, **kwargs):
        assert not any(key in os.environ for key in keys)
        return daily_ohlcv([1, -1, 0])

    def importer(name):
        assert name == "pykrx.stock"
        assert not any(key in os.environ for key in keys)
        print("KRX 로그인 실패: 환경 변수가 설정되지 않았습니다.")
        return SimpleNamespace(
            get_market_ohlcv=query,
            get_index_ohlcv_by_date=query,
            get_market_trading_value_by_date=query,
        )

    monkeypatch.setattr(krx_auth, "import_module", importer)
    monkeypatch.setattr(market_breadth, "_query_program_trading", query)
    frame = fetch_kospi_breadth("2026-12-28", "2026-12-28", sleep_seconds=0, retries=1)
    assert frame.iloc[0]["total"] == 3
    assert len(market_breadth._default_index_fetcher("20261228", "20261228")) == 3
    assert len(market_breadth._default_investor_flow_fetcher("20261228", "20261228")) == 3
    assert len(market_breadth._default_program_flow_fetcher("20261228")) == 3
    assert "로그인 실패" not in capsys.readouterr().out
    assert all(os.getenv(key) == ("unused" if configured else None) for key in keys)


def test_public_query_restores_environment_after_error(monkeypatch):
    monkeypatch.setenv("KRX_ID", "original")
    monkeypatch.delenv("KRX_PW", raising=False)
    monkeypatch.setattr(krx_auth, "import_module", lambda name: SimpleNamespace())
    with pytest.raises(TimeoutError):
        with krx_auth.public_stock():
            assert "KRX_ID" not in os.environ
            raise TimeoutError()
    assert os.getenv("KRX_ID") == "original"
    assert "KRX_PW" not in os.environ


@pytest.mark.parametrize("kind", ["breadth", "index", "investor", "program"])
def test_authentication_failure_is_never_retried(kind):
    calls = []

    def failed(*args):
        calls.append(args)
        raise KrxAuthenticationError("password_change_required")

    kwargs = {"retries": 3, "sleep_fn": lambda _: pytest.fail("인증 오류 재시도 금지")}
    with pytest.raises(KrxAuthenticationError, match="CD010"):
        if kind == "breadth":
            fetch_kospi_breadth("2026-11-10", "2026-11-11", ohlcv_fetcher=failed, **kwargs)
        elif kind == "index":
            fetch_kospi_index("2026-11-10", "2026-11-11", index_fetcher=failed, **kwargs)
        elif kind == "investor":
            fetch_kospi_investor_flows("2026-11-10", "2026-11-11", investor_flow_fetcher=failed, **kwargs)
        else:
            fetch_kospi_program_flows(["2026-11-10", "2026-11-11"], program_flow_fetcher=failed, **kwargs)
    assert len(calls) == 1


def test_authentication_failure_preserves_cache_and_skips_other_krx_requests(tmp_path):
    path = tmp_path / "breadth.csv"
    metadata_path = tmp_path / "quality.json"
    pd.DataFrame([{
        "date": "2026-11-10", "up": 600, "down": 300, "flat": 40, "total": 940,
        "kospi_close": 5000,
    }]).to_csv(path, index=False)
    calls = []

    def failed(_):
        calls.append(1)
        raise KrxAuthenticationError("password_change_required")

    def forbidden(*_):
        pytest.fail("인증 실패 뒤 다른 KRX 원천을 재조회하면 안 됩니다")

    frame = update_breadth_data(
        path, end_date="2026-11-11", metadata_path=metadata_path,
        ohlcv_fetcher=failed, index_fetcher=forbidden,
        investor_flow_fetcher=forbidden, program_flow_fetcher=forbidden,
        sleep_seconds=0,
    )
    assert calls == [1]
    assert frame["date"].tolist() == [pd.Timestamp("2026-11-10")]
    assert frame.loc[0, "kospi_close"] == 5000
    metadata = json.loads(metadata_path.read_text())
    assert metadata["authenticationError"]["code"] == "password_change_required"
    assert metadata["quality"]["status"] == "warning"
    assert "CD010" in metadata["quality"]["reason"]

    # 비밀번호 갱신 후 성공한 다음 실행은 과거 인증 오류를 물려받지 않는다.
    frame = update_breadth_data(
        path, end_date="2026-11-11", metadata_path=metadata_path,
        ohlcv_fetcher=lambda _: daily_ohlcv([1, -1, 0]),
        index_fetcher=lambda *_: pd.DataFrame({"종가": [5100]}, index=["2026-11-11"]),
        fetch_flows=False, sleep_seconds=0,
    )
    assert frame["date"].max() == pd.Timestamp("2026-11-11")
    assert json.loads(metadata_path.read_text())["authenticationError"] is None


def test_first_run_authentication_failure_retains_actionable_error(tmp_path):
    path = tmp_path / "breadth.csv"
    metadata = tmp_path / "quality.json"

    def failed(_):
        raise KrxAuthenticationError("password_change_required")

    with pytest.raises(RuntimeError, match="CD010"):
        update_breadth_data(
            path, start_date="2026-11-11", end_date="2026-11-11",
            metadata_path=metadata, ohlcv_fetcher=failed, sleep_seconds=0,
        )
    assert not path.exists()
    assert json.loads(metadata.read_text())["authenticationError"]["code"] == "password_change_required"


@pytest.mark.parametrize("stage", ["investor", "program"])
def test_flow_authentication_failure_marks_quality_without_new_breadth_dates(tmp_path, stage):
    path = tmp_path / "breadth.csv"
    metadata = tmp_path / "quality.json"
    row = {
        "date": "2026-11-11", "up": 500, "down": 400, "flat": 40,
        "total": 940, "kospi_close": 5000,
    }
    if stage == "program":
        row.update({
            "foreign_net_buy_value": 100, "institution_net_buy_value": -100,
            "financial_investment_net_buy_value": -50, "pension_net_buy_value": -50,
        })
    pd.DataFrame([row]).to_csv(path, index=False)
    calls = []

    def failed(*_):
        calls.append(stage)
        raise KrxAuthenticationError("password_change_required")

    def forbidden(*_):
        pytest.fail("인증 거절 후 후속 요청 금지")

    update_breadth_data(
        path, end_date="2026-11-11", metadata_path=metadata, sleep_seconds=0,
        ohlcv_fetcher=forbidden, index_fetcher=forbidden,
        investor_flow_fetcher=failed if stage == "investor" else forbidden,
        program_flow_fetcher=failed if stage == "program" else forbidden,
    )
    assert calls == [stage]
    state = json.loads(metadata.read_text())
    assert state["authenticationError"]["code"] == "password_change_required"
    assert state["quality"]["status"] == "warning"


def test_fetch_kospi_breadth_preserves_large_cap_context_returns():
    universe = pd.DataFrame(
        {"종가": [70_000, 190_000, 12_000], "등락률": [-1.0, -2.0, 1.5]},
        index=["005930", "000660", "000001"],
    )
    result = fetch_kospi_breadth(
        "2026-01-02",
        "2026-01-02",
        sleep_seconds=0,
        ohlcv_fetcher=lambda _: universe,
        sleep_fn=lambda _: None,
    )

    assert result.loc[0, "samsung_return"] == -0.01
    assert result.loc[0, "hynix_return"] == -0.02


def test_calculate_breadth_metrics_handles_zero_division_and_alignment():
    counts = pd.DataFrame(
        {
            "date": pd.date_range("2026-01-02", periods=6, freq="B"),
            "up": [3, 1, 4, 2, 5, 2],
            "down": [0, 3, 1, 2, 0, 4],
            "flat": [2, 1, 0, 1, 1, 0],
            "total": [999] * 6,
        }
    )
    result = calculate_breadth_metrics(counts)

    assert np.isnan(result.loc[0, "ad_ratio"])
    assert result.loc[0, "breadth_pct"] == 1.0
    assert result.loc[0, "up_ratio"] == 1.0
    assert result.loc[0, "down_ratio"] == 0.0
    assert result.loc[0, "total"] == 5
    assert result["AD_line"].tolist() == [3, 1, 4, 4, 9, 7]
    assert np.isnan(result.loc[3, "AD_ma5"])
    assert result.loc[4, "AD_ma5"] == 4.2


def test_merge_vkospi_is_optional_and_never_fabricates_values():
    breadth = pd.DataFrame(
        {"date": pd.to_datetime(["2026-01-02", "2026-01-05"]), "breadth_pct": [0.2, -0.1]}
    )
    assert "vkospi" not in merge_vkospi(breadth, None).columns

    vkospi = pd.DataFrame({"date": ["2026-01-02", "2026-01-05"], "VKOSPI": [18.0, 20.0]})
    merged = merge_vkospi(breadth, vkospi)
    assert merged["vkospi"].tolist() == [18.0, 20.0]
    assert np.isnan(merged.loc[0, "vkospi_change"])
    assert merged.loc[1, "vkospi_change"] == 20 / 18 - 1


def test_market_state_flags_identify_panic_narrow_rally_and_sector_rotation():
    frame = pd.DataFrame(
        {
            "kospi_return": [0.01, -0.03, 0.002],
            "breadth_pct": [-0.2, -0.7, 0.25],
            "vkospi": [20.0, 25.0, 22.0],
            "vkospi_change": [-0.05, 0.25, -0.12],
            "samsung_return": [0.01, -0.04, -0.01],
            "hynix_return": [0.02, -0.05, -0.02],
        }
    )
    result = add_market_state_flags(frame)

    assert bool(result.loc[0, "narrow_rally"])
    assert bool(result.loc[1, "panic"])
    assert bool(result.loc[2, "sector_rotation"])


def test_fetch_investor_flows_sums_foreign_and_institution_detail():
    raw = pd.DataFrame(
        {
            "금융투자": [100, -200],
            "보험": [20, 30],
            "투신": [-10, 40],
            "사모": [5, -5],
            "은행": [0, 10],
            "기타금융": [2, 3],
            "연기금": [50, 60],
            "외국인": [-300, 500],
            "기타외국인": [-5, 5],
        },
        index=pd.to_datetime(["2026-01-02", "2026-01-05"]),
    )
    result = fetch_kospi_investor_flows(
        "2026-01-02",
        "2026-01-05",
        sleep_seconds=0,
        investor_flow_fetcher=lambda _start, _end: raw,
        sleep_fn=lambda _: None,
    )

    assert result["foreign_net_buy_value"].tolist() == [-305, 505]
    assert result["institution_net_buy_value"].tolist() == [167, -62]
    assert result["financial_investment_net_buy_value"].tolist() == [100, -200]
    assert result["pension_net_buy_value"].tolist() == [50, 60]


def test_fetch_program_flows_uses_total_row_and_continues_after_failure():
    def fetcher(date_key: str) -> pd.DataFrame:
        if date_key == "20260105":
            raise RuntimeError("임시 오류")
        return pd.DataFrame(
            {
                "ITM_TP_NM": ["차익", "비차익", "전체"],
                "NETBID_TRDVAL": ["100", "-1,300", "-1,200"],
            }
        )

    result = fetch_kospi_program_flows(
        pd.to_datetime(["2026-01-02", "2026-01-05"]),
        retries=1,
        sleep_seconds=0,
        program_flow_fetcher=fetcher,
        sleep_fn=lambda _: None,
    )

    assert result["program_net_buy_value"].tolist() == [-1200.0]
    assert result.attrs["failed_dates"][0]["date"] == "2026-01-05"


def test_program_flow_circuit_breaker_stops_source_wide_failures():
    calls = 0

    def failed_fetcher(_: str) -> pd.DataFrame:
        nonlocal calls
        calls += 1
        raise RuntimeError("KRX 제한 응답")

    result = fetch_kospi_program_flows(
        pd.bdate_range("2026-01-02", periods=6),
        retries=1,
        sleep_seconds=0,
        program_flow_fetcher=failed_fetcher,
        sleep_fn=lambda _: None,
    )

    assert result.empty
    assert calls == 3
    assert result.attrs["failed_dates"][-1]["scope"] == "source-circuit-breaker"


def test_direct_flow_pressure_is_trailing_only_with_fixed_weights():
    rows = 70
    frame = pd.DataFrame(
        {
            "date": pd.bdate_range("2025-01-02", periods=rows),
            "foreign_net_buy_value": np.linspace(100, -100, rows),
            "institution_net_buy_value": np.linspace(50, -50, rows),
            "program_net_buy_value": np.linspace(20, -20, rows),
        }
    )
    result = calculate_direct_flow_metrics(frame)
    original_pressure = result.loc[65, "direct_flow_pressure"]

    changed_future = frame.copy()
    changed_future.loc[66:, "foreign_net_buy_value"] = -1_000_000
    changed = calculate_direct_flow_metrics(changed_future)

    assert result.loc[65, "foreign_net_buy_5d"] < 0
    assert result.loc[65, "direct_flow_pressure"] > 90
    assert changed.loc[65, "direct_flow_pressure"] == original_pressure
    assert result.loc[65, "program_sell_pressure"] > 90


@pytest.mark.parametrize("missing", ["foreign", "institution", "program"])
@pytest.mark.parametrize("invalid", [np.nan, np.inf, -np.inf])
def test_direct_flow_pressure_never_reweights_missing_components(missing, invalid):
    frame = pd.DataFrame({
        "date": pd.bdate_range("2025-01-02", periods=80),
        **{f"{prefix}_net_buy_value": np.linspace(100, -100, 80)
           for prefix in ("foreign", "institution", "program")},
    })
    frame.loc[74, f"{missing}_net_buy_value"] = invalid
    result = calculate_direct_flow_metrics(frame)
    assert pd.notna(result.loc[73, "direct_flow_pressure"])
    assert result.loc[74:78, "direct_flow_pressure"].isna().all()
    assert pd.notna(result.loc[79, "direct_flow_pressure"])
    assert result.loc[74:78, f"{missing}_net_buy_5d"].isna().all()


def test_program_only_cannot_become_total_flow_pressure():
    frame = pd.DataFrame({
        "date": pd.bdate_range("2025-01-02", periods=80),
        "program_net_buy_value": np.zeros(80),
    })
    result = calculate_direct_flow_metrics(frame)
    assert result["direct_flow_pressure"].isna().all()
    assert result.iloc[-1]["program_sell_pressure"] == 50


def test_update_breadth_data_only_fetches_dates_after_existing_tail(tmp_path: Path):
    output = tmp_path / "kospi_breadth.parquet"
    metadata = tmp_path / "breadth_quality.json"
    requested_dates: list[str] = []

    def breadth_fetcher(date_key: str) -> pd.DataFrame:
        requested_dates.append(date_key)
        return daily_ohlcv([1, 1, -1, 0, -2])

    def index_fetcher(start_key: str, end_key: str) -> pd.DataFrame:
        dates = pd.bdate_range(pd.Timestamp(start_key), pd.Timestamp(end_key))
        return pd.DataFrame({"종가": np.linspace(2500, 2500 + len(dates) - 1, len(dates))}, index=dates)

    first = update_breadth_data(
        output,
        start_date="2026-01-02",
        end_date="2026-01-05",
        metadata_path=metadata,
        fetch_flows=False,
        sleep_seconds=0,
        ohlcv_fetcher=breadth_fetcher,
        index_fetcher=index_fetcher,
        sleep_fn=lambda _: None,
    )
    assert len(first) == 2
    requested_dates.clear()

    second = update_breadth_data(
        output,
        start_date="2025-01-01",
        end_date="2026-01-07",
        metadata_path=metadata,
        fetch_flows=False,
        sleep_seconds=0,
        ohlcv_fetcher=breadth_fetcher,
        index_fetcher=index_fetcher,
        sleep_fn=lambda _: None,
    )

    assert requested_dates == ["20260106", "20260107"]
    assert len(second) == 4
    assert second["date"].is_monotonic_increasing
    assert second["date"].is_unique
    assert load_frame(output).shape[0] == 4
    payload = json.loads(metadata.read_text(encoding="utf-8"))
    assert payload["lastDate"] == "2026-01-07"
    assert payload["quality"]["status"] == "warning"


def test_update_metadata_serializes_vkospi_merge_flag(tmp_path: Path):
    output = tmp_path / "kospi_breadth.parquet"
    metadata = tmp_path / "breadth_quality.json"

    def index_fetcher(start_key: str, end_key: str) -> pd.DataFrame:
        dates = pd.bdate_range(pd.Timestamp(start_key), pd.Timestamp(end_key))
        return pd.DataFrame({"종가": [2500.0] * len(dates)}, index=dates)

    update_breadth_data(
        output,
        start_date="2026-01-02",
        end_date="2026-01-02",
        vkospi=pd.DataFrame({"date": ["2026-01-02"], "vkospi": [20.0]}),
        metadata_path=metadata,
        fetch_flows=False,
        sleep_seconds=0,
        ohlcv_fetcher=lambda _: daily_ohlcv([1, -1, 0]),
        index_fetcher=index_fetcher,
        sleep_fn=lambda _: None,
    )

    payload = json.loads(metadata.read_text(encoding="utf-8"))
    assert payload["vkospiMerged"] is True


def test_update_backfills_direct_flows_and_reuses_cached_values(tmp_path: Path):
    output = tmp_path / "kospi_breadth.parquet"
    metadata = tmp_path / "breadth_quality.json"
    flow_calls = {"investor": 0, "program": 0}

    def index_fetcher(start_key: str, end_key: str) -> pd.DataFrame:
        dates = pd.bdate_range(pd.Timestamp(start_key), pd.Timestamp(end_key))
        return pd.DataFrame({"종가": [2500.0] * len(dates)}, index=dates)

    def investor_fetcher(start_key: str, end_key: str) -> pd.DataFrame:
        flow_calls["investor"] += 1
        dates = pd.bdate_range(pd.Timestamp(start_key), pd.Timestamp(end_key))
        return pd.DataFrame(
            {
                "금융투자": [10] * len(dates),
                "보험": [0] * len(dates),
                "투신": [0] * len(dates),
                "사모": [0] * len(dates),
                "은행": [0] * len(dates),
                "기타금융": [0] * len(dates),
                "연기금": [20] * len(dates),
                "외국인": [-40] * len(dates),
                "기타외국인": [0] * len(dates),
            },
            index=dates,
        )

    def program_fetcher(_: str) -> pd.DataFrame:
        flow_calls["program"] += 1
        return pd.DataFrame(
            {"ITM_TP_NM": ["전체"], "NETBID_TRDVAL": ["-15"]}
        )

    first = update_breadth_data(
        output,
        start_date="2026-01-02",
        end_date="2026-01-05",
        metadata_path=metadata,
        sleep_seconds=0,
        ohlcv_fetcher=lambda _: daily_ohlcv([1, -1, 0]),
        index_fetcher=index_fetcher,
        investor_flow_fetcher=investor_fetcher,
        program_flow_fetcher=program_fetcher,
        sleep_fn=lambda _: None,
    )
    assert first["foreign_net_buy_value"].tolist() == [-40, -40]
    assert first["institution_net_buy_value"].tolist() == [30, 30]
    assert first["program_net_buy_value"].tolist() == [-15, -15]
    assert flow_calls == {"investor": 1, "program": 2}

    update_breadth_data(
        output,
        start_date="2026-01-02",
        end_date="2026-01-05",
        metadata_path=metadata,
        sleep_seconds=0,
        ohlcv_fetcher=lambda _: daily_ohlcv([1, -1, 0]),
        index_fetcher=index_fetcher,
        investor_flow_fetcher=investor_fetcher,
        program_flow_fetcher=program_fetcher,
        sleep_fn=lambda _: None,
    )
    assert flow_calls == {"investor": 1, "program": 2}
    payload = json.loads(metadata.read_text(encoding="utf-8"))
    assert payload["investorFlowStatus"] == "available"
    assert payload["programFlowStatus"] == "available"


def test_update_writes_failure_metadata_when_every_date_fails(tmp_path: Path):
    output = tmp_path / "kospi_breadth.parquet"
    metadata = tmp_path / "breadth_quality.json"

    def failed_fetcher(_: str) -> pd.DataFrame:
        raise RuntimeError("KRX 연결 실패")

    with np.testing.assert_raises(RuntimeError):
        update_breadth_data(
            output,
            start_date="2026-01-02",
            end_date="2026-01-02",
            metadata_path=metadata,
            fetch_flows=False,
            retries=1,
            sleep_seconds=0,
            ohlcv_fetcher=failed_fetcher,
            sleep_fn=lambda _: None,
        )

    payload = json.loads(metadata.read_text(encoding="utf-8"))
    assert payload["rows"] == 0
    assert payload["quality"]["status"] == "error"
    assert payload["failedDates"][0]["date"] == "2026-01-02"


def test_quality_sanity_flags_and_plots(tmp_path: Path):
    dates = pd.bdate_range("2026-01-02", periods=30)
    counts = pd.DataFrame(
        {
            "date": dates,
            "up": [520 + (index % 15) for index in range(30)],
            "down": [390 - (index % 10) for index in range(30)],
            "flat": [20] * 30,
            "total": [0] * 30,
        }
    )
    frame = calculate_breadth_metrics(counts)
    frame.insert(1, "kospi_close", np.linspace(2500, 2650, len(frame)))
    frame.insert(2, "kospi_return", frame["kospi_close"].pct_change())
    frame = merge_vkospi(frame, pd.DataFrame({"date": dates, "vkospi": np.linspace(24, 17, len(frame))}))
    frame = add_market_state_flags(frame)

    quality = validate_breadth_quality(frame)
    sanity = sanity_check_breadth(
        frame,
        dates[-1],
        {"up": int(frame.iloc[-1]["up"]), "down": int(frame.iloc[-1]["down"])},
    )
    paths = plot_breadth_dashboard(frame, tmp_path / "figures")

    assert quality["status"] == "ok"
    assert sanity["withinTolerance"] is True
    assert len(paths) == 3
    assert all(path.exists() and path.stat().st_size > 1_000 for path in paths)

def test_incremental_failure_preserves_existing_data_and_marks_warning(tmp_path: Path):
    output = tmp_path / "kospi_breadth.parquet"
    metadata = tmp_path / "breadth_quality.json"

    def index_fetcher(start_key: str, end_key: str) -> pd.DataFrame:
        dates = pd.bdate_range(pd.Timestamp(start_key), pd.Timestamp(end_key))
        return pd.DataFrame({"종가": [2500.0] * len(dates)}, index=dates)

    update_breadth_data(
        output,
        start_date="2026-01-02",
        end_date="2026-01-02",
        metadata_path=metadata,
        fetch_flows=False,
        sleep_seconds=0,
        ohlcv_fetcher=lambda _: daily_ohlcv([1, -1, 0]),
        index_fetcher=index_fetcher,
        sleep_fn=lambda _: None,
    )

    preserved = update_breadth_data(
        output,
        end_date="2026-01-05",
        metadata_path=metadata,
        fetch_flows=False,
        retries=1,
        sleep_seconds=0,
        ohlcv_fetcher=lambda _: (_ for _ in ()).throw(RuntimeError("KRX 임시 장애")),
        index_fetcher=index_fetcher,
        sleep_fn=lambda _: None,
    )

    payload = json.loads(metadata.read_text(encoding="utf-8"))
    assert len(preserved) == 1
    assert preserved["date"].max() == pd.Timestamp("2026-01-02")
    assert preserved.attrs["quality"]["status"] == "warning"
    assert payload["quality"]["fetchFailureCount"] == 1
    assert payload["failedDates"][0]["date"] == "2026-01-05"
