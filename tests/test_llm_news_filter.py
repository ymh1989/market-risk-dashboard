import email.utils
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import llm_news_filter as llm_filter
import send_risk_news_digest as digest


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


def ollama_payload(result):
    return {"message": {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)}}


def article(title):
    return digest.Article(
        topic="시장리스크",
        title=title,
        link="https://example.com/news",
        source="Test Wire",
        source_url="https://example.com",
        published_at=datetime(2026, 8, 18, tzinfo=timezone.utc),
        description="short summary",
    )


def test_collect_articles_honors_topic_specific_candidate_limit(monkeypatch):
    published_at = datetime(2026, 9, 11, tzinfo=timezone.utc)

    def fake_fetch(topic, lookback_hours):
        assert lookback_hours == 24
        titles = {
            "KB증권": [
                "KB증권 IPO 주관 실사 논란",
                "KB증권 해외 부동산 투자 손실 확대",
                "KB증권 ELS 불완전판매 제재",
                "KB증권 회사채 유동성 위험 점검",
                "KB증권 신용등급 전망 하향",
            ],
            "시장리스크": [
                "원달러 환율 장중 급등",
                "국채 금리 변동성 확대",
                "코스피 반대매매 증가",
                "회사채 스프레드 상승",
                "단기자금시장 경색 우려",
            ],
        }[topic["name"]]
        return [
            digest.Article(
                topic=topic["name"],
                title=title,
                link=f"https://example.com/{topic['name']}/{index}",
                source="Test Wire",
                source_url="https://example.com",
                published_at=published_at,
            )
            for index, title in enumerate(titles, start=1)
        ]

    monkeypatch.setattr(digest, "fetch_topic_articles", fake_fetch)
    topics = [
        {"name": "KB증권", "query": "KB증권", "topPerTopic": 4},
        {"name": "시장리스크", "query": "시장리스크"},
    ]

    articles = digest.collect_articles(topics, 24, top_per_topic=2, max_items=10)

    assert [item.topic for item in articles] == [
        "KB증권",
        "KB증권",
        "KB증권",
        "KB증권",
        "시장리스크",
        "시장리스크",
    ]

@pytest.mark.parametrize(
    "target_at,state,expected_top,expected_max",
    [
        (datetime(2026, 10, 21, 12, 30, tzinfo=digest.KST), {}, 4, 108),
        (
            datetime(2026, 10, 26, 8, 30, tzinfo=digest.KST),
            {"lastSentAtKst": "2026-10-23 16:10:00 KST"},
            6,
            142,
        ),
    ],
)
def test_default_candidate_budget_covers_every_configured_topic(
    monkeypatch, target_at, state, expected_top, expected_max
):
    for name in (
        "NEWS_DIGEST_TOP_PER_TOPIC",
        "NEWS_DIGEST_MAX_ITEMS",
        "NEWS_DIGEST_CATCHUP_TOP_PER_TOPIC",
        "NEWS_DIGEST_CATCHUP_MAX_ITEMS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NEWS_DIGEST_TIMES", "08:30,12:30,16:10")
    options = digest.scheduled_digest_options(target_at, state=state)
    topics = digest.read_topics(digest.DEFAULT_CONFIG)

    assert len(topics) == 22
    assert options["top_per_topic"] == expected_top
    assert options["max_items"] == expected_max
    candidate_total = sum(
        topic.get("topPerTopic", options["top_per_topic"]) for topic in topics
    )
    assert options["max_items"] >= candidate_total
    for topic in topics:
        if topic["name"].startswith(("KB", "이랜드")):
            assert topic["topPerTopic"] == 8


def test_larger_candidate_pool_delivers_more_without_relaxing_filters(monkeypatch):
    monkeypatch.delenv("NEWS_DIGEST_TOP_PER_TOPIC", raising=False)
    monkeypatch.delenv("NEWS_DIGEST_MAX_ITEMS", raising=False)
    monkeypatch.setenv("NEWS_DIGEST_WALLSTREETCN_ENABLED", "false")
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")
    topics = [{"name": "시장리스크", "query": "시장리스크"}]
    titles = [
        "관광열차 운행 기념 축제 개최",
        "회사채 신용스프레드 확대",
        "회사채 신용스프레드 확대",
        "증권사 자본확충 유상증자 추진",
        "국제유가 상승에 인플레이션 우려",
    ]
    candidates = []
    for index, title in enumerate(titles):
        news = article(title)
        news.link = f"https://example.com/{index}"
        candidates.append(news)
    monkeypatch.setattr(digest, "read_topics", lambda path: topics)
    monkeypatch.setattr(digest, "fetch_topic_articles", lambda *args: candidates)

    class FinanceClassifier:
        threshold = 65

        def classify(self, news):
            relevant = news.title != titles[0]
            return llm_filter.RelevanceResult(
                relevant,
                90 if relevant else 10,
                "Macro / Rates / FX" if relevant else "Irrelevant",
                "",
                "금융 관련성 판정",
            )

    classifier = FinanceClassifier()
    _, old_count = digest.build_digest(top_per_topic=2, classifier=classifier)
    message, new_count = digest.build_digest(classifier=classifier)

    assert old_count == 1
    assert new_count == 3
    assert titles[0] not in message
    assert message.count(titles[1]) == 1


def test_wallstreetcn_live_parser_keeps_chinese_titles_and_bypasses_keywords():
    now = datetime(2026, 9, 2, 3, 0, tzinfo=timezone.utc)
    state = {
        "state": {
            "default": {
                "data": {
                    "lives": [
                        {
                            "id": 1,
                            "display_time": int(now.timestamp()),
                            "title": "日经225指数上涨1%",
                            "content_text": "日本股市走强，日经225指数日内上涨1%。",
                            "uri": "https://wallstreetcn.com/livenews/1",
                        },
                        {
                            "id": 2,
                            "display_time": int(now.timestamp()) - 60,
                            "title": "",
                            "content_text": "WTI原油日内涨幅达1%。布伦特原油同步上涨。",
                            "uri": "https://wallstreetcn.com/livenews/2",
                        },
                        {
                            "id": 3,
                            "display_time": int(now.timestamp()) - 25 * 3600,
                            "title": "过期新闻",
                            "content_text": "不应进入候选。",
                            "uri": "https://wallstreetcn.com/livenews/3",
                        },
                    ]
                }
            }
        }
    }
    page = (
        "<html><script>__SSR__ = "
        + json.dumps(state, ensure_ascii=False)
        + "</script></html>"
    )

    articles = digest.parse_wallstreetcn_live_html(
        page,
        lookback_hours=24,
        max_items=12,
        now=now,
    )

    assert [item.title for item in articles] == [
        "日经225指数上涨1%",
        "WTI原油日内涨幅达1%。",
    ]
    assert all(item.source == digest.WALLSTREETCN_SOURCE for item in articles)
    assert all(item.collection_mode == "source_no_keyword" for item in articles)
    assert digest.normalize_title_for_dedupe("日经225指数上涨1%") == "日经225指数上涨1%"


def test_wallstreetcn_candidates_are_translated_and_non_finance_is_excluded(monkeypatch):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")

    class ChineseClassifier:
        threshold = 65

        def classify(self, news):
            assert news.collection_mode == "source_no_keyword"
            if "足球" in news.title:
                return llm_filter.RelevanceResult(
                    False,
                    8,
                    "Irrelevant",
                    "축구 경기 결과",
                    "비경제·비금융 스포츠 뉴스",
                )
            return llm_filter.RelevanceResult(
                True,
                91,
                "Macro / Rates / FX",
                "일본 10년물 국채금리 3bp 상승",
                "글로벌 금리시장 동향",
            )

    candidates = [
        digest.Article(
            topic=digest.WALLSTREETCN_TOPIC,
            title="日本10年期国债收益率上行3个基点",
            link="https://wallstreetcn.com/livenews/10",
            source=digest.WALLSTREETCN_SOURCE,
            source_url=digest.WALLSTREETCN_SOURCE_URL,
            published_at=datetime(2026, 9, 2, tzinfo=timezone.utc),
            collection_mode="source_no_keyword",
        ),
        digest.Article(
            topic=digest.WALLSTREETCN_TOPIC,
            title="足球联赛公布比赛结果",
            link="https://wallstreetcn.com/livenews/11",
            source=digest.WALLSTREETCN_SOURCE,
            source_url=digest.WALLSTREETCN_SOURCE_URL,
            published_at=datetime(2026, 9, 2, tzinfo=timezone.utc),
            collection_mode="source_no_keyword",
        ),
    ]

    filtered = digest.filter_articles_by_relevance(
        candidates,
        classifier=ChineseClassifier(),
    )
    message = digest.format_digest(filtered, [], 24)

    assert [item.title_ko for item in filtered] == ["일본 10년물 국채금리 3bp 상승"]
    assert "일본 10년물 국채금리 3bp 상승 [CN]</a>" in message
    assert "足球" not in message


def test_build_digest_adds_wallstreetcn_after_domestic_title_exclusions(monkeypatch):
    domestic = article("국내 금융시장 기사")
    wallstreetcn = digest.Article(
        topic=digest.WALLSTREETCN_TOPIC,
        title="澳大利亚10年期国债收益率创多年新高",
        link="https://wallstreetcn.com/livenews/20",
        source=digest.WALLSTREETCN_SOURCE,
        source_url=digest.WALLSTREETCN_SOURCE_URL,
        published_at=datetime(2026, 9, 2, tzinfo=timezone.utc),
        collection_mode="source_no_keyword",
    )
    title_filter_inputs = []

    def fake_title_filter(items):
        title_filter_inputs.append([item.source for item in items])
        return items

    def fake_wallstreetcn_fetch(lookback_hours, max_items):
        assert lookback_hours == 24
        assert max_items == 3
        return [wallstreetcn]

    class FinanceClassifier:
        threshold = 65

        def classify(self, news):
            return llm_filter.RelevanceResult(
                True,
                90,
                "Macro / Rates / FX",
                "호주 10년물 국채금리, 수년 만에 최고",
                "금리시장 동향",
            )

    monkeypatch.setenv("NEWS_DIGEST_WALLSTREETCN_ENABLED", "true")
    monkeypatch.setenv("NEWS_DIGEST_WALLSTREETCN_MAX_ITEMS", "3")
    monkeypatch.setattr(digest, "read_topics", lambda path: [{"name": "시장리스크"}])
    monkeypatch.setattr(
        digest,
        "collect_articles",
        lambda topics, lookback, top_per_topic, max_items: [domestic],
    )
    monkeypatch.setattr(digest, "filter_articles_by_title_exclusions", fake_title_filter)
    monkeypatch.setattr(
        digest,
        "fetch_wallstreetcn_live_articles",
        fake_wallstreetcn_fetch,
    )

    message, count = digest.build_digest(
        config_path="unused",
        classifier=FinanceClassifier(),
    )

    assert title_filter_inputs == [["Test Wire"]]
    assert count == 2
    assert "국내 금융시장 기사" in message
    assert "국내 금융시장 기사 [CN]" not in message
    assert "호주 10년물 국채금리, 수년 만에 최고 [CN]</a>" in message
    assert message.count("[CN]") == 1


def test_ollama_request_is_single_non_thinking_structured_call():
    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse(
            ollama_payload(
                {
                    "relevant": True,
                    "score": 94,
                    "category": "Market Risk / FRTB",
                    "title_ko": "바젤위원회, 주식위험 FRTB 표준방법 개정",
                    "reason": "주식위험 시장리스크 자본 산출기준에 직접 영향을 미침",
                }
            )
        )

    classifier = llm_filter.OllamaNewsClassifier(urlopen=fake_urlopen, timeout_seconds=7)
    result = classifier.classify(
        {
            "title": "Basel Committee revises FRTB standardized approach for equity risk",
            "description": "x" * 2000,
            "source": "BIS",
        }
    )

    request_body = json.loads(captured["request"].data.decode("utf-8"))
    user_content = json.loads(request_body["messages"][1]["content"])
    assert captured["request"].full_url == "http://localhost:11434/api/chat"
    assert captured["timeout"] == 7
    assert request_body["model"] == "qwen3.5:9b-q4_K_M"
    assert request_body["stream"] is False
    assert request_body["think"] is False
    assert request_body["keep_alive"] == "20m"
    assert request_body["options"]["temperature"] == 0
    assert request_body["format"] == llm_filter.RESPONSE_SCHEMA
    assert len(user_content["description"]) == 1500
    assert result.score == 94
    assert result.relevant is True


@pytest.mark.parametrize(
    ("title", "expected_category"),
    [
        (
            "英伟达将以近140亿美元收购Hugging Face",
            "Corporate Finance / Capital Markets",
        ),
        (
            "日本财务大臣：G20无人担忧日本财政状况",
            "Macro / Rates / FX",
        ),
    ],
)
def test_mandatory_ma_and_fiscal_rules_override_false_negative(
    title,
    expected_category,
):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request)
        return FakeResponse(
            ollama_payload(
                {
                    "relevant": False,
                    "score": 20,
                    "category": "Irrelevant",
                    "title_ko": "금융 관련 한국어 제목",
                    "reason": "일반 뉴스로 판단",
                }
            )
        )

    classifier = llm_filter.OllamaNewsClassifier(
        threshold=65,
        urlopen=fake_urlopen,
    )
    result = classifier.classify(
        {"title": title, "description": "", "source": "华尔街见闻"}
    )

    assert result.relevant is True
    assert result.score == 75
    assert result.category == expected_category
    assert len(calls) == 1


def test_sports_team_sale_is_not_forced_into_ma_category():
    news = {
        "title": "샌디에이고 파드리스, 사모펀드에 매각 승인",
        "description": "메이저리그 구단 매각",
    }

    assert llm_filter._mandatory_finance_category(news) == ""


def test_residual_hanja_triggers_one_translation_repair_call():
    responses = [
        ollama_payload(
            {
                "relevant": True,
                "score": 92,
                "category": "Macro / Rates / FX",
                "title_ko": "일본은행 총재와美联储 의장, 통화정책 논의",
                "reason": "중앙은행 통화정책 뉴스",
            }
        ),
        ollama_payload(
            {"title_ko": "일본은행 총재와 미국 연준 의장, 통화정책 논의"}
        ),
    ]
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(json.loads(request.data.decode("utf-8")))
        return FakeResponse(responses.pop(0))

    classifier = llm_filter.OllamaNewsClassifier(urlopen=fake_urlopen)
    result = classifier.classify(
        {
            "title": "日本央行行长与美联储主席讨论货币政策",
            "description": "双方进行了富有成效的讨论。",
            "source": "华尔街见闻",
        }
    )

    assert result.title_ko == "일본은행 총재와 미국 연준 의장, 통화정책 논의"
    assert len(requests) == 2
    assert requests[1]["think"] is False
    assert requests[1]["options"]["temperature"] == 0
    assert requests[1]["format"] == llm_filter.TRANSLATION_REPAIR_SCHEMA
    repair_input = json.loads(requests[1]["messages"][1]["content"])
    assert "current_title_ko" not in repair_input
    assert repair_input["original_title"].startswith("日本央行")


@pytest.mark.parametrize("repaired_title", ["일본은행,下次 회의에서 금리 논의", "", "BOJ rate decision"])
def test_failed_translation_repair_fails_closed(repaired_title):
    responses = [
        ollama_payload(
            {
                "relevant": True,
                "score": 92,
                "category": "Macro / Rates / FX",
                "title_ko": "일본은행,下次 회의에서 금리 논의",
                "reason": "통화정책 뉴스",
            }
        ),
        ollama_payload({"title_ko": repaired_title}),
    ]

    classifier = llm_filter.OllamaNewsClassifier(
        urlopen=lambda request, timeout: FakeResponse(responses.pop(0))
    )

    with pytest.raises(llm_filter.OllamaTranslationError, match="translation repair"):
        classifier.classify(
            {
                "title": "日本央行将在下次会议讨论利率",
                "description": "",
                "source": "华尔街见闻",
            }
        )


def test_batch_finishes_relevance_before_translation_and_skips_bad_article(monkeypatch):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")
    calls = []
    scores = {"기업 대출": 88, "Bond market": 86, "Tennis": 15, "Rate hike": 97, "Equities": 90}

    def fake_urlopen(request, timeout):
        payload = json.loads(request.data)
        item = json.loads(payload["messages"][1]["content"])
        if "title" in item:
            assert "title_ko" not in payload["format"]["properties"]
            title = item["title"]
            calls.append(title)
            return FakeResponse(ollama_payload({
                "score": scores[title], "category": "Macro / Rates / FX",
                "reason": "테스트", "relevant": scores[title] > 65,
            }))
        title = item["original_title"]
        calls.append(title)
        if title == "Rate hike":
            raise TimeoutError("번역 지연")
        if title == "Equities":
            return FakeResponse({"message": {"content": "{"}})
        return FakeResponse(ollama_payload({"title_ko": "채권시장"}))

    client = llm_filter.OllamaNewsClassifier(urlopen=fake_urlopen, retry_seconds=0, max_attempts=2)
    rows = digest.filter_articles_by_relevance([article(title) for title in scores], classifier=client)
    assert calls == [*scores, "Rate hike", "Rate hike", "Equities", "Equities", "Bond market"]
    assert [row.title for row in rows] == ["기업 대출", "Bond market"]
    assert rows[-1].title_ko == "채권시장"


def test_translation_repair_transport_failure_is_not_a_title_quality_error():
    responses = [ollama_payload({
        "relevant": True, "score": 92, "category": "Macro / Rates / FX",
        "title_ko": "일본은행,下次 회의에서 금리 논의", "reason": "통화정책 뉴스",
    })]

    def fake_urlopen(request, timeout):
        if responses:
            return FakeResponse(responses.pop(0))
        raise TimeoutError("model unavailable")

    classifier = llm_filter.OllamaNewsClassifier(urlopen=fake_urlopen, max_attempts=1)
    with pytest.raises(llm_filter.OllamaFilterError) as error:
        classifier.classify({"title": "日本央行将在下次会议讨论利率"})
    assert not isinstance(error.value, llm_filter.OllamaTranslationError)


def test_wm_customer_risk_category_overrides_generic_fund_category():
    classifier = llm_filter.OllamaNewsClassifier(
        threshold=65,
        urlopen=lambda request, timeout: FakeResponse(
            ollama_payload(
                {
                    "relevant": True,
                    "score": 92,
                    "category": "Funds / Asset Management",
                    "title_ko": "레버리지 ETF 투자자 손실 확대",
                    "reason": "투자자 손실이 발생한 금융상품 뉴스",
                }
            )
        ),
    )

    result = classifier.classify(
        {
            "title": "레버리지 ETF 투자자 손실 60%",
            "description": "",
            "source": "Test Wire",
        }
    )

    assert result.category == "WM / Customer Risk"


def test_generic_wm_product_sales_remain_in_funds_category():
    assert (
        llm_filter._priority_category(
            {"title": "목표전환형 랩 판매 10조", "description": ""},
            "Funds / Asset Management",
            True,
        )
        == "Funds / Asset Management"
    )


def test_invalid_ollama_json_fails_closed():
    classifier = llm_filter.OllamaNewsClassifier(
        urlopen=lambda request, timeout: FakeResponse({"message": {"content": "not-json"}})
    )
    with pytest.raises(llm_filter.OllamaFilterError, match="invalid JSON"):
        classifier.classify({"title": "test", "description": "", "source": "test"})


@pytest.mark.parametrize("failure", ["timeout", "http_503"])
def test_ollama_retries_transient_request_failure(monkeypatch, failure):
    calls = []
    sleeps = []

    def fake_urlopen(request, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            if failure == "timeout":
                raise TimeoutError("model is busy")
            raise llm_filter.urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)
        return FakeResponse(ollama_payload({
            "relevant": True, "score": 90, "category": "Macro / Rates / FX",
            "title_ko": "금융시장 동향", "reason": "금융뉴스",
        }))

    monkeypatch.setattr(llm_filter.time, "sleep", sleeps.append)
    classifier = llm_filter.OllamaNewsClassifier(urlopen=fake_urlopen)

    assert classifier.classify(article("금융시장 동향")).relevant is True
    assert calls == [60, 60]
    assert sleeps == [5]


@pytest.mark.parametrize("failure", ["http_400", "invalid_json"])
def test_ollama_does_not_retry_nontransient_failures(monkeypatch, failure):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(timeout)
        if failure == "http_400":
            raise llm_filter.urllib.error.HTTPError(request.full_url, 400, "bad request", {}, None)
        return FakeResponse({"message": {"content": "not-json"}})

    monkeypatch.setattr(llm_filter.time, "sleep", lambda _: pytest.fail("must not retry"))
    classifier = llm_filter.OllamaNewsClassifier(urlopen=fake_urlopen)
    with pytest.raises(llm_filter.OllamaFilterError):
        classifier.classify(article("금융시장 동향"))
    assert len(calls) == 1


def test_ollama_retries_are_bounded(monkeypatch):
    calls = []
    sleeps = []

    def fake_urlopen(request, timeout):
        calls.append(timeout)
        raise TimeoutError("model is unavailable")

    monkeypatch.setattr(llm_filter.time, "sleep", sleeps.append)
    classifier = llm_filter.OllamaNewsClassifier(urlopen=fake_urlopen)
    with pytest.raises(llm_filter.OllamaFilterError, match="2 attempts"):
        classifier.classify(article("금융시장 동향"))
    assert len(calls) == 2
    assert sleeps == [5]


def test_ollama_retry_settings_can_be_overridden_from_environment(monkeypatch):
    monkeypatch.setenv("OLLAMA_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("OLLAMA_REQUEST_MAX_ATTEMPTS", "1")
    monkeypatch.setenv("OLLAMA_REQUEST_RETRY_SECONDS", "0")
    classifier = llm_filter.OllamaNewsClassifier.from_env()
    assert classifier.timeout_seconds == 45
    assert classifier.max_attempts == 1
    assert classifier.retry_seconds == 0


@pytest.mark.parametrize("candidate_count", [5, 76])
def test_circuit_interruption_cannot_deliver_only_first_three_articles(monkeypatch, candidate_count):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")
    monkeypatch.setenv("OLLAMA_MAX_CONSECUTIVE_FAILURES", "2")

    class InterruptedClassifier:
        threshold = 65
        calls = 0

        def classify(self, news):
            self.calls += 1
            if self.calls > 3:
                raise TimeoutError("model is busy")
            return llm_filter.RelevanceResult(
                True, 90, "Macro / Rates / FX", "", "금융뉴스",
            )

    classifier = InterruptedClassifier()
    with pytest.raises(RuntimeError, match=f"selected=3, errors=2, skipped={candidate_count - 5}"):
        digest.filter_articles_by_relevance(
            [article(f"candidate {index}") for index in range(candidate_count)],
            classifier=classifier,
        )
    assert classifier.calls == 5


@pytest.mark.parametrize("has_following_article", [False, True])
def test_consecutive_bad_translations_do_not_cancel_valid_news(monkeypatch, caplog, has_following_article):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")
    monkeypatch.setenv("OLLAMA_MAX_CONSECUTIVE_FAILURES", "2")
    monkeypatch.setattr(digest.LOGGER, "propagate", True)
    titles = ["정상 국내 금융뉴스", "번역 실패 1", "번역 실패 2"]
    if has_following_article:
        titles.append("정상 후속 금융뉴스")
    calls = []

    class Classifier:
        threshold = 75

        def classify(self, news):
            calls.append(news.title)
            if news.title.startswith("번역 실패"):
                raise llm_filter.OllamaTranslationError("incomplete Korean title")
            return llm_filter.RelevanceResult(
                True, 90, "Macro / Rates / FX", news.title, "금융뉴스",
            )

    with caplog.at_level("INFO", logger=digest.LOGGER.name):
        filtered = digest.filter_articles_by_relevance(
            [article(title) for title in titles], classifier=Classifier(),
        )

    assert calls == titles
    assert [item.title for item in filtered] == [title for title in titles if title.startswith("정상")]
    assert "translation_errors=2 circuit_skipped=0" in caplog.text


def test_translation_response_resets_service_failure_streak(monkeypatch):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")
    monkeypatch.setenv("OLLAMA_MAX_CONSECUTIVE_FAILURES", "2")
    outcomes = [TimeoutError("busy"), llm_filter.OllamaTranslationError("bad title"),
                TimeoutError("busy"), llm_filter.RelevanceResult(
                    True, 90, "Macro / Rates / FX", "정상 뉴스", "금융뉴스")]

    class Classifier:
        threshold = 75

        def classify(self, news):
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    filtered = digest.filter_articles_by_relevance(
        [article(f"candidate {index}") for index in range(4)], classifier=Classifier(),
    )
    assert not outcomes
    assert len(filtered) == 1


def test_all_bad_translations_are_not_reported_as_no_matching_news(monkeypatch):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")
    calls = []

    class Classifier:
        threshold = 75

        def classify(self, news):
            calls.append(news.title)
            raise llm_filter.OllamaTranslationError("incomplete Korean title")

    with pytest.raises(RuntimeError, match="News classification failed.*3 errors"):
        digest.filter_articles_by_relevance(
            [article(f"foreign title {index}") for index in range(3)], classifier=Classifier(),
        )
    assert len(calls) == 3


def test_relevance_filter_applies_boolean_and_threshold_and_continues_after_error(monkeypatch):
    monkeypatch.setenv("OLLAMA_MAX_CONSECUTIVE_FAILURES", "2")

    class FakeClassifier:
        threshold = 75

        def __init__(self):
            self.calls = 0

        def classify(self, news):
            self.calls += 1
            if self.calls == 1:
                raise llm_filter.OllamaFilterError("temporary timeout")
            if "Samsung" in news.title:
                return llm_filter.RelevanceResult(False, 18, "Irrelevant", news.title, "일반 기업 뉴스")
            return llm_filter.RelevanceResult(
                True,
                92,
                "Derivatives / Pricing",
                "거래소, KOSPI200 옵션 증거금 산식 변경",
                "옵션 헤지와 증거금에 직접 영향을 미침",
            )

    candidates = [
        article("first request times out"),
        article("Samsung Electronics shares rise 7%"),
        article("Korea Exchange changes margin methodology for KOSPI200 options"),
    ]
    filtered = digest.filter_articles_by_relevance(candidates, classifier=FakeClassifier())

    assert [item.title for item in filtered] == [
        "Korea Exchange changes margin methodology for KOSPI200 options"
    ]
    assert filtered[0].llm_score == 92
    assert filtered[0].llm_category == "Derivatives / Pricing"


def test_all_classifier_timeouts_raise_instead_of_reporting_no_news(monkeypatch):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")
    monkeypatch.setenv("OLLAMA_MAX_CONSECUTIVE_FAILURES", "2")

    class UnavailableClassifier:
        threshold = 65

        def __init__(self):
            self.calls = 0

        def classify(self, news):
            self.calls += 1
            raise TimeoutError("model is busy")

    classifier = UnavailableClassifier()
    with pytest.raises(RuntimeError, match="refusing to report an empty digest"):
        digest.filter_articles_by_relevance(
            [article("KB증권 리스크"), article("금융시장 동향"), article("회사채 발행")],
            classifier=classifier,
        )
    assert classifier.calls == 2


def test_successfully_rejected_candidates_can_still_produce_empty_digest(monkeypatch):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")

    class NonFinancialClassifier:
        threshold = 65

        def classify(self, news):
            return llm_filter.RelevanceResult(False, 0, "Irrelevant", news.title, "비금융 뉴스")

    assert digest.filter_articles_by_relevance(
        [article("일반 스포츠 뉴스")], classifier=NonFinancialClassifier()
    ) == []


def test_foreign_title_is_shown_as_one_linked_korean_headline_without_metadata():
    item = article("Basel Committee proposes changes to market risk capital framework")
    item.llm_category = "Market Risk / FRTB"
    item.title_ko = "바젤위원회, 시장리스크 자본규제 개정안 제시"
    message = digest.format_digest([item], [{"name": "시장리스크"}], 24)

    assert "<b>[Market Risk / FRTB]</b>" in message
    assert '<a href="https://example.com/news">바젤위원회, 시장리스크 자본규제 개정안 제시</a>' in message
    assert "Basel Committee proposes changes to market risk capital framework" not in message
    assert "Test Wire" not in message
    assert "score" not in message.lower()
    assert "reason" not in message.lower()


def test_digest_groups_titles_by_llm_category_once():
    first = article("미국 장기금리 급등")
    first.llm_category = "Macro / Rates / FX"
    second = article("원달러 환율 변동성 확대")
    second.llm_category = "Macro / Rates / FX"
    third = article("증권사 해외법인 실적 개선")
    third.llm_category = "Banking / Securities / Insurance"

    message = digest.format_digest(
        [first, second, third], [{"name": "시장리스크"}], 24
    )

    assert message.count("<b>[Macro / Rates / FX]</b>") == 1
    assert message.count("<b>[Banking / Securities / Insurance]</b>") == 1
    assert "• <a" in message
    assert "Test Wire" not in message
    assert "키워드:" not in message


def test_category_heading_keeps_first_bullet_on_the_next_line():
    item = article("증권사 내부통제 점검")
    item.llm_category = "Banking / Securities / Insurance"

    message = digest.format_digest([item], [{"name": "금융회사"}], 24)

    assert "<b>[Banking / Securities / Insurance]</b>\n• " in message
    assert "<b>[Banking / Securities / Insurance]</b> • " not in message


def test_long_category_split_preserves_line_breaks_and_repeats_heading():
    heading = "<b>[Banking / Securities / Insurance]</b>"
    titles = [f"금융회사 내부통제 점검 기사 {index}" for index in range(12)]
    lines = [heading]
    for index, title in enumerate(titles):
        long_url = f"https://example.com/{index}/" + ("x" * 650)
        lines.append(f'• <a href="{long_url}">{title}</a>')

    chunks = digest.split_message("\n".join(lines))

    assert len(chunks) > 1
    assert all(len(chunk) <= digest.TELEGRAM_LIMIT for chunk in chunks)
    assert all(chunk.startswith(heading + "\n• ") for chunk in chunks)
    assert all(heading + " • " not in chunk for chunk in chunks)
    for title in titles:
        linked_title = f">{title}</a>"
        assert sum(linked_title in chunk for chunk in chunks) == 1


def test_kb_related_titles_are_grouped_in_first_section():
    market = article("미국 장기금리 급등")
    market.llm_category = "Macro / Rates / FX"
    kb_securities = article("이은택 KB증권 이사, 미국 금리 위험 분석")
    kb_securities.llm_category = "Macro / Rates / FX"
    kb_bank = article("국민은행 세무조사 착수")
    kb_bank.llm_category = "Banking / Securities / Insurance"

    message = digest.format_digest(
        [market, kb_securities, kb_bank], [{"name": "시장리스크"}], 24
    )

    assert message.index("<b>[KB금융]</b>") < message.index("<b>[Macro / Rates / FX]</b>")
    kb_section, macro_section = message.split("<b>[Macro / Rates / FX]</b>", 1)
    assert "이은택 KB증권" in kb_section
    assert "국민은행 세무조사" in kb_section
    assert "미국 장기금리 급등" in macro_section
    assert message.count("이은택 KB증권") == 1


def test_relevance_filter_preserves_original_korean_title(monkeypatch):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "enforce")

    class KoreanTitleClassifier:
        threshold = 65

        def classify(self, news):
            return llm_filter.RelevanceResult(
                True,
                92,
                "Macro / Rates / FX",
                "LLM이 바꾼 한국어 제목",
                "금융시장 뉴스",
            )

    original = "미 장기금리 급등, 한국 증시도 긴장"
    filtered = digest.filter_articles_by_relevance(
        [article(original)], classifier=KoreanTitleClassifier()
    )

    assert filtered[0].title == original
    assert filtered[0].title_ko == ""
    assert original in digest.format_digest(filtered, [{"name": "시장리스크"}], 24)


def test_digest_can_show_scheduled_briefing_time():
    item = article("예약 브리핑 테스트")
    item.llm_category = "Operational / Internal Control"
    briefing_time = datetime(2026, 8, 19, 8, 30, tzinfo=digest.KST)

    message = digest.format_digest(
        [item],
        [{"name": "테스트"}],
        24,
        briefing_time=briefing_time,
    )

    assert "2026-08-19 08:30 KST" in message


def test_english_digest_format_identifies_summary_and_sources():
    item = article("US Treasury yields rise")
    item.llm_category = "Macro / Rates / FX"
    item.title_ko = "미국 국채금리 상승"

    message = digest.format_digest(
        [item],
        [{"name": "Reuters Markets"}],
        24,
        heading=digest.ENGLISH_DIGEST_HEADING,
        metadata_lines=(
            f"취합매체: {digest.ENGLISH_SOURCE_LABEL}",
            digest.ENGLISH_PAYWALL_NOTICE,
        ),
    )

    assert message.startswith("<b>🌐 영문뉴스 요약</b>")
    assert "취합매체: Reuters · Bloomberg · Financial Times" in message
    assert "일부 원문은 유료 구독이 필요합니다" in message
    assert "한국어 제목을 참고용으로 확인해 주세요" in message
    assert "미국 국채금리 상승" in message


def test_english_news_is_scheduled_only_for_morning(monkeypatch):
    monkeypatch.setenv("NEWS_DIGEST_ENGLISH_ENABLED", "true")
    monkeypatch.setenv("NEWS_DIGEST_ENGLISH_TIMES", "08:30")
    assert digest.should_send_english_news(
        datetime(2026, 8, 19, 8, 30, tzinfo=digest.KST)
    )
    assert not digest.should_send_english_news(
        datetime(2026, 8, 19, 12, 30, tzinfo=digest.KST)
    )
    assert not digest.should_send_english_news(
        datetime(2026, 8, 19, 16, 10, tzinfo=digest.KST)
    )


def test_direct_publisher_rss_uses_source_override(monkeypatch):
    published = email.utils.format_datetime(datetime.now(timezone.utc))
    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><item>
      <title>Bond yields rise as markets reassess rates</title>
      <description>Investors reprice the policy outlook.</description>
      <link>https://www.bloomberg.com/news/example</link>
      <pubDate>{published}</pubDate>
    </item></channel></rss>""".encode("utf-8")
    captured = {}

    class RssResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self):
            return rss

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        return RssResponse()

    monkeypatch.setattr(digest.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(
        digest,
        "read_blocked_sources",
        lambda: {"domains": [], "sourceNameContainsAny": []},
    )
    topic = {
        "name": "Bloomberg Markets",
        "rssUrl": "https://feeds.bloomberg.com/markets/news.rss",
        "sourceOverride": "Bloomberg",
        "sourceUrl": "https://www.bloomberg.com/markets",
        "sourceMustEqualAny": ["Bloomberg"],
    }

    articles = digest.fetch_topic_articles(topic, 24)

    assert captured["url"] == topic["rssUrl"]
    assert len(articles) == 1
    assert articles[0].source == "Bloomberg"
    assert articles[0].source_url == "https://www.bloomberg.com/markets"
    assert articles[0].description == "Investors reprice the policy outlook."


def test_english_sources_include_reuters_bloomberg_and_financial_times():
    topics = digest.read_topics(ROOT / "config" / "news_digest_english_sources.json")
    by_name = {topic["name"]: topic for topic in topics}
    assert "Reuters Markets" in by_name
    assert by_name["Bloomberg Markets"]["sourceMustEqualAny"] == ["Bloomberg"]
    assert by_name["Financial Times Markets"]["sourceMustEqualAny"] == ["Financial Times"]


def test_english_google_news_rss_uses_separate_locale():
    url = digest.build_rss_url(
        "source:Reuters banks",
        hl="en-US",
        gl="US",
        ceid="US:en",
    )

    assert "hl=en-US" in url
    assert "gl=US" in url
    assert "ceid=US%3Aen" in url
    assert "source%3AReuters" in url


def test_configured_source_block_rejects_inven_domain_and_source_name():
    rules = {
        "domains": ["inven.co.kr"],
        "sourceNameContainsAny": ["인벤", "inven"],
    }
    assert digest.configured_source_block_match(
        "게임 인벤", "https://www.inven.co.kr", "https://news.google.com/item", rules
    ) == "domain:inven.co.kr"
    assert digest.configured_source_block_match(
        "INVEN Global", "", "https://news.google.com/item", rules
    ) == "source:inven"
    assert not digest.configured_source_block_match(
        "연합뉴스", "https://www.yna.co.kr", "https://news.google.com/item", rules
    )


def test_blocked_sources_config_includes_major_korean_communities():
    rules = digest.read_blocked_sources(ROOT / "config" / "news_digest_blocked_sources.json")
    expected_domains = {
        "inven.co.kr",
        "dcinside.com",
        "clien.net",
        "fmkorea.com",
        "ppomppu.co.kr",
        "ruliweb.com",
        "theqoo.net",
        "pann.nate.com",
        "cafe.naver.com",
        "cafe.daum.net",
    }
    assert expected_domains <= set(rules["domains"])


def test_configured_source_block_matches_community_subdomains():
    rules = digest.read_blocked_sources(ROOT / "config" / "news_digest_blocked_sources.json")
    assert digest.configured_source_block_match(
        "디시인사이드", "https://gall.dcinside.com", "https://news.google.com/item", rules
    ) == "domain:dcinside.com"
    assert digest.configured_source_block_match(
        "클리앙", "https://www.clien.net", "https://news.google.com/item", rules
    ) == "domain:clien.net"
    assert digest.configured_source_block_match(
        "네이트판", "https://pann.nate.com", "https://news.google.com/item", rules
    ) == "domain:pann.nate.com"
    assert not digest.configured_source_block_match(
        "연합뉴스", "https://www.yna.co.kr", "https://news.google.com/item", rules
    )


def test_exact_source_filter_is_case_insensitive_and_optional():
    topic = {"sourceMustEqualAny": ["Reuters"]}
    assert digest.article_matches_source_filters(topic, "Reuters")
    assert digest.article_matches_source_filters(topic, "reuters")
    assert not digest.article_matches_source_filters(topic, "Investing.com")
    assert digest.article_matches_source_filters({}, "Any Publisher")


def test_language_filter_allows_foreign_titles_for_llm_but_keeps_blocklist(monkeypatch):
    monkeypatch.setenv("NEWS_DIGEST_KOREAN_WEB_ONLY", "false")
    assert digest.article_matches_language_filters(
        "Basel Committee revises FRTB", "BIS", "https://bis.org", "https://news.google.com/item"
    )
    assert not digest.article_matches_language_filters(
        "Новости рынка", "Example.ru", "https://example.ru", "https://example.ru/item"
    )


def test_prompt_includes_broad_finance_but_rejects_non_financial_noise():
    assert "종합 금융뉴스" in llm_filter.SYSTEM_PROMPT
    assert "금융 관련성을 좁게 해석하지 않는다" in llm_filter.SYSTEM_PROMPT
    assert "시장 등락·전망·중앙은행 발언도" in llm_filter.SYSTEM_PROMPT
    assert "단순 투자손실도" in llm_filter.SYSTEM_PROMPT
    assert "일반 기업의 매출 증가" in llm_filter.SYSTEM_PROMPT
    assert "스포츠 경기·선수·구단" in llm_filter.SYSTEM_PROMPT
    assert "65~74" in llm_filter.SYSTEM_PROMPT
    assert "relevant=false" in llm_filter.SYSTEM_PROMPT
    assert "Macro / Rates / FX" in llm_filter.CATEGORIES
    assert "Corporate Finance / Capital Markets" in llm_filter.CATEGORIES
    assert "Digital Assets / Crypto" in llm_filter.CATEGORIES
    assert "WM / Customer Risk" in llm_filter.CATEGORIES
    assert "WM / Customer Risk를 최우선" in llm_filter.SYSTEM_PROMPT
    assert "중국 한자나 일본 가나" in llm_filter.SYSTEM_PROMPT
    assert "日经225→닛케이225" in llm_filter.SYSTEM_PROMPT
    assert "M&A는 기업이 AI·반도체·기술기업이어도 반드시" in llm_filter.SYSTEM_PROMPT
    assert "재정수지·재정건전성" in llm_filter.SYSTEM_PROMPT
    assert "주가 급락·급등·시간외 급변을 동반한 실적 발표" in llm_filter.SYSTEM_PROMPT
    assert "기업명만으로 포함하지 않는다" in llm_filter.SYSTEM_PROMPT
    assert "홍콩H지수 급락에 ELS 낙인 위험" in llm_filter.SYSTEM_PROMPT
    assert "고객·개인·신용정보 유출" in llm_filter.SYSTEM_PROMPT
    assert "금융 전산장애를 근거 없이 해킹으로 단정하지 않는다" in llm_filter.SYSTEM_PROMPT
    assert "보안업체의 단순 제품 출시·솔루션 홍보" in llm_filter.SYSTEM_PROMPT
    assert "사건과 복구는 Operational / Internal Control" in llm_filter.SYSTEM_PROMPT
    assert len(llm_filter.SAMPLE_CASES) == 29


def test_shadow_mode_keeps_keyword_candidates_when_llm_rejects_or_fails(monkeypatch):
    monkeypatch.setenv("LLM_RELEVANCE_MODE", "shadow")
    monkeypatch.setenv("OLLAMA_MAX_CONSECUTIVE_FAILURES", "2")

    class ShadowClassifier:
        threshold = 75

        def __init__(self):
            self.calls = 0

        def classify(self, news):
            self.calls += 1
            if self.calls == 2:
                raise llm_filter.OllamaFilterError("temporary Ollama failure")
            return llm_filter.RelevanceResult(
                False, 10, "Irrelevant", news.title, "shadow-only rejection"
            )

    candidates = [article("keyword candidate one"), article("keyword candidate two")]
    filtered = digest.filter_articles_by_relevance(candidates, classifier=ShadowClassifier())

    assert [item.title for item in filtered] == [
        "keyword candidate one",
        "keyword candidate two",
    ]


def test_negative_title_keywords_remove_only_configured_noise():
    candidates = [
        article("군포시 공금관리 전수점검…상반기 지출 전건"),
        article("경기도 공공갈등관리 우수사례 선정"),
        article("송성문의 샌디에이고, 사모펀드에 매각 승인"),
        article("샌디에이고 파드리스, 39억달러에 매각"),
        article("신한투자증권, 젠투·라임 관련 WM 신뢰 회복"),
    ]
    exclusions = [
        "군포시 공금관리 전수점검",
        "공공갈등관리 우수사례",
        "송성문의 샌디에이고",
        "샌디에이고 파드리스",
    ]

    filtered = digest.filter_articles_by_title_exclusions(candidates, exclusions=exclusions)

    assert [item.title for item in filtered] == ["신한투자증권, 젠투·라임 관련 WM 신뢰 회복"]


def test_corporate_credit_topic_catches_primary_market_signals_without_generic_sale_noise():
    topics = digest.read_topics(ROOT / "config" / "news_digest_keywords.json")
    topic = next(item for item in topics if item["name"] == "회사채 발행/크레딧")

    for keyword in (
        "미매각",
        "수요예측",
        "발행 철회",
        "차환 부담",
        "스프레드 확대",
        "오버발행",
        "언더발행",
        "오버부킹",
    ):
        assert keyword in topic["query"]

    assert digest.article_matches_topic_filters(
        topic, "건설사 회사채 수요예측서 대규모 미매각"
    )
    assert digest.article_matches_topic_filters(
        topic, "AA급 공모채 오버부킹에 증액 발행"
    )
    assert digest.article_matches_topic_filters(
        topic, "여전채 크레딧 스프레드 확대…차환 부담 커져"
    )
    assert not digest.article_matches_topic_filters(
        topic, "수도권 상가 공개매각 또 미매각"
    )


def test_eland_credit_topic_requires_both_entity_and_default_event_context():
    topics = digest.read_topics(ROOT / "config" / "news_digest_keywords.json")
    topic = next(item for item in topics if item["name"] == "이랜드 크레딧/EOD")

    for keyword in (
        "EOD",
        "기한이익상실",
        "크로스디폴트",
        "재무약정 위반",
        "차환 실패",
        "회사채 미상환",
    ):
        assert keyword in topic["query"]

    assert digest.article_matches_topic_filters(
        topic, "이랜드월드 재무약정 위반으로 EOD 발생 가능성"
    )
    assert digest.article_matches_topic_filters(
        topic, "이랜드리테일 회사채 차환 실패 우려"
    )
    assert not digest.article_matches_topic_filters(
        topic, "이랜드몰 가을 할인전 개최"
    )
    assert not digest.article_matches_topic_filters(
        topic, "글로벌 증시 EOD 데이터 집계 완료"
    )


@pytest.mark.parametrize("title,expected", [
    ("인텔, 실적 전망 부진에 주가 급락…반도체주 동반 약세", True),
    ("INTEL shares plunge after weak revenue guidance", True),
    ("nvidia 가이던스 하향에 시간외 주가 급락", True),
    ("AMD, 어닝쇼크에 주가 폭락", True),
    ("SK 하이닉스, 실적 쇼크에 주가 급락", True),
    ("테슬라 현금흐름 악화에 주가 급락", True),
    ("인텔, 게임 성능 높인 신제품 출시", False),
    ("삼성전자, 분기 매출 증가…제품 판매 호조", False),
    ("인텔, 임직원 기념행사 개최", False),
    ("부동산 가격 급락 우려", False),
])
def test_equity_shock_topic_requires_company_and_market_event(title, expected):
    topic = next(item for item in digest.read_topics(digest.DEFAULT_CONFIG)
                 if item["name"] == "주요 기업 급변/실적 충격")
    assert digest.article_matches_topic_filters(topic, title) is expected


@pytest.mark.parametrize("title,expected", [
    ("S&P 500 급락…변동성 확대", True),
    ("홍콩 H지수 하락에 ELS 녹인 위험 확대", True),
    ("유로스톡스50 급락에 헤지 비용 상승", True),
    ("닛케이225 급락, 엔화 변동성 확대", True),
    ("코스피 200 옵션 헤지 부담 증가", True),
    ("vix 급등…미 증시 변동성 확대", True),
    ("S&P500 ETF 신규 상장 기념 행사", False),
    ("홍콩 관광객 증가", False),
    ("식품 가격 급등", False),
])
def test_underlying_risk_topic_requires_index_or_product_and_risk(title, expected):
    topic = next(item for item in digest.read_topics(digest.DEFAULT_CONFIG)
                 if item["name"] == "주요 지수/ELS 기초자산 위험")
    assert digest.article_matches_topic_filters(topic, title) is expected


def test_existing_market_risk_topic_retains_terms_and_adds_policy_and_fx_shocks():
    topics = digest.read_topics(digest.DEFAULT_CONFIG)
    topic = next(item for item in topics if item["name"] == "시장리스크")
    for keyword in ("시장리스크", "market risk", "증권 리스크", "FOMC", "연준", "BOJ",
                    "한국은행", "미국채", "원달러", "달러엔", "엔 캐리 청산"):
        assert keyword in topic["query"]
    assert digest.article_matches_topic_filters(topic, "증권사 시장리스크 관리체계 개선")
    assert digest.article_matches_topic_filters(topic, "연준 금리 동결에도 미국채 금리 급락")
    assert digest.article_matches_topic_filters(topic, "원달러 환율 급등…엔 캐리 청산 우려")
    assert digest.article_matches_topic_filters(topic, "원달러 급락에 외환시장 변동성 확대")
    assert not digest.article_matches_topic_filters(topic, "한국은행, 청소년 대상 견학 행사 개최")


def test_market_shock_sample_set_preserves_negative_product_examples():
    cases = dict((title, expected) for expected, title in llm_filter.SAMPLE_CASES)
    assert cases["Intel shares plunge after weak revenue guidance and cash flow warning"]
    assert cases["홍콩H지수 급락에 ELS 낙인 위험·헤지 비용 상승"]
    assert not cases["Intel unveils new desktop processor with improved gaming performance"]
    assert not cases["인텔 탑재 노트북 할인 행사…제품 가격 급락"]


@pytest.mark.parametrize("title,expected", [
    ("은행 해킹 의혹에 고객정보 유출 여부 조사", True),
    ("보험사 랜섬웨어 공격으로 보험금 지급 업무 중단", True),
    ("금감원, 카드사 개인정보 유출 관련 제재 착수", True),
    ("증권사 전산장애로 주식 주문 지연…복구 진행", True),
    ("인터넷뱅킹 디도스 공격에 접속 지연", True),
    ("케이뱅크 ddos 공격에 긴급 대응", True),
    ("카카오뱅크 부정 접속 정황 조사", True),
    ("네이버페이 계정탈취 피해 보상 방안 발표", True),
    ("토스 개인정보유출 의혹 부인", True),
    ("새마을금고 침해 사고 후속 점검", True),
    ("금보원, 금융권 사이버공격 경보 발령", True),
    ("금융결제원 전산 장애로 이체 지연", True),
    ("업비트 해킹에 출금 중단", True),
    ("가상자산 거래소 계정 탈취 사건 수사", True),
    ("온라인 게임 계정 해킹…아이템 도난 피해", False),
    ("통신사 개인정보 유출 조사 착수", False),
    ("병원 랜섬웨어로 진료 중단", False),
    ("금융권 보안솔루션 신제품 출시", False),
    ("은행 신규 예금 상품 출시", False),
    ("카드사 가을 할인 행사", False),
])
def test_financial_cyber_topic_requires_financial_entity_and_incident(title, expected):
    topic = next(item for item in digest.read_topics(digest.DEFAULT_CONFIG)
                 if item["name"] == "금융권 해킹/정보유출")
    assert digest.article_matches_topic_filters(topic, title) is expected


def test_financial_cyber_query_covers_incidents_without_nested_search_conditions():
    topic = next(item for item in digest.read_topics(digest.DEFAULT_CONFIG)
                 if item["name"] == "금융권 해킹/정보유출")
    for keyword in ("해킹", "정보유출", "정보 유출", "랜섬웨어", "디도스", "DDoS",
                    "침해사고", "사이버 공격", "전산장애", "부정 접속", "계정 탈취"):
        assert keyword in topic["query"]
    assert "(" not in topic["query"]
    assert topic["titleMustIncludeAny"]
    assert topic["titleMustAlsoIncludeAny"]


@pytest.mark.parametrize("name,entity", [
    ("KB증권 핵심리스크", "KB증권"),
    ("KB금융 핵심리스크", "KB국민은행"),
])
def test_kb_priority_topics_include_cyber_incidents(name, entity):
    topic = next(item for item in digest.read_topics(digest.DEFAULT_CONFIG)
                 if item["name"] == name)
    for event in ("해킹", "고객정보 유출", "랜섬웨어", "디도스", "ddos",
                  "사이버 공격", "전산 장애", "계정 탈취", "부정접속"):
        assert digest.article_matches_topic_filters(topic, f"{entity} {event} 대응")
    assert not digest.article_matches_topic_filters(topic, "게임사 해킹 조사")
    assert topic["topPerTopic"] == 8


def test_cyber_samples_separate_financial_incidents_from_security_marketing():
    cases = dict((title, expected) for expected, title in llm_filter.SAMPLE_CASES)
    assert cases["은행 해킹 의혹에 고객정보 유출 여부 조사"]
    assert cases["증권사 전산장애로 주식 주문 지연…복구 진행"]
    assert cases["금감원, 카드사 개인정보 유출 관련 제재 착수"]
    assert not cases["온라인 게임 계정 해킹…아이템 도난 피해"]
    assert not cases["보안업체, 은행 해킹 막는 새 보안솔루션 출시"]
