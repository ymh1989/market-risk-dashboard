import json
import sys
from datetime import datetime
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import market_briefing_commentary as commentary
import prepare_risk_news_digest as preparation
import send_risk_news_digest as digest


def kst(hour=8, minute=30):
    return datetime(2026, 8, 28, hour, minute, tzinfo=commentary.KST)


def fixture_payloads():
    dates = [
        "2026-08-21",
        "2026-08-24",
        "2026-08-25",
        "2026-08-26",
        "2026-08-27",
        "2026-08-28",
    ]
    def close_series(values):
        return [{"date": date, "close": value} for date, value in zip(dates, values)]

    return {
        "dashboard": {
            "metadata": {
                "asOf": "2026-08-28",
                "generatedAt": "2026-08-28 16:00 KST",
            },
            "sections": [
                {
                    "id": "market",
                    "model": {
                        "thresholds": [
                            {"label": "정상", "min": 0, "max": 35},
                            {"label": "관심", "min": 35, "max": 55},
                            {"label": "주의", "min": 55, "max": 75},
                            {"label": "경고", "min": 75, "max": 101},
                        ]
                    },
                    "indicators": [
                        {
                            "id": "kospi_price_stress",
                            "name": "KOSPI 가격 스트레스",
                            "group": "crash",
                            "value": 80,
                            "weight": 0.5,
                            "contribution": 40,
                            "detail": "KOSPI 3,000, 20일 변동성 +30%",
                        },
                        {
                            "id": "rates_pressure",
                            "name": "글로벌 금리 압력",
                            "group": "macro",
                            "value": 40,
                            "weight": 0.5,
                            "contribution": 20,
                            "detail": "미국 10년 금리 4.5",
                        },
                    ],
                    "groupScores": [
                        {
                            "id": "crash",
                            "label": "Crash Stress",
                            "score": 80,
                            "contribution": 40,
                        },
                        {
                            "id": "macro",
                            "label": "Macro",
                            "score": 40,
                            "contribution": 20,
                        },
                    ],
                }
            ],
        },
        "timeseries": {
            "series": {
                "kospi_price_stress": [
                    {"date": date, "value": 60 + index * 4}
                    for index, date in enumerate(dates)
                ],
                "rates_pressure": [
                    {"date": date, "value": 20 + index * 4}
                    for index, date in enumerate(dates)
                ],
            }
        },
        "breadth": {
            "generatedAt": "2026-08-28 18:30 KST",
            "latest": {
                "date": "2026-08-28",
                "breadthMa5Pct": 12.5,
                "breadthMa20Pct": 4.1,
                "up": 560,
                "down": 320,
                "directFlowPressure": 72.0,
                "foreignNetBuy5dEok": -15000,
                "institutionNetBuy5dEok": 2500,
                "programNetBuy5dEok": -9000,
            },
        },
        "marketHistory": {
            "generatedAt": "2026-08-29 07:31 KST",
            "yahoo": {
                "spx": close_series([100, 101, 102, 103, 104, 103]),
                "sox": close_series([200, 202, 204, 205, 206, 198]),
                "vix": close_series([18, 17, 16, 15.5, 15, 14.5]),
                "us10y": close_series([4.40, 4.42, 4.43, 4.44, 4.45, 4.50]),
                "usdkrw": close_series([1400, 1398, 1396, 1394, 1392, 1390]),
                "kospi": close_series([3000, 3010, 3020, 3030, 3040, 3020]),
                "rsp": close_series([100, 100.5, 101, 101.5, 102, 101.8]),
                "spy": close_series([100, 101, 102, 103, 104, 103]),
            },
        },
        "marketIndexes": {
            "generatedAt": "2026-08-29 07:49 KST",
            "series": {
                "us2y_naver": close_series([4.00, 4.02, 4.04, 4.06, 4.08, 4.15]),
                "brent": close_series([85, 86, 87, 88, 89, 88]),
            },
        },
    }


class FakeResponse:
    def __init__(self, result):
        self.result = result

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return json.dumps(
            {"message": {"content": json.dumps(self.result, ensure_ascii=False)}},
            ensure_ascii=False,
        ).encode("utf-8")


def test_business_day_schedule_only(monkeypatch):
    monkeypatch.setenv("MARKET_COMMENTARY_ENABLED", "true")
    monkeypatch.setenv("MARKET_COMMENTARY_TIMES", "08:30,12:30,16:10")

    assert commentary.should_build_market_commentary(kst(8, 30))
    assert commentary.should_build_market_commentary(kst(12, 30))
    assert commentary.should_build_market_commentary(kst(16, 10))
    assert not commentary.should_build_market_commentary(
        datetime(2026, 8, 29, 8, 30, tzinfo=commentary.KST)
    )


def test_evidence_packet_calculates_score_and_verified_candidates():
    payloads = fixture_payloads()
    packet = commentary.build_evidence_packet(
        payloads["dashboard"],
        payloads["timeseries"],
        payloads["breadth"],
        kst(16, 10),
    )

    assert packet["overall"]["score"] == 60
    assert packet["overall"]["label"] == "주의"
    assert packet["overall"]["changes"]["1w"] == 20
    assert any(row["id"] == "breadth" for row in packet["candidates"])
    assert any(row["id"] == "direct-flow" for row in packet["candidates"])
    assert len(packet["evidenceHash"]) == 16


def test_published_close_anchors_only_daily_and_fills_missing_midday_core():
    data = fixture_payloads()
    data["breadth"]["latest"]["date"] = "2026-08-27"
    data["timeseries"].update(changeFromClose=2.33, previousClose={
        "date": "2026-08-27", "score": 57.67, "indicators": {
            "kospi_price_stress": {"value": 75.34, "contribution": 37.67},
            "rates_pressure": {"value": 40, "contribution": 20},
        }})
    packet = commentary.build_evidence_packet(data["dashboard"], data["timeseries"], data["breadth"],
                                             kst(12, 30), data["marketHistory"], data["marketIndexes"])
    assert packet["overall"]["changes"]["1d"] == 2.33 and packet["overall"]["changes"]["1w"] == 20
    assert any("KOSPI 가격 스트레스 +2.33점" in note for note in packet["notes"])
    assert commentary._mandatory_driver_ids(packet) == {"domestic-index", "domestic-fx"}
    reply = {"driver_ids": ["domestic-index", "overall"], "watch_ids": ["watch:fx"]}
    result = commentary._validate_llm_result(reply, packet)
    assert result["driver_ids"] == ["domestic-index", "domestic-fx", "overall"]
    with pytest.raises(commentary.MarketCommentaryError):
        commentary._validate_llm_result({**reply, "driver_ids": ["domestic-index", "invented"]}, packet)


def test_prior_domestic_close_matching_us_date_does_not_drive_midday_commentary():
    data = fixture_payloads()
    data["breadth"]["latest"].update(date="2026-08-27", vkospi=48.38, up=622, down=246)
    for key in ("spx", "sox"):
        data["marketHistory"]["yahoo"][key].pop()
    data["marketHistory"]["yahoo"]["kospi"][-1]["close"] = 2800
    for series in data["timeseries"]["series"].values():
        series[-2]["value"] = 61
    result = commentary.build_market_commentary(kst(12, 30), payloads=data, force_fallback=True)
    text = result["message"]
    assert "8/27 EOD · 당일 판독 제외" in text and "VKOSPI 48.38 (8/27" in text
    assert "622개" not in text and "72.0점" not in text and "시장 확산은 양호" not in text
    assert "지수 하락에도" in text and "가중 기여 변화" in text
    assert "domestic-fx" in result["selectionAudit"]["selectedDriverIds"]


def test_midday_only_compares_two_observations_of_same_day(monkeypatch):
    data = fixture_payloads()
    monkeypatch.setattr(commentary, "_morning_prices", lambda _: {
        "kospi": {"date": "2026-08-27", "value": 3000},
        "usdkrw": {"date": "2026-08-28", "value": 1400}})
    text = commentary.build_market_commentary(kst(12, 30), payloads=data, force_fallback=True)["message"]
    assert "아침 관측 대비 · 원/달러 -0.71%" in text
    assert "아침 관측 대비 · KOSPI" not in text


def test_small_flows_and_opposing_market_evidence_are_readable():
    assert commentary._format_trillion(-23.2) == "-23.2억원"
    assert commentary._format_trillion(-69635.2) == "-6.96조원"
    assert commentary._format_trillion(None) == "확인 전"
    issue = {"title": "수급", "news": {"status": "direct", "articles": [
        {"id": "a", "publishedAt": "2026-08-28T11:30:00+09:00"}]},
        "analysis": {"status": "cached", "selection": {"articleIds": ["a"], "metricIds": ["foreign", "fx"]}},
        "metrics": [{"id": "foreign", "status": "ok", "asOf": "2026-08-28", "label": "외국인",
                     "riskSign": -1, "change1w": 15600, "deltaUnit": "억원"},
                    {"id": "fx", "status": "ok", "asOf": "2026-08-28", "label": "환율",
                     "riskSign": 1, "change1w": 1, "deltaUnit": "%"}]}
    section = {"issueRadar": {"issues": [issue]}}
    note = commentary._issue_crosscheck(section, "2026-08-28")
    assert "외국인 +1.56조원 (부담 완화)" in note and "환율 +1.00% (부담 확대)" in note
    assert not commentary._issue_crosscheck(section, "2026-08-29")
    issue["news"]["status"] = "failed"
    assert not commentary._issue_crosscheck(section, "2026-08-28")


def test_close_keeps_same_day_breadth_but_excludes_partial_flows():
    data = fixture_payloads()
    data["breadth"]["directFlow"] = {"date": "2026-08-28", "status": "partial"}
    data["els"] = {"generatedAt": "2026-08-28 15:56 KST", "issuanceHedgeMap": {
        "basket": {"opportunityScore": 73.5, "hedgeBurdenScore": 45}}}
    text = commentary.build_market_commentary(kst(16, 10), payloads=data, force_fallback=True)["message"]
    assert "상승 560개" in text and "당일 수급 미확정" in text and "직접 수급 압력" not in text
    assert "발행기회 73.5점 / 헤지부담 45.0점" in text


def test_prior_check_requires_stored_watch_and_complete_current_data(monkeypatch):
    data = fixture_payloads()
    data["breadth"]["series"] = [{"date": "2026-08-27", "directFlowPressure": 48}]
    prior = {"status": "ready", "dataAsOf": "2026-08-27", "selectionAudit": {"selectedWatchIds": ["watch:flow"]}}
    monkeypatch.setattr(commentary, "load_prepared_digest", lambda _: {"marketCommentary": prior})
    monkeypatch.setenv("MARKET_COMMENTARY_TIMES", "16:10")
    result = commentary.build_market_commentary(kst(16, 10), payloads=data, force_fallback=True)
    assert "수급 압력 48.0 → 72.0점" in result["message"]
    assert "watch:flow" in result["selectionAudit"]["selectedWatchIds"]
    data["breadth"]["directFlow"] = {"status": "partial"}
    result = commentary.build_market_commentary(kst(16, 10), payloads=data, force_fallback=True)
    assert "수급 압력 48.0" not in result["message"]


def test_morning_europe_and_credit_have_independent_dates():
    data = fixture_payloads()
    data["marketHistory"]["fred"] = {"us_high_yield_oas": [
        {"date": "2026-08-25", "close": 3.55}, {"date": "2026-08-26", "close": 3.6}]}
    data["marketHistory"]["marketWatchSources"] = {"euro50": {"rows": [
        {"date": "2026-08-26", "close": 100}, {"date": "2026-08-27", "close": 101}]}}
    text = commentary.build_market_commentary(kst(), payloads=data, force_fallback=True)["message"]
    assert "유로스톡스50 추종 ETF 8/27 · +1.0%" in text
    assert "미 HY OAS 8/26 · 360bp (+5bp)" in text


def test_refresh_never_uses_mixed_or_older_publications(monkeypatch):
    prepared = {"runId": "a", "message": "준비본", "dataGeneratedAt": "2026-08-28 11:00 KST"}
    current = {"runId": "a"}
    monkeypatch.setattr(commentary, "_manifest", lambda *_: current)
    assert commentary.refresh_prepared_commentary(prepared, kst(12, 30)) is prepared
    current["runId"] = "b"
    data = fixture_payloads()
    data["pipeline"] = {"current": {"status": "success", "dashboardGeneratedAt": "2026-08-28 12:00 KST"}}
    data["dashboard"]["metadata"]["generatedAt"] = "2026-08-28 12:00 KST"
    data["els"] = {}
    files = {}
    for key, name in commentary.PUBLIC_BRIEFING_FILES.items():
        files[name] = {**data[key], "publication": {"runId": "b"}}
    current["artifacts"] = [{"path": "data/" + name, "sha256": "digest"} for name in files]
    monkeypatch.setattr(commentary, "_public_json", lambda url, name, *args: files[name])
    fresh = commentary.refresh_prepared_commentary(prepared, kst(12, 30))
    assert fresh["runId"] == "b" and fresh["mode"] == "fallback"
    files["kospi-breadth.json"]["publication"]["runId"] = "a"
    stale = commentary.refresh_prepared_commentary(prepared, kst(12, 30))
    assert "최신 게시 확인 불가" in stale["message"] and stale["runId"] == "a"
    files["kospi-breadth.json"]["publication"]["runId"] = "b"
    older = commentary.refresh_prepared_commentary({**prepared, "dataGeneratedAt": "2026-08-28 12:10 KST"}, kst(12, 30))
    assert older["refreshStatus"] == "unverified"


def test_wrong_public_file_hash_is_rejected(monkeypatch):
    monkeypatch.setattr(commentary.urllib.request, "urlopen", lambda *args, **kwargs: FakeResponse({}))
    with pytest.raises(commentary.MarketCommentaryError, match="해시"):
        commentary._public_json("https://example.org", "test.json", "test", 1, "wrong")

def test_morning_commentary_prioritizes_verified_global_market_moves():
    payloads = fixture_payloads()
    packet = commentary.build_evidence_packet(
        payloads["dashboard"],
        payloads["timeseries"],
        payloads["breadth"],
        kst(8, 30),
        payloads["marketHistory"],
        payloads["marketIndexes"],
    )

    assert packet["profileCandidateIds"][:3] == [
        "us-equities",
        "global-vol-rates",
        "fx-energy",
    ]
    global_rates = next(
        row for row in packet["candidates"] if row["id"] == "global-vol-rates"
    )
    assert "미 10년 4.50% · 1일 +5.0bp" in global_rates["text"]
    assert "미 2년 4.15% · 1일 +7.0bp" in global_rates["text"]

    result = commentary.build_market_commentary(
        kst(8, 30),
        payloads=payloads,
        force_fallback=True,
    )

    assert "현재 판정: 주의" in result["message"]
    assert "위험 방향: 1주 악화 +20.0점" in result["message"]
    assert "미국 주가·변동성·금리 혼조" in result["message"]
    assert "<b>판독</b>" in result["message"]
    assert "• 미국 주가, 반도체, 변동성과 금리 방향이 엇갈린 구간" in result["message"]
    assert "• 국내 위험점수 변화와 별개로 성장주 민감도와 환율 전이를 확인할 필요" in result["message"]
    assert "직접 수급 압력" not in result["message"]



def test_morning_commentary_separates_us_equity_date_and_marks_mixed_components():
    payloads = fixture_payloads()
    payloads["dashboard"]["metadata"]["asOf"] = "2026-08-31"
    payloads["breadth"]["latest"]["date"] = "2026-08-31"
    for key, value in {
        "spx": 104.0,
        "sox": 202.0,
        "vix": 14.0,
        "us10y": 4.55,
    }.items():
        payloads["marketHistory"]["yahoo"][key].append(
            {"date": "2026-08-31", "close": value}
        )

    result = commentary.build_market_commentary(
        datetime(2026, 9, 1, 8, 30, tzinfo=commentary.KST),
        payloads=payloads,
        force_fallback=True,
    )

    assert "기준: 8/31 리스크 · 8/31 미국장 EOD" in result["message"]
    assert "시장가격" not in result["message"]
    assert "미국 등가중 (8/28)" in result["message"]
    assert "미 2년 (8/28)" in result["message"]
    assert "미국 주가 최신일" not in result["message"]
    assert "미국 주가 (2026-" not in result["message"]
    assert "변동성·금리 (2026-" not in result["message"]
    assert "2026-08-31" not in result["message"]
    assert "2026-08-28" not in result["message"]
    assert result["message"].count("8/31") == 2
    assert result["message"].count("8/28") == 2


def test_morning_commentary_warns_when_us_equities_lag_risk_date():
    payloads = fixture_payloads()
    payloads["dashboard"]["metadata"]["asOf"] = "2026-08-31"

    result = commentary.build_market_commentary(
        datetime(2026, 9, 1, 8, 30, tzinfo=commentary.KST),
        payloads=payloads,
        force_fallback=True,
    )

    assert "기준: 8/31 리스크 · 8/28 미국장 EOD" in result["message"]
    assert "※ 미국주가 8/28 · 예상 8/31보다 이전" in result["message"]


def test_ollama_commentary_uses_only_vetted_narratives_and_dynamic_ids():
    payloads = fixture_payloads()
    packet = commentary.build_evidence_packet(
        payloads["dashboard"],
        payloads["timeseries"],
        payloads["breadth"],
        kst(12, 30),
        payloads["marketHistory"],
        payloads["marketIndexes"],
    )
    valid = {
        "driver_ids": ["domestic-index", "breadth", "direct-flow"],
        "watch_ids": ["watch:flow"],
    }
    client = commentary.OllamaMarketCommentator(
        urlopen=lambda request, timeout: FakeResponse(valid)
    )

    result = client.generate(packet)
    request = client.request_payload(packet)

    assert result["driver_ids"] == ["domestic-index", "breadth", "direct-flow"]
    assert result["headline"] == "시장 확산은 양호, 외국인·프로그램 수급은 제약"
    assert request["think"] is False
    assert request["options"]["temperature"] == 0
    assert "breadth" in request["format"]["properties"]["driver_ids"]["items"]["enum"]
    assert "narrative_id" not in request["format"]["properties"]
    user_content = request["messages"][1]["content"]
    user_payload = json.loads(user_content)
    domestic = next(
        row for row in user_payload["driver_candidates"]
        if row["id"] == "domestic-index"
    )
    assert user_payload["mandatory_driver_ids"] == ["domestic-index"]
    assert "국내 가격 단기 방향 전환" in domestic["signals"]
    assert domestic["freshness"] == "현재 기준일과 일치"
    assert not any(character in user_content for character in "0123456789")
    assert "priority" not in user_content

    invalid = dict(valid, driver_ids=["unsupported", "breadth"])
    invalid_client = commentary.OllamaMarketCommentator(
        urlopen=lambda request, timeout: FakeResponse(invalid)
    )
    with pytest.raises(commentary.MarketCommentaryError, match="핵심 근거"):
        invalid_client.generate(packet)

    missing_price = {
        "driver_ids": ["breadth", "direct-flow"],
        "watch_ids": ["watch:flow"],
    }
    missing_price_client = commentary.OllamaMarketCommentator(
        urlopen=lambda request, timeout: FakeResponse(missing_price)
    )
    with pytest.raises(commentary.MarketCommentaryError, match="국내 가격"):
        missing_price_client.generate(packet)


def test_fallback_commentary_keeps_all_numbers_in_verified_bullets():
    result = commentary.build_market_commentary(
        kst(16, 10),
        payloads=fixture_payloads(),
        force_fallback=True,
    )

    assert result["status"] == "ready"
    assert result["mode"] == "fallback"
    assert "60.0/100" in result["message"]
    assert "직접 수급 압력 72.0점" in result["message"]
    assert "KOSPI · 3,020.00" in result["message"]
    assert "수치 자동검증" in result["message"]
    assert result["selectionAudit"]["requiredDriverIds"] == ["domestic-index"]
    assert result["selectionAudit"]["requiredCoverage"] is True
    assert result["selectionAudit"]["fallbackAgreement"] == 1.0


def test_missing_domestic_price_selection_falls_back_safely():
    invalid_selection = {
        "driver_ids": ["breadth", "direct-flow"],
        "watch_ids": ["watch:flow"],
    }
    client = commentary.OllamaMarketCommentator(
        urlopen=lambda request, timeout: FakeResponse(invalid_selection)
    )

    result = commentary.build_market_commentary(
        kst(12, 30),
        payloads=fixture_payloads(),
        commentator=client,
    )

    assert result["mode"] == "fallback"
    assert "국내 가격 근거" in result["error"]
    assert "KOSPI · 3,020.00" in result["message"]
    assert result["selectionAudit"]["requiredCoverage"] is True


def test_preparation_caches_commentary_without_blocking_news(monkeypatch, tmp_path):
    target = kst(12, 30)
    monkeypatch.setattr(
        preparation,
        "build_digest",
        lambda **kwargs: ("<b>국내뉴스</b>", 3),
    )
    monkeypatch.setattr(preparation, "should_send_english_news", lambda value: False)
    monkeypatch.setattr(preparation, "should_build_market_commentary", lambda value: True)
    monkeypatch.setattr(
        preparation,
        "build_market_commentary",
        lambda value: {
            "status": "ready",
            "message": "<b>시장 코멘트</b>",
            "mode": "llm",
            "evidenceHash": "abc123",
        },
    )

    payload, prepared = preparation.prepare_for_target(
        target,
        force=True,
        cache_dir=tmp_path,
    )

    assert prepared is True
    assert payload["status"] == "complete"
    assert payload["marketCommentary"]["status"] == "ready"
    assert payload["marketCommentary"]["message"] == "<b>시장 코멘트</b>"


def test_commentary_targets_use_private_finance_channel(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "news-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "news-chat")
    monkeypatch.setenv("MARKET_OPERATIONS_TELEGRAM_BOT_TOKEN", "finance-token")
    monkeypatch.setenv("MARKET_OPERATIONS_TELEGRAM_CHAT_IDS", "finance-chat")
    monkeypatch.delenv("MARKET_COMMENTARY_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("MARKET_COMMENTARY_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("MARKET_COMMENTARY_TELEGRAM_CHAT_IDS", raising=False)

    token, chat_ids = digest.market_commentary_telegram_targets()

    assert token == "finance-token"
    assert chat_ids == ["finance-chat"]
    assert "news-chat" not in chat_ids



def test_send_mode_delivers_commentary_before_news(monkeypatch):
    target = kst(12, 30)
    sent = []
    marked = []

    monkeypatch.setattr(digest, "load_env_file", lambda: None)
    monkeypatch.setattr(digest, "scheduled_state", lambda: {"sentKeys": []})
    monkeypatch.setattr(
        digest,
        "load_prepared_digest",
        lambda value: {
            "targetAtKst": "2026-08-28 12:30 KST",
            "preparedAtKst": "2026-08-28 12:20 KST",
            "domestic": {"status": "ready", "message": "<b>국내뉴스</b>", "articleCount": 3},
            "english": {"status": "not_required"},
            "marketCommentary": {
                "status": "ready",
                "message": "<b>시장 코멘트</b>",
                "mode": "llm",
                "evidenceHash": "abc123",
            },
        },
    )
    monkeypatch.setattr(digest, "should_build_market_commentary", lambda value: True)
    monkeypatch.setattr(digest, "market_commentary_mode", lambda: "send")
    monkeypatch.setattr(digest, "telegram_chat_ids", lambda: ["test-chat"])
    monkeypatch.setattr(
        digest,
        "market_commentary_telegram_targets",
        lambda: ("finance-token", ["finance-chat"]),
    )
    monkeypatch.setattr(
        digest,
        "send_telegram",
        lambda message, token, chat_id: sent.append((message, chat_id)),
    )
    monkeypatch.setattr(digest, "should_send_english_news", lambda value: False)
    monkeypatch.setattr(digest, "should_send_dashboard_cards", lambda value: False)
    monkeypatch.setattr(digest, "mark_scheduled_sent", marked.append)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        digest.sys,
        "argv",
        ["send_risk_news_digest.py", "--recover-scheduled-kst", "2026-08-28 12:30"],
    )

    digest.main()

    assert sent == [
        ("<b>시장 코멘트</b>", "finance-chat"),
        ("<b>국내뉴스</b>", "test-chat"),
    ]
    assert marked == [target]
