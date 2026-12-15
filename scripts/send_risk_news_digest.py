import argparse
import email.utils
import html
import json
import logging
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

from llm_news_filter import OllamaNewsClassifier, OllamaTranslationError
from market_briefing_commentary import (
    build_market_commentary,
    refresh_prepared_commentary,
    market_commentary_mode,
    should_build_market_commentary,
)
from news_business_calendar import is_news_business_day, non_business_day_reason
from news_digest_cache import load_preparation_state, load_prepared_digest
from news_delivery_history import DeliveryHistory, message_articles, without_recent
from news_deduplication import EventDeduper, RecentArticles, has_new_facts, may_compare_event


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "news_digest_keywords.json"
DEFAULT_ENGLISH_CONFIG = ROOT / "config" / "news_digest_english_sources.json"
DEFAULT_TITLE_EXCLUSIONS = ROOT / "config" / "news_digest_title_exclusions.json"
DEFAULT_BLOCKED_SOURCES = ROOT / "config" / "news_digest_blocked_sources.json"
DEFAULT_WALLSTREETCN_URL = "https://wallstreetcn.com/live"
WALLSTREETCN_SOURCE = "华尔街见闻"
WALLSTREETCN_SOURCE_URL = "https://wallstreetcn.com/"
WALLSTREETCN_TOPIC = "WallstreetCN 실시간 시황"
WALLSTREETCN_TITLE_BADGE = "[CN]"
ENGLISH_DIGEST_HEADING = "🌐 영문뉴스 요약"
ENGLISH_SOURCE_LABEL = "Reuters · Bloomberg · Financial Times"
ENGLISH_PAYWALL_NOTICE = (
    "※ FT·Bloomberg 등 일부 원문은 유료 구독이 필요합니다. "
    "한국어 제목을 참고용으로 확인해 주세요."
)
ENV_FILE = ROOT / ".env"
SCHEDULE_STATE_FILE = ROOT / "data" / "news-digest-schedule-state.json"
GOOGLE_NEWS_RSS_URL = "https://news.google.com/rss/search"
TELEGRAM_SEND_URL = "https://api.telegram.org/bot{token}/sendMessage"
USER_AGENT = "Mozilla/5.0 (compatible; market-lab-news-digest/0.1)"
KST = timezone(timedelta(hours=9), "KST")
TELEGRAM_LIMIT = 4096
TITLE_SEQUENCE_THRESHOLD = 0.72
TITLE_TOKEN_OVERLAP_THRESHOLD = 0.62
TITLE_BIGRAM_DICE_THRESHOLD = 0.68
BLOCKED_FOREIGN_DOMAIN_SUFFIXES = (
    ".ru",
    ".su",
    ".by",
    ".рф",
    ".ua",
    ".kz",
    ".uz",
    ".kg",
)
LOGGER = logging.getLogger("market_lab.news_digest")
KB_SECTION_LABEL = "KB금융"
KB_SECTION_TERMS = (
    "kb금융",
    "kb증권",
    "kb국민은행",
    "국민은행",
    "kb자산운용",
    "kb손해보험",
    "kb캐피탈",
    "kb라이프",
    "kb인베스트먼트",
    "kb국민카드",
)


@dataclass
class Article:
    topic: str
    title: str
    link: str
    source: str
    source_url: str
    published_at: datetime
    description: str = ""
    llm_category: str = ""
    title_ko: str = ""
    llm_score: Optional[int] = None
    llm_reason: str = ""
    collection_mode: str = "keyword_prefilter"


def configure_logging():
    level_name = os.environ.get("NEWS_DIGEST_LOG_LEVEL", "INFO").strip().upper()
    level = getattr(logging, level_name, logging.INFO)
    if not LOGGER.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOGGER.addHandler(handler)
        LOGGER.propagate = False
    LOGGER.setLevel(level)


def load_env_file(path=ENV_FILE):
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


def env_int(name, default):
    raw_value = os.environ.get(name)
    if raw_value is None or raw_value == "":
        return default
    try:
        return int(raw_value)
    except ValueError:
        raise SystemExit(f"{name} must be an integer")


def env_bool(name, default):
    raw_value = os.environ.get(name)
    if raw_value is None or raw_value == "":
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "y", "on"}


def read_topics(config_path):
    topics = json.loads(Path(config_path).read_text(encoding="utf-8"))
    if not isinstance(topics, list) or not topics:
        raise SystemExit("news keyword config must be a non-empty list")
    for topic in topics:
        if not topic.get("name") or not (topic.get("query") or topic.get("rssUrl")):
            raise SystemExit("each news config item needs name and either query or rssUrl")
    return topics


def read_title_exclusions(config_path=None):
    configured_path = config_path or os.environ.get(
        "NEWS_DIGEST_TITLE_EXCLUSIONS_CONFIG", str(DEFAULT_TITLE_EXCLUSIONS)
    )
    path = Path(configured_path)
    if not path.exists():
        return []
    exclusions = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(exclusions, list) or not all(isinstance(item, str) for item in exclusions):
        raise SystemExit("news title exclusions config must be a JSON string list")
    return [item.strip() for item in exclusions if item.strip()]


def read_blocked_sources(config_path=None):
    configured_path = config_path or os.environ.get(
        "NEWS_DIGEST_BLOCKED_SOURCES_CONFIG", str(DEFAULT_BLOCKED_SOURCES)
    )
    path = Path(configured_path)
    if not path.exists():
        return {"domains": [], "sourceNameContainsAny": []}
    rules = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rules, dict):
        raise SystemExit("news blocked sources config must be a JSON object")
    normalized = {}
    for key in ("domains", "sourceNameContainsAny"):
        values = rules.get(key, [])
        if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
            raise SystemExit(f"news blocked sources {key} must be a JSON string list")
        normalized[key] = [item.strip() for item in values if item.strip()]
    return normalized


def filter_articles_by_title_exclusions(articles, exclusions=None):
    active_exclusions = exclusions if exclusions is not None else read_title_exclusions()
    normalized_exclusions = [(item, item.casefold()) for item in active_exclusions]
    filtered = []
    for article in articles:
        title_key = article.title.casefold()
        matched = next((raw for raw, key in normalized_exclusions if key in title_key), "")
        if matched:
            LOGGER.info(
                "news_relevance %s",
                json.dumps(
                    {
                        "title": article.title,
                        "keyword_filter_passed": True,
                        "filter": "negative_title_keyword",
                        "matched_exclusion": matched,
                        "delivery_selected": False,
                    },
                    ensure_ascii=False,
                ),
            )
            continue
        filtered.append(article)
    return filtered


def article_matches_topic_filters(topic, title):
    title_filters = topic.get("titleMustIncludeAny", [])
    also_filters = topic.get("titleMustAlsoIncludeAny", [])
    title = title.casefold()
    if title_filters and not any(item.casefold() in title for item in title_filters):
        return False
    if also_filters and not any(item.casefold() in title for item in also_filters):
        return False
    return True


def article_matches_source_filters(topic, source):
    allowed_sources = topic.get("sourceMustEqualAny", [])
    if not allowed_sources:
        return True
    source_key = (source or "").strip().casefold()
    return source_key in {item.strip().casefold() for item in allowed_sources if item.strip()}


def hostname(value):
    if not value:
        return ""
    parsed = urllib.parse.urlparse(value)
    return (parsed.hostname or "").lower()


def domain_like_tokens(value):
    return re.findall(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)+\b", (value or "").lower())


def configured_source_block_match(source, source_url, article_link, rules=None):
    active_rules = rules if rules is not None else read_blocked_sources()
    blocked_domains = {
        item.strip().lower().lstrip(".") for item in active_rules.get("domains", []) if item.strip()
    }
    candidate_hosts = {
        item
        for item in (hostname(source_url), hostname(article_link), *domain_like_tokens(source))
        if item
    }
    for domain in blocked_domains:
        if any(host == domain or host.endswith(f".{domain}") for host in candidate_hosts):
            return f"domain:{domain}"

    source_key = (source or "").casefold()
    for term in active_rules.get("sourceNameContainsAny", []):
        if term.casefold() in source_key:
            return f"source:{term}"
    return ""


def has_hangul(value):
    return bool(re.search(r"[가-힣]", value or ""))


def has_cyrillic(value):
    return bool(re.search(r"[\u0400-\u04ff]", value or ""))


def is_blocked_host(host):
    if not host:
        return False
    return any(host == suffix.removeprefix(".") or host.endswith(suffix) for suffix in BLOCKED_FOREIGN_DOMAIN_SUFFIXES)


def is_blocked_foreign_source(title, source, source_url, article_link):
    source_host = hostname(source_url)
    link_host = hostname(article_link)
    domain_tokens = domain_like_tokens(source)
    combined = " ".join(item for item in [title, source, source_host, link_host] if item)
    if has_cyrillic(combined):
        return True
    if is_blocked_host(source_host) or is_blocked_host(link_host):
        return True
    return any(is_blocked_host(token) for token in domain_tokens)


def article_matches_language_filters(title, source, source_url, article_link):
    if is_blocked_foreign_source(title, source, source_url, article_link):
        return False
    if env_bool("NEWS_DIGEST_KOREAN_WEB_ONLY", False) and not has_hangul(title):
        return False
    return True


def build_rss_url(query, hl="ko", gl="KR", ceid="KR:ko", lookback_hours=24):
    lookback_days = max(1, math.ceil(max(1, lookback_hours) / 24))
    params = {
        "q": f"({query}) when:{lookback_days}d",
        "hl": hl,
        "gl": gl,
        "ceid": ceid,
    }
    return f"{GOOGLE_NEWS_RSS_URL}?{urllib.parse.urlencode(params)}"


def text_or_empty(element, name):
    child = element.find(name)
    return child.text.strip() if child is not None and child.text else ""


def parse_published_at(value):
    if not value:
        return datetime.now(timezone.utc)
    parsed = email.utils.parsedate_to_datetime(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def clean_article_title(title, source):
    cleaned = html.unescape(title).strip()
    source = html.unescape(source).strip()
    if source and cleaned.endswith(f" - {source}"):
        cleaned = cleaned[: -(len(source) + 3)].strip()
    return cleaned


def clean_article_description(description):
    without_tags = re.sub(r"<[^>]+>", " ", description or "")
    cleaned = re.sub(r"\s+", " ", html.unescape(without_tags)).strip()
    return cleaned[:1500]


def normalize_title_for_dedupe(title):
    normalized = html.unescape(title).casefold()
    normalized = normalized.replace("↑", "상승").replace("↓", "하락")
    normalized = re.sub(r"\s+", " ", normalized)
    normalized = re.sub(r"[\u2018\u2019'\"\u201c\u201d“”]", "", normalized)
    normalized = re.sub(r"\s+[-|]\s+[^-|]{1,40}$", "", normalized)
    normalized = re.sub(r"[^0-9a-z가-힣\u3400-\u9fff .+%\-]+", "", normalized)
    return normalized.strip()


def title_tokens(title_key):
    return {token for token in title_key.split() if len(token) >= 2}


def title_bigrams(title_key):
    compact = title_key.replace(" ", "")
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[index : index + 2] for index in range(len(compact) - 1)}


def is_similar_title(left, right):
    if left == right:
        return True
    if has_new_facts(left, right) or has_new_facts(right, left):
        return False
    if not may_compare_event(left, right) or not may_compare_event(right, left):
        return False
    if len(left) >= 12 and len(right) >= 12 and (left in right or right in left):
        return True

    sequence_ratio = SequenceMatcher(None, left, right).ratio()
    if sequence_ratio >= TITLE_SEQUENCE_THRESHOLD:
        return True

    left_tokens = title_tokens(left)
    right_tokens = title_tokens(right)
    if left_tokens and right_tokens:
        token_overlap = len(left_tokens & right_tokens) / min(len(left_tokens), len(right_tokens))
        if len(left_tokens & right_tokens) >= 3 and token_overlap >= TITLE_TOKEN_OVERLAP_THRESHOLD:
            return True

    left_bigrams = title_bigrams(left)
    right_bigrams = title_bigrams(right)
    if left_bigrams and right_bigrams:
        dice = 2 * len(left_bigrams & right_bigrams) / (len(left_bigrams) + len(right_bigrams))
        if dice >= TITLE_BIGRAM_DICE_THRESHOLD:
            return True

    return False


def seen_similar_title(title_key, seen_titles):
    return any(is_similar_title(title_key, seen_title) for seen_title in seen_titles)


def _find_wallstreetcn_lives(value):
    if isinstance(value, dict):
        lives = value.get("lives")
        if isinstance(lives, list):
            return lives
        for nested in value.values():
            found = _find_wallstreetcn_lives(nested)
            if found is not None:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _find_wallstreetcn_lives(nested)
            if found is not None:
                return found
    return None


def _wallstreetcn_fallback_title(description):
    for part in re.split(r"(?<=[。！？!?])|\n+", description):
        candidate = part.strip()
        if candidate:
            return candidate[:160]
    return description[:160]


def parse_wallstreetcn_live_html(
    payload,
    lookback_hours,
    max_items,
    now=None,
    published_after=None,
):
    text = (
        payload.decode("utf-8", errors="replace")
        if isinstance(payload, bytes)
        else str(payload)
    )
    match = re.search(
        r"<script>\s*__SSR__\s*=\s*(\{.*?\})\s*</script>",
        text,
        flags=re.DOTALL,
    )
    if not match:
        raise ValueError("WallstreetCN live state was not found")

    state = json.loads(match.group(1))
    lives = _find_wallstreetcn_lives(state)
    if not isinstance(lives, list):
        raise ValueError("WallstreetCN live entries were not found")

    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = (
        published_after.astimezone(timezone.utc)
        if published_after is not None
        else current - timedelta(hours=lookback_hours)
    )
    articles = []
    seen_links = set()
    seen_titles = []
    for item in lives:
        if not isinstance(item, dict):
            continue
        try:
            published_at = datetime.fromtimestamp(
                float(item.get("display_time")),
                tz=timezone.utc,
            )
        except (TypeError, ValueError, OSError, OverflowError):
            continue
        if published_at < cutoff or published_at > current + timedelta(minutes=5):
            continue

        description = clean_article_description(
            item.get("content_text") or item.get("content") or ""
        )
        title = clean_article_title(item.get("title") or "", WALLSTREETCN_SOURCE)
        if not title:
            title = _wallstreetcn_fallback_title(description)
        link = str(item.get("uri") or "").strip()
        title_key = normalize_title_for_dedupe(title)
        if (
            not title_key
            or seen_similar_title(title_key, seen_titles)
            or (link and link in seen_links)
        ):
            continue

        seen_titles.append(title_key)
        if link:
            seen_links.add(link)
        articles.append(
            Article(
                topic=WALLSTREETCN_TOPIC,
                title=title,
                link=link,
                source=WALLSTREETCN_SOURCE,
                source_url=WALLSTREETCN_SOURCE_URL,
                published_at=published_at,
                description=description,
                collection_mode="source_no_keyword",
            )
        )

    articles.sort(key=lambda article: article.published_at, reverse=True)
    return articles[: max(0, max_items)]


def fetch_wallstreetcn_live_articles(
    lookback_hours,
    max_items,
    url=None,
    now=None,
    published_after=None,
):
    if max_items <= 0:
        return []
    active_url = url or os.environ.get(
        "NEWS_DIGEST_WALLSTREETCN_URL",
        DEFAULT_WALLSTREETCN_URL,
    )
    request = urllib.request.Request(
        active_url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        page = response.read()
    return parse_wallstreetcn_live_html(
        page,
        lookback_hours,
        max_items,
        now=now,
        published_after=published_after,
    )


def fetch_topic_articles(topic, lookback_hours, now=None, published_after=None):
    url = topic.get("rssUrl") or build_rss_url(
        topic["query"],
        hl=topic.get("hl", "ko"),
        gl=topic.get("gl", "KR"),
        ceid=topic.get("ceid", "KR:ko"),
        lookback_hours=lookback_hours,
    )
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        rss = response.read()

    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = (
        published_after.astimezone(timezone.utc)
        if published_after is not None
        else current - timedelta(hours=lookback_hours)
    )
    root = ET.fromstring(rss)
    blocked_source_rules = read_blocked_sources()
    articles = []
    for item in root.findall("./channel/item"):
        published_at = parse_published_at(text_or_empty(item, "pubDate"))
        if published_at < cutoff or published_at > current + timedelta(minutes=5):
            continue
        source_element = item.find("source")
        feed_source = (
            source_element.text.strip()
            if source_element is not None and source_element.text
            else "뉴스"
        )
        source = topic.get("sourceOverride") or feed_source
        source_url = topic.get("sourceUrl") or (
            source_element.attrib.get("url", "") if source_element is not None else ""
        )
        title = clean_article_title(text_or_empty(item, "title"), source)
        link = text_or_empty(item, "link")
        if not article_matches_source_filters(topic, source):
            LOGGER.debug(
                "news_relevance %s",
                json.dumps(
                    {"title": title, "keyword_filter_passed": False, "filter": "exact_source"},
                    ensure_ascii=False,
                ),
            )
            continue
        if not article_matches_topic_filters(topic, title):
            LOGGER.debug(
                "news_relevance %s",
                json.dumps(
                    {"title": title, "keyword_filter_passed": False, "filter": "topic_title"},
                    ensure_ascii=False,
                ),
            )
            continue
        blocked_source_match = configured_source_block_match(
            source, source_url, link, blocked_source_rules
        )
        if blocked_source_match:
            LOGGER.info(
                "news_relevance %s",
                json.dumps(
                    {
                        "title": title,
                        "source": source,
                        "keyword_filter_passed": True,
                        "filter": "blocked_source",
                        "matched_block": blocked_source_match,
                        "delivery_selected": False,
                    },
                    ensure_ascii=False,
                ),
            )
            continue
        if not article_matches_language_filters(title, source, source_url, link):
            LOGGER.debug(
                "news_relevance %s",
                json.dumps(
                    {"title": title, "keyword_filter_passed": False, "filter": "language_source"},
                    ensure_ascii=False,
                ),
            )
            continue
        articles.append(
            Article(
                topic=topic["name"],
                title=title,
                link=link,
                source=source,
                source_url=source_url,
                published_at=published_at,
                description=clean_article_description(text_or_empty(item, "description")),
            )
        )
    return articles


def collect_articles(
    topics,
    lookback_hours,
    top_per_topic,
    max_items,
    now=None,
    published_after=None,
    recent=None,
):
    collected = []
    seen_links = set()
    seen_titles = []
    for topic in topics:
        topic_limit = topic.get("topPerTopic", top_per_topic)
        try:
            topic_limit = int(topic_limit)
        except (TypeError, ValueError) as error:
            raise SystemExit(f"invalid topPerTopic for {topic['name']}: {topic_limit}") from error
        if topic_limit <= 0:
            continue

        try:
            if now is None and published_after is None:
                topic_articles = fetch_topic_articles(topic, lookback_hours)
            else:
                topic_articles = fetch_topic_articles(
                    topic,
                    lookback_hours,
                    now=now,
                    published_after=published_after,
                )
        except (urllib.error.URLError, TimeoutError, ET.ParseError) as error:
            print(f"[warn] {topic['name']} fetch failed: {error}", file=sys.stderr)
            continue

        topic_articles.sort(key=lambda article: article.published_at, reverse=True)
        selected_for_topic = 0
        for article in topic_articles:
            if recent is not None and recent.contains(article):
                continue
            title_key = normalize_title_for_dedupe(article.title)
            if not title_key or seen_similar_title(title_key, seen_titles) or article.link in seen_links:
                continue
            seen_titles.append(title_key)
            if article.link:
                seen_links.add(article.link)
            collected.append(article)
            selected_for_topic += 1
            if selected_for_topic >= topic_limit:
                break
    return collected[:max_items]

def dedupe_articles(articles):
    deduplicated = []
    seen_links = set()
    seen_titles = []
    for article in articles:
        title_key = normalize_title_for_dedupe(article.title)
        if (
            not title_key
            or seen_similar_title(title_key, seen_titles)
            or (article.link and article.link in seen_links)
        ):
            continue
        seen_titles.append(title_key)
        if article.link:
            seen_links.add(article.link)
        deduplicated.append(article)
    return deduplicated


def llm_relevance_mode():
    mode = os.environ.get("LLM_RELEVANCE_MODE", "enforce").strip().lower()
    if mode not in {"enforce", "shadow"}:
        raise SystemExit("LLM_RELEVANCE_MODE must be enforce or shadow")
    return mode


def filter_articles_by_relevance(articles, classifier=None):
    active = classifier or OllamaNewsClassifier.from_env()
    mode = llm_relevance_mode()
    shadow = mode == "shadow"
    split = hasattr(active, "classify_relevance") and hasattr(active, "translate_selected")
    limit = max(1, env_int("OLLAMA_MAX_CONSECUTIVE_FAILURES", 2))
    consecutive = failures = translation_errors = skipped = 0
    selected = set()
    translations = []

    def record(index, seconds, result=None, failure="", reason=""):
        article = articles[index]
        if not failure and result and result.relevant and result.score >= active.threshold:
            article.llm_category = result.category
            article.title_ko = result.title_ko if not has_hangul(article.title) else ""
            article.llm_score = result.score
            article.llm_reason = result.reason
            selected.add(index)
        if shadow:
            selected.add(index)
        LOGGER.log(logging.ERROR if failure else logging.INFO, "news_relevance %s", json.dumps({
            "title": article.title, "source": article.source,
            "collection_mode": article.collection_mode,
            "keyword_filter_passed": article.collection_mode == "keyword_prefilter",
            "llm_relevant": result.relevant if result else False,
            "llm_score": result.score if result else None,
            "llm_category": result.category if result else "",
            "llm_reason": reason or (result.reason if result else ""),
            "failure_kind": failure, "llm_mode": mode, "delivery_selected": index in selected,
            "model": getattr(active, "model", ""), "processing_time": round(seconds, 3),
        }, ensure_ascii=False))

    # 실제 발송 순서는 입력 그대로 유지하고, 추가 추론이 필요한 외신은 관련성 판정 뒤에 모은다.
    for index, article in enumerate(articles):
        if consecutive >= limit:
            skipped += 1
            record(index, 0, failure="circuit", reason="Ollama circuit open after consecutive failures")
            continue
        started = time.perf_counter()
        try:
            result = active.classify_relevance(article) if split else active.classify(article)
        except OllamaTranslationError as error:
            consecutive = 0
            translation_errors += 1
            record(index, time.perf_counter() - started, failure="translation_quality", reason=str(error))
        except Exception as error:
            consecutive += 1
            failures += 1
            record(index, time.perf_counter() - started, failure="classification", reason=str(error))
        else:
            consecutive = 0
            elapsed = time.perf_counter() - started
            if split and result.relevant and result.score >= active.threshold and not has_hangul(article.title):
                translations.append((index, result, elapsed))
            else:
                record(index, elapsed, result)

    # 중요도가 높은 외신부터 처리한다. 번역 실패는 분류 중단 기준에 합산하지 않는다.
    for index, result, elapsed in sorted(translations, key=lambda item: -item[1].score):
        if not shadow and consecutive >= limit:
            record(index, elapsed, result, "translation_deferred", "분류 중단으로 번역 보류")
            continue
        started = time.perf_counter()
        try:
            translated = active.translate_selected(articles[index], result)
        except OllamaTranslationError as error:
            translation_errors += 1
            record(index, elapsed + time.perf_counter() - started, result, "translation_quality", str(error))
        else:
            record(index, elapsed + time.perf_counter() - started, translated)

    LOGGER.info(
        "news_relevance_summary candidates=%d selected=%d errors=%d translation_errors=%d circuit_skipped=%d mode=%s",
        len(articles), len(selected), failures, translation_errors, skipped, mode,
    )
    if not shadow and not selected and (failures or translation_errors):
        raise RuntimeError(
            f"News classification failed ({failures + translation_errors} errors); "
            "refusing to report an empty digest as no matching news"
        )
    if not shadow and consecutive >= limit:
        raise RuntimeError(
            f"News classification incomplete: selected={len(selected)}, "
            f"errors={failures}, skipped={skipped}; "
            "refusing to report a circuit-interrupted digest as complete"
        )
    return [articles[index] for index in sorted(selected)]


def digest_category(article):
    searchable = f"{article.title} {article.description}".casefold()
    if any(term.casefold() in searchable for term in KB_SECTION_TERMS):
        return KB_SECTION_LABEL
    return article.llm_category or article.topic


def format_digest(
    articles,
    topics,
    lookback_hours,
    heading="📌 리스크 뉴스 브리핑",
    metadata_lines=(),
    briefing_time=None,
    published_after=None,
):
    now_kst = briefing_time or datetime.now(KST)
    if published_after is not None:
        window_label = (
            f"휴일 누적 · {published_after.astimezone(KST).strftime('%m-%d %H:%M')} 이후"
        )
    else:
        window_label = f"최근 {lookback_hours}시간"
    lines = [
        f"<b>{html.escape(heading)}</b>",
        f"{html.escape(now_kst.strftime('%Y-%m-%d %H:%M'))} KST / {html.escape(window_label)}",
    ]
    lines.extend(html.escape(line) for line in metadata_lines if line)
    lines.append("")
    if not articles:
        lines.append("새로 전달할 금융뉴스가 없습니다." if briefing_time else "조건에 맞는 금융뉴스가 없습니다.")
        return "\n".join(lines)

    by_category = defaultdict(list)
    for article in articles:
        by_category[digest_category(article)].append(article)

    ordered_categories = list(by_category)
    if KB_SECTION_LABEL in ordered_categories:
        ordered_categories.remove(KB_SECTION_LABEL)
        ordered_categories.insert(0, KB_SECTION_LABEL)

    for category in ordered_categories:
        category_articles = by_category[category]
        lines.append(f"<b>[{html.escape(category)}]</b>")
        for article in category_articles:
            display_title = article.title_ko or article.title
            if article.source == WALLSTREETCN_SOURCE:
                display_title = f"{display_title} {WALLSTREETCN_TITLE_BADGE}"
            safe_title = html.escape(display_title)
            linked_title = (
                f'<a href="{html.escape(article.link)}">{safe_title}</a>'
                if article.link
                else safe_title
            )
            lines.append(f"• {linked_title}")
        lines.append("")
    return "\n".join(lines).strip()


def compact_oversized_html_line(line):
    linked_title = re.fullmatch(r'(• )<a href="[^"]+">(.+)</a>', line)
    if linked_title:
        return f"{linked_title.group(1)}{linked_title.group(2)}"
    return line


def split_oversized_paragraph(paragraph):
    lines = paragraph.splitlines()
    category_heading = (
        lines[0]
        if lines and re.fullmatch(r"<b>\[[^\n]+\]</b>", lines[0])
        else ""
    )
    chunks = []
    current_lines = []

    for raw_line in lines:
        line = raw_line
        if len(line) > TELEGRAM_LIMIT:
            line = compact_oversized_html_line(line)
        if len(line) > TELEGRAM_LIMIT:
            line = line[: TELEGRAM_LIMIT - 4] + " ..."

        candidate_lines = current_lines + [line]
        candidate = "\n".join(candidate_lines)
        if len(candidate) <= TELEGRAM_LIMIT:
            current_lines = candidate_lines
            continue

        if current_lines:
            chunks.append("\n".join(current_lines))
        current_lines = []
        if category_heading and line != category_heading:
            current_lines.append(category_heading)
        current_lines.append(line)

    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks


def split_message(message):
    paragraphs = message.split("\n\n")
    chunks = []
    current = ""
    for paragraph in paragraphs:
        candidate = paragraph if not current else f"{current}\n\n{paragraph}"
        if len(candidate) <= TELEGRAM_LIMIT:
            current = candidate
            continue

        if current:
            chunks.append(current)
            current = ""

        paragraph_chunks = split_oversized_paragraph(paragraph)
        if not paragraph_chunks:
            continue
        chunks.extend(paragraph_chunks[:-1])
        current = paragraph_chunks[-1]

    if current:
        chunks.append(current)
    return chunks


def send_telegram(message, token, chat_id):
    for chunk in split_message(message):
        data = urllib.parse.urlencode(
            {
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            TELEGRAM_SEND_URL.format(token=token),
            data=data,
            headers={"User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        payload = telegram_request(request)
        if not payload.get("ok"):
            raise RuntimeError(f"Telegram send failed: {payload}")


def telegram_request(request):
    """일시적인 Telegram 네트워크 오류를 재시도해 JSON 응답을 반환한다."""
    max_attempts = max(1, env_int("NEWS_DIGEST_TELEGRAM_MAX_ATTEMPTS", 4))
    base_delay = max(0.0, float(os.environ.get("NEWS_DIGEST_TELEGRAM_RETRY_SECONDS", "1.5")))

    for attempt in range(1, max_attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            retryable = error.code == 429 or 500 <= error.code < 600
            if not retryable or attempt >= max_attempts:
                raise
            retry_after = error.headers.get("Retry-After") if error.headers else None
            delay = float(retry_after) if retry_after and retry_after.isdigit() else base_delay * attempt
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt >= max_attempts:
                raise
            delay = base_delay * attempt

        LOGGER.warning(
            "Telegram 발송 연결 오류 · %d/%d회 실패 · %.1f초 후 재시도",
            attempt,
            max_attempts,
            delay,
        )
        time.sleep(delay)

    raise RuntimeError("Telegram 재시도 횟수를 초과했습니다.")


def send_news_digest(message, token, chat_id, suppress_recent=True):
    history = DeliveryHistory()
    original_count = len(message_articles(message))
    with history.delivery_lock(token, chat_id):
        if suppress_recent:
            message, count = without_recent(message, history.recent(token, chat_id))
        else:
            count = len(message_articles(message))
        for chunk in split_message(message):
            send_telegram(chunk, token, chat_id)
            # Record each acknowledged chunk, even if a later chunk or recipient fails.
            history.record(message_articles(chunk), token, chat_id)
    LOGGER.info("news_delivery_dedupe input=%d sent=%d removed=%d", original_count, count, original_count - count)
    return count


def telegram_chat_ids():
    raw_ids = [
        os.environ.get("TELEGRAM_CHAT_ID", ""),
        os.environ.get("TELEGRAM_CHAT_IDS", ""),
    ]
    chat_ids = []
    seen = set()
    for raw in raw_ids:
        for item in raw.split(","):
            chat_id = item.strip()
            if chat_id and chat_id not in seen:
                seen.add(chat_id)
                chat_ids.append(chat_id)
    return chat_ids


def market_commentary_telegram_targets():
    token = (
        os.environ.get("MARKET_COMMENTARY_TELEGRAM_BOT_TOKEN", "").strip()
        or os.environ.get("MARKET_OPERATIONS_TELEGRAM_BOT_TOKEN", "").strip()
    )
    raw_ids = [
        os.environ.get("MARKET_COMMENTARY_TELEGRAM_CHAT_ID", ""),
        os.environ.get("MARKET_COMMENTARY_TELEGRAM_CHAT_IDS", ""),
    ]
    if not any(value.strip() for value in raw_ids):
        raw_ids = [
            os.environ.get("MARKET_OPERATIONS_TELEGRAM_CHAT_ID", ""),
            os.environ.get("MARKET_OPERATIONS_TELEGRAM_CHAT_IDS", ""),
        ]
    chat_ids = []
    for raw in raw_ids:
        for item in raw.split(","):
            chat_id = item.strip()
            if chat_id and chat_id not in chat_ids:
                chat_ids.append(chat_id)
    if not token or not chat_ids:
        raise RuntimeError("Missing dedicated Telegram target for market commentary")
    return token, chat_ids


def scheduled_state():
    if not SCHEDULE_STATE_FILE.exists():
        return {}
    try:
        return json.loads(SCHEDULE_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def parse_scheduled_state_time(state=None):
    active_state = state if state is not None else scheduled_state()
    value = str(active_state.get("lastSentAtKst", "")).strip()
    if value:
        try:
            return datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
        except ValueError:
            pass

    sent_date = str(active_state.get("lastSentDateKst", "")).strip()
    sent_time = str(active_state.get("lastSentTimeKst", "")).strip()
    if sent_date and sent_time:
        try:
            return datetime.strptime(
                f"{sent_date} {sent_time}", "%Y-%m-%d %H:%M"
            ).replace(tzinfo=KST)
        except ValueError:
            pass
    return None


def scheduled_times():
    raw_times = os.environ.get("NEWS_DIGEST_TIMES", "").strip()
    if not raw_times:
        return [(env_int("NEWS_DIGEST_HOUR", 8), env_int("NEWS_DIGEST_MINUTE", 30))]

    return parse_clock_times(raw_times, "NEWS_DIGEST_TIMES")


def scheduled_catchup_start(target_at, default_lookback_hours, state=None):
    if not is_news_business_day(target_at.date()):
        return None
    if (target_at.hour, target_at.minute) != min(scheduled_times()):
        return None

    last_sent_at = parse_scheduled_state_time(state)
    if last_sent_at is None or last_sent_at >= target_at:
        return None
    elapsed_hours = (target_at - last_sent_at).total_seconds() / 3600
    if elapsed_hours <= default_lookback_hours:
        return None

    overlap_minutes = max(0, env_int("NEWS_DIGEST_CATCHUP_OVERLAP_MINUTES", 35))
    max_hours = max(
        default_lookback_hours,
        env_int("NEWS_DIGEST_CATCHUP_MAX_HOURS", 168),
    )
    return max(
        last_sent_at - timedelta(minutes=overlap_minutes),
        target_at - timedelta(hours=max_hours),
    )


def scheduled_digest_options(target_at, english=False, state=None):
    if english:
        default_lookback = env_int("NEWS_DIGEST_ENGLISH_LOOKBACK_HOURS", 24)
        normal_top = env_int("NEWS_DIGEST_ENGLISH_TOP_PER_SOURCE", 8)
        normal_max = env_int("NEWS_DIGEST_ENGLISH_MAX_ITEMS", 40)
        catchup_top = env_int("NEWS_DIGEST_ENGLISH_CATCHUP_TOP_PER_SOURCE", 16)
        catchup_max = env_int("NEWS_DIGEST_ENGLISH_CATCHUP_MAX_ITEMS", 80)
    else:
        default_lookback = env_int("NEWS_DIGEST_LOOKBACK_HOURS", 24)
        normal_top = env_int("NEWS_DIGEST_TOP_PER_TOPIC", 4)
        normal_max = env_int("NEWS_DIGEST_MAX_ITEMS", 108)
        catchup_top = env_int("NEWS_DIGEST_CATCHUP_TOP_PER_TOPIC", 6)
        catchup_max = env_int("NEWS_DIGEST_CATCHUP_MAX_ITEMS", 142)

    published_after = scheduled_catchup_start(
        target_at,
        default_lookback,
        state=state,
    )
    if published_after is None:
        return {
            "lookback_hours": default_lookback,
            "top_per_topic": normal_top,
            "max_items": normal_max,
            "published_after": None,
        }

    catchup_hours = max(
        default_lookback,
        math.ceil((target_at - published_after).total_seconds() / 3600),
    )
    return {
        "lookback_hours": catchup_hours,
        "top_per_topic": max(normal_top, catchup_top),
        "max_items": max(normal_max, catchup_max),
        "published_after": published_after,
    }


def parse_clock_times(raw_times, variable_name):
    parsed_times = []
    for raw_time in raw_times.split(","):
        value = raw_time.strip()
        if not value:
            continue
        try:
            hour_text, minute_text = value.split(":", 1)
            hour = int(hour_text)
            minute = int(minute_text)
        except ValueError:
            raise SystemExit(f"Invalid {variable_name} value: {value}")
        if hour < 0 or hour > 23 or minute < 0 or minute > 59:
            raise SystemExit(f"Invalid {variable_name} value: {value}")
        clock_time = (hour, minute)
        if clock_time not in parsed_times:
            parsed_times.append(clock_time)

    if not parsed_times:
        raise SystemExit(f"{variable_name} must include at least one HH:MM value")
    return parsed_times


def dashboard_card_times():
    raw_times = os.environ.get("NEWS_DIGEST_DASHBOARD_CARD_TIMES", "08:30,16:10").strip()
    return parse_clock_times(raw_times, "NEWS_DIGEST_DASHBOARD_CARD_TIMES")


def should_send_dashboard_cards(sent_at):
    if not env_bool("NEWS_DIGEST_DASHBOARD_CARDS_ENABLED", True):
        return False
    return (sent_at.hour, sent_at.minute) in dashboard_card_times()


def english_news_times():
    raw_times = os.environ.get("NEWS_DIGEST_ENGLISH_TIMES", "08:30").strip()
    return parse_clock_times(raw_times, "NEWS_DIGEST_ENGLISH_TIMES")


def should_send_english_news(sent_at):
    if not env_bool("NEWS_DIGEST_ENGLISH_ENABLED", True):
        return False
    return (sent_at.hour, sent_at.minute) in english_news_times()


def scheduled_time_label(sent_at):
    return sent_at.strftime("%H:%M")


def sent_key(sent_at):
    return f"{sent_at.date().isoformat()} {scheduled_time_label(sent_at)}"


def mark_scheduled_sent(sent_at):
    SCHEDULE_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state = scheduled_state()
    sent_keys = state.get("sentKeys", [])
    key = sent_key(sent_at)
    if key not in sent_keys:
        sent_keys.append(key)
    sent_keys = sent_keys[-30:]
    payload = {
        "lastSentDateKst": sent_at.date().isoformat(),
        "lastSentTimeKst": scheduled_time_label(sent_at),
        "lastSentAtKst": sent_at.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "sentKeys": sent_keys,
    }
    SCHEDULE_STATE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def should_send_scheduled_now(target_times):
    now = datetime.now(KST)
    if (now.hour, now.minute) not in target_times:
        labels = ", ".join(f"{hour:02d}:{minute:02d}" for hour, minute in target_times)
        return False, now, f"not scheduled time ({labels} KST)"

    closed_reason = non_business_day_reason(now.date())
    if closed_reason:
        return False, now, f"non-business day ({closed_reason})"

    state = scheduled_state()
    if sent_key(now) in state.get("sentKeys", []):
        return False, now, "already sent for this scheduled time"

    return True, now, "due"


def recent_delivery_records(briefing_time):
    if briefing_time is None:
        return []
    return DeliveryHistory().common_recent(
        os.environ.get("TELEGRAM_BOT_TOKEN", ""), telegram_chat_ids()
    )


def event_deduper_for(classifier):
    judge = getattr(classifier, "duplicate_pairs", None) if env_bool("NEWS_DIGEST_EVENT_DEDUPE", True) else None
    return EventDeduper(judge, max_calls=3)


def expanded_topics(topics, multiplier):
    return [{**topic, **({"topPerTopic": int(topic["topPerTopic"]) * multiplier}
                         if "topPerTopic" in topic else {})} for topic in topics]


def limit_novel_candidates(articles, topics, per_topic, maximum, wallstreet_maximum=0):
    limits = {topic["name"]: int(topic.get("topPerTopic", per_topic)) for topic in topics}
    counts = defaultdict(int)
    selected = []
    domestic_count = 0
    for article in articles:
        wallstreet = article.source == WALLSTREETCN_SOURCE
        limit = wallstreet_maximum if wallstreet else limits.get(article.topic, per_topic)
        if counts[article.topic] >= limit or (not wallstreet and domestic_count >= maximum):
            continue
        selected.append(article)
        counts[article.topic] += 1
        domestic_count += int(not wallstreet)
    return selected


def build_digest(
    config_path=None,
    lookback_hours=None,
    top_per_topic=None,
    max_items=None,
    classifier=None,
    briefing_time=None,
    published_after=None,
):
    configure_logging()
    active_config = config_path or DEFAULT_CONFIG
    active_lookback = (
        lookback_hours
        if lookback_hours is not None
        else env_int("NEWS_DIGEST_LOOKBACK_HOURS", 24)
    )
    active_top_per_topic = (
        top_per_topic
        if top_per_topic is not None
        else env_int("NEWS_DIGEST_TOP_PER_TOPIC", 4)
    )
    active_max_items = (
        max_items if max_items is not None else env_int("NEWS_DIGEST_MAX_ITEMS", 108)
    )
    topics = read_topics(active_config)
    active_classifier = classifier or OllamaNewsClassifier.from_env()
    event_deduper = event_deduper_for(active_classifier)
    references = recent_delivery_records(briefing_time)
    multiplier = 2 if event_deduper.judge else 1
    collect_kwargs = {"published_after": published_after} if published_after is not None else {}
    if references:
        collect_kwargs["recent"] = RecentArticles(references)
    articles = collect_articles(
        expanded_topics(topics, multiplier),
        active_lookback,
        active_top_per_topic * multiplier,
        active_max_items * multiplier,
        **collect_kwargs,
    )
    articles = filter_articles_by_title_exclusions(articles)
    wallstreetcn_max_items = 0
    if env_bool("NEWS_DIGEST_WALLSTREETCN_ENABLED", True):
        wallstreetcn_limit_name = (
            "NEWS_DIGEST_WALLSTREETCN_CATCHUP_MAX_ITEMS"
            if published_after is not None
            else "NEWS_DIGEST_WALLSTREETCN_MAX_ITEMS"
        )
        wallstreetcn_max_items = max(0, env_int(wallstreetcn_limit_name, 24 if published_after else 12))
        try:
            wallstreetcn_kwargs = (
                {"published_after": published_after}
                if published_after is not None
                else {}
            )
            wallstreetcn_articles = fetch_wallstreetcn_live_articles(
                active_lookback,
                wallstreetcn_max_items * multiplier,
                **wallstreetcn_kwargs,
            )
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            LOGGER.warning("WallstreetCN live fetch failed: %s", error)
        else:
            LOGGER.info(
                "WallstreetCN candidates collected without keyword prefilter: %d",
                len(wallstreetcn_articles),
            )
            articles.extend(wallstreetcn_articles)
    articles = dedupe_articles(articles)
    collected_count = len(articles)
    articles = event_deduper.select(articles, references, max_calls=2)
    articles = limit_novel_candidates(articles, topics, active_top_per_topic, active_max_items, wallstreetcn_max_items)
    articles = filter_articles_by_relevance(articles, classifier=active_classifier)
    articles = event_deduper.select(articles, references)
    LOGGER.info("news_novelty_summary pool=%d selected=%d recent_references=%d", collected_count, len(articles), len(references))
    return (
        format_digest(
            articles,
            topics,
            active_lookback,
            briefing_time=briefing_time,
            published_after=published_after,
        ),
        len(articles),
    )


def build_english_digest(
    config_path=None,
    lookback_hours=None,
    top_per_topic=None,
    max_items=None,
    classifier=None,
    briefing_time=None,
    published_after=None,
    reference_message=None,
):
    configure_logging()
    active_config = config_path or os.environ.get(
        "NEWS_DIGEST_ENGLISH_CONFIG", str(DEFAULT_ENGLISH_CONFIG)
    )
    active_lookback = lookback_hours or env_int("NEWS_DIGEST_ENGLISH_LOOKBACK_HOURS", 24)
    active_top_per_topic = top_per_topic or env_int("NEWS_DIGEST_ENGLISH_TOP_PER_SOURCE", 8)
    active_max_items = max_items or env_int("NEWS_DIGEST_ENGLISH_MAX_ITEMS", 40)
    topics = read_topics(active_config)
    active_classifier = classifier or OllamaNewsClassifier.from_env()
    event_deduper = event_deduper_for(active_classifier)
    references = recent_delivery_records(briefing_time) + message_articles(reference_message or "")
    multiplier = 2 if event_deduper.judge else 1
    collect_kwargs = {"published_after": published_after} if published_after is not None else {}
    if references:
        collect_kwargs["recent"] = RecentArticles(references)
    articles = collect_articles(
        expanded_topics(topics, multiplier),
        active_lookback,
        active_top_per_topic * multiplier,
        active_max_items * multiplier,
        **collect_kwargs,
    )
    articles = filter_articles_by_title_exclusions(articles)
    articles = event_deduper.select(articles, references, max_calls=2)
    articles = limit_novel_candidates(articles, topics, active_top_per_topic, active_max_items)
    articles = filter_articles_by_relevance(articles, classifier=active_classifier)
    articles = event_deduper.select(articles, references)
    message = format_digest(
        articles,
        topics,
        active_lookback,
        heading=ENGLISH_DIGEST_HEADING,
        metadata_lines=(
            f"취합매체: {ENGLISH_SOURCE_LABEL}",
            ENGLISH_PAYWALL_NOTICE,
        ),
        briefing_time=briefing_time,
        published_after=published_after,
    )
    return message, len(articles)


def parse_args():
    parser = argparse.ArgumentParser(description="Send a daily risk-news digest to Telegram.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="keyword config JSON path")
    parser.add_argument("--lookback-hours", type=int, default=env_int("NEWS_DIGEST_LOOKBACK_HOURS", 24))
    parser.add_argument("--top-per-topic", type=int, default=env_int("NEWS_DIGEST_TOP_PER_TOPIC", 4))
    parser.add_argument("--max-items", type=int, default=env_int("NEWS_DIGEST_MAX_ITEMS", 108))
    parser.add_argument("--dry-run", action="store_true", help="print the digest instead of sending it")
    parser.add_argument(
        "--only-at-scheduled-kst",
        action="store_true",
        help="send only when current KST time matches NEWS_DIGEST_TIMES",
    )
    parser.add_argument(
        "--recover-scheduled-kst",
        metavar="YYYY-MM-DD HH:MM",
        help="준비된 특정 정기 브리핑을 복구 발송",
    )
    return parser.parse_args()


def parse_recovery_target(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    except ValueError as error:
        raise SystemExit("--recover-scheduled-kst 형식은 YYYY-MM-DD HH:MM입니다.") from error


def load_scheduled_digest(target_at):
    payload = load_prepared_digest(target_at)
    state = payload or load_preparation_state(target_at)
    if not state or state.get("status") != "preparing":
        return payload

    wait_seconds = max(0, env_int("NEWS_DIGEST_PREPARED_WAIT_SECONDS", 1200))
    deadline = time.monotonic() + wait_seconds
    LOGGER.info("waiting for prepared digest target=%s", sent_key(target_at))
    # Both jobs use the same local model; do not start a competing live build.
    while state.get("status") == "preparing":
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(
                f"News preparation still running for {sent_key(target_at)}; "
                "skipping concurrent live classification"
            )
        time.sleep(min(5, remaining))
        state = load_preparation_state(target_at)
        if state is None:
            raise RuntimeError(f"News preparation state lost for {sent_key(target_at)}")

    payload = load_prepared_digest(target_at)
    if payload is None and state.get("status") != "failed":
        raise RuntimeError(f"News preparation failed for {sent_key(target_at)}")
    return payload


def main():
    load_env_file()
    configure_logging()
    args = parse_args()

    scheduled_now = None
    scheduled_delivery = args.only_at_scheduled_kst or bool(args.recover_scheduled_kst)
    if args.recover_scheduled_kst:
        scheduled_now = parse_recovery_target(args.recover_scheduled_kst)
        if sent_key(scheduled_now) in scheduled_state().get("sentKeys", []):
            print(f"[{datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S %Z')}] 복구 생략: 이미 발송됨")
            return
    elif args.only_at_scheduled_kst:
        should_send, scheduled_now, reason = should_send_scheduled_now(scheduled_times())
        if not should_send:
            print(f"[{scheduled_now.strftime('%Y-%m-%d %H:%M:%S %Z')}] Skipped: {reason}")
            return

    prepared_payload = (
        load_scheduled_digest(scheduled_now)
        if scheduled_delivery and scheduled_now is not None
        else None
    )
    if args.recover_scheduled_kst and not prepared_payload:
        raise SystemExit(f"복구할 준비본을 찾지 못했습니다: {sent_key(scheduled_now)}")
    if prepared_payload:
        domestic = prepared_payload["domestic"]
        message = domestic["message"]
        article_count = int(domestic.get("articleCount", 0))
        LOGGER.info(
            "using prepared domestic digest target=%s prepared=%s",
            prepared_payload.get("targetAtKst", ""),
            prepared_payload.get("preparedAtKst", ""),
        )
    else:
        if scheduled_delivery and scheduled_now is not None:
            build_options = scheduled_digest_options(scheduled_now)
        else:
            build_options = {
                "lookback_hours": args.lookback_hours,
                "top_per_topic": args.top_per_topic,
                "max_items": args.max_items,
                "published_after": None,
            }
        message, article_count = build_digest(
            config_path=args.config,
            briefing_time=scheduled_now,
            **build_options,
        )
        if scheduled_delivery:
            LOGGER.warning("prepared domestic digest unavailable; used live fallback")

    market_commentary = None
    if scheduled_delivery and should_build_market_commentary(scheduled_now):
        state = prepared_payload or load_preparation_state(scheduled_now) or {}
        prepared_commentary = state.get("marketCommentary", {})
        if (
            prepared_commentary.get("status") == "ready"
            and isinstance(prepared_commentary.get("message"), str)
            and prepared_commentary["message"].strip()
        ):
            market_commentary = (prepared_commentary if args.recover_scheduled_kst else
                                 refresh_prepared_commentary(prepared_commentary, scheduled_now))
            LOGGER.info(
                "using prepared market commentary mode=%s evidence=%s",
                market_commentary.get("mode", ""),
                market_commentary.get("evidenceHash", ""),
            )
        elif prepared_payload:
            LOGGER.error(
                "prepared market commentary unavailable status=%s error=%s",
                prepared_commentary.get("status", "missing"),
                prepared_commentary.get("error", ""),
            )
            try:
                market_commentary = build_market_commentary(scheduled_now)
                LOGGER.warning("prepared market commentary failed; used send-time recovery")
            except Exception:
                LOGGER.exception("market commentary recovery failed; continuing scheduled news batch")
        else:
            try:
                market_commentary = build_market_commentary(scheduled_now)
                LOGGER.warning("prepared market commentary unavailable; used live fallback")
            except Exception:
                LOGGER.exception("market commentary failed; continuing scheduled news batch")

    if args.dry_run:
        if market_commentary:
            print(market_commentary["message"])
            print("\n")
        print(message)
        return

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_ids = telegram_chat_ids()
    if not token or not chat_ids:
        raise SystemExit("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required. Copy .env.example to .env first.")

    commentary_sent = False
    if market_commentary:
        mode = market_commentary_mode()
        if mode == "send":
            try:
                commentary_token, commentary_chat_ids = market_commentary_telegram_targets()
                for chat_id in commentary_chat_ids:
                    send_telegram(market_commentary["message"], commentary_token, chat_id)
                commentary_sent = True
                LOGGER.info(
                    "market commentary sent to dedicated finance channel count=%d",
                    len(commentary_chat_ids),
                )
            except Exception:
                LOGGER.exception(
                    "market commentary dedicated delivery failed; continuing scheduled news batch"
                )
        else:
            LOGGER.info(
                "market commentary shadow target=%s mode=%s evidence=%s\n%s",
                scheduled_now.strftime("%Y-%m-%d %H:%M KST"),
                market_commentary.get("mode", ""),
                market_commentary.get("evidenceHash", ""),
                market_commentary["message"],
            )

    delivered_counts = []
    for chat_id in chat_ids:
        delivered_counts.append(send_news_digest(message, token, chat_id, suppress_recent=scheduled_delivery))
    article_count = max(delivered_counts, default=0)

    english_article_count = 0
    english_sent_at = scheduled_now or datetime.now(KST)
    if scheduled_delivery and should_send_english_news(english_sent_at):
        prepared_english = prepared_payload.get("english", {}) if prepared_payload else {}
        if (
            prepared_english.get("status") == "ready"
            and isinstance(prepared_english.get("message"), str)
            and prepared_english["message"].strip()
        ):
            english_message = prepared_english["message"]
            english_article_count = int(prepared_english.get("articleCount", 0))
            english_article_count = max(
                (send_news_digest(english_message, token, chat_id) for chat_id in chat_ids), default=0
            )
            LOGGER.info("using prepared English digest")
        elif prepared_payload:
            LOGGER.error(
                "prepared English digest unavailable status=%s; continuing scheduled batch",
                prepared_english.get("status", "missing"),
            )
        else:
            try:
                english_message, english_article_count = build_english_digest(
                    briefing_time=english_sent_at,
                    reference_message=message,
                    **scheduled_digest_options(english_sent_at, english=True),
                )
                english_article_count = max(
                    (send_news_digest(english_message, token, chat_id) for chat_id in chat_ids), default=0
                )
                LOGGER.warning("prepared English digest unavailable; used live fallback")
            except Exception:
                english_article_count = 0
                LOGGER.exception("morning English news digest failed; continuing scheduled batch")

    dashboard_card_count = 0
    dashboard_card_source = ""
    dashboard_card_failed = False
    if scheduled_delivery and should_send_dashboard_cards(scheduled_now or datetime.now(KST)):
        from send_telegram_dashboard_cards import DEFAULT_DASHBOARD_URL, render_and_send_dashboard_album

        dashboard_url = os.environ.get("RISK_DASHBOARD_URL", DEFAULT_DASHBOARD_URL)
        try:
            card_paths, card_manifest = render_and_send_dashboard_album(
                token,
                chat_ids,
                dashboard_url=dashboard_url,
                briefing_time=scheduled_now or datetime.now(KST),
            )
            dashboard_card_count = len(card_paths)
            dashboard_card_source = card_manifest.get("marketGeneratedAt", "")
        except Exception:
            dashboard_card_failed = True
            LOGGER.exception(
                "뉴스 발송 완료 · 대시보드 사진 준비 또는 전송 실패. "
                "사진만 복구: scripts/send_telegram_dashboard_cards.py --recover-scheduled-kst '%s'",
                (scheduled_now or datetime.now(KST)).strftime("%Y-%m-%d %H:%M"),
            )

    if scheduled_delivery:
        mark_scheduled_sent(scheduled_now or datetime.now(KST))
    english_summary = (
        f" + {english_article_count} English articles" if english_article_count else ""
    )
    card_summary = (
        f" + {dashboard_card_count} dashboard cards ({dashboard_card_source})"
        if dashboard_card_count
        else ""
    )
    commentary_summary = " + market commentary" if commentary_sent else ""
    failure_summary = " · 부분 완료: 대시보드 사진 미확인/실패" if dashboard_card_failed else ""
    print(
        f"[{datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S %Z')}] "
        f"Sent {article_count} articles{commentary_summary}{english_summary}{card_summary} "
        f"to {len(chat_ids)} Telegram chat(s){failure_summary}"
    )


if __name__ == "__main__":
    main()
