"""Conservative event matching, separate from financial relevance filtering."""

import html
import json
import logging
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


LOGGER = logging.getLogger("market_lab.news_digest.dedupe")
ALIASES = ((r"(?<![a-z0-9])skt(?![a-z0-9])", "sk텔레콤"), ("sk 텔레콤", "sk텔레콤"),
           ("kb證", "kb증권"), ("kb금융그룹", "kb금융"),
           ("미래에셋證", "미래에셋증권"), (r"(?<![a-z0-9])pef(?![a-z0-9])", "사모펀드"),
           ("프라이빗에쿼티", "pe"))
UPDATE_MARKERS = (
    r"단독", r"제재|과징금|징계", r"배상|보상", r"수사|압수수색|기소",
    r"회생.*(?:신청|개시)|파산.*(?:신청|선고)", r"인수\s*완료|거래\s*종결",
    r"승인|인가", r"철회|취소|무산", r"상향|상승|인상", r"하향|하락|인하",
    r"실적|순이익|영업이익", r"불완전판매|손실|피해", r"공시",
    r"정정|재공시|회계\s*오류", r"적자\s*전환",
)
FINANCIAL_ENTITY = re.compile(
    r"[a-z가-힣][a-z0-9가-힣]*(?:금융지주|자산운용|증권|금융|은행|보험|카드|캐피탈)", re.I
)
EARNINGS_ANALYSIS = re.compile(
    r"단독|분석|전망|예상|추정|목표\s*주가|배당|법인세|충당금|건전성|부실|정정|재공시|회계\s*오류"
)
EARNINGS_DOWNSIDE = re.compile(r"감소|급감|하락|적자|손실|둔화|↓|(?<!\d)-\d")


def title_key(title):
    text = unicodedata.normalize("NFKC", html.unescape(title)).casefold()
    text = re.sub(r"\[cn\]\s*$", "", text)
    text = text.replace("↑", "상승").replace("↓", "하락")
    return re.sub(r"[^0-9a-z가-힣\u3400-\u9fff.+%\-]+", "", text)


def event_text(title):
    text = unicodedata.normalize("NFKC", html.unescape(title)).casefold()
    for pattern, replacement in ALIASES:
        text = re.sub(pattern, replacement, text)
    return title_key(text)


def canonical_url(url):
    if not url:
        return ""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"oc", "fbclid", "gclid"}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path,
                       urlencode(sorted(query)), ""))


def number_facts(title):
    text = unicodedata.normalize("NFKC", html.unescape(title)).replace(",", "")
    return {re.sub(r"\s+", "", value) for value in re.findall(
        r"[+-]?\d+(?:\.\d+)?\s*(?:조|억|만|천|%|bp|년|월|일|분기|원|달러)?", text)}


def credit_grades(title):
    return set(re.findall(r"(?<![a-z])(?:aaa|aa|a|bbb|bb|b|ccc|cc|c)[+-]?(?![a-z])", title.casefold()))


def has_new_facts(candidate, reference):
    if number_facts(candidate) - number_facts(reference):
        return True
    if credit_grades(candidate) - credit_grades(reference):
        return True
    candidate = candidate.replace("↑", "상승").replace("↓", "하락")
    reference = reference.replace("↑", "상승").replace("↓", "하락")
    return any(re.search(pattern, candidate, re.I) and not re.search(pattern, reference, re.I)
               for pattern in UPDATE_MARKERS)


@lru_cache(maxsize=4096)
def financial_entities(title):
    text = unicodedata.normalize("NFKC", html.unescape(title)).casefold()
    for pattern, replacement in ALIASES:
        text = re.sub(pattern, replacement, text)
    return frozenset(FINANCIAL_ENTITY.findall(text))


@lru_cache(maxsize=4096)
def earnings_context(title):
    """Only relax numeric blocking for clearly identified, comparable earnings."""
    entities = financial_entities(title)
    quarters = set(re.findall(r"([1-4])\s*분기", title))
    years = set(re.findall(r"(?<!\d)(20\d{2})(?:\s*년|\s+(?=[1-4]\s*분기))", title))
    metrics = {name for name, pattern in (("net", r"순이익|순익"), ("operating", r"영업이익|영업익"))
               if re.search(pattern, title)}
    if (len(entities) != 1 or len(quarters) != 1 or len(years) > 1
            or len(metrics) != 1 or EARNINGS_ANALYSIS.search(title)):
        return None
    scope = "cumulative" if re.search(r"누적|[1-9]\s*개월", title) else "quarter"
    return (next(iter(entities)), next(iter(quarters)), scope, next(iter(metrics)), next(iter(years), None))


def comparable_earnings(candidate, reference):
    left, right = earnings_context(candidate), earnings_context(reference)
    return bool(left and right and left[:4] == right[:4]
                and (not left[4] or not right[4] or left[4] == right[4]))


@lru_cache(maxsize=4096)
def earnings_amount(title):
    text = unicodedata.normalize("NFKC", title).replace(",", "")
    match = re.search(
        r"(?:순이익|순익|영업이익|영업익)\s*(?:은|이|첫|약|총)?\s*"
        r"([+-]?(?:\d+(?:\.\d+)?\s*[조억만천백십](?:\s*[조억만천백십])*\s*)+"
        r"|[+-]?\d+(?:\.\d+)?\s*원)", text
    )
    if not match:
        return None
    scales = {"조": 10**12, "억": 10**8, "만": 10**4, "천": 10**3, "백": 100, "십": 10}
    total = section = number = Decimal(0)
    for token in re.findall(r"\d+(?:\.\d+)?|[조억만천백십]", match[1]):
        if token not in scales:
            number = Decimal(token)
        elif scales[token] < 10000:
            section += number * scales[token]
            number = Decimal(0)
        else:
            total += (section + number) * scales[token]
            section = number = Decimal(0)
    sign = -1 if match[1].lstrip().startswith("-") else 1
    value = sign * (total + section + number)
    approximate = bool(re.match(r"\s*원?\s*(?:돌파|넘|이상|육박)", text[match.end():])
                       or re.search(r"(?:순이익|순익|영업이익|영업익)\s*약", text))
    return value, approximate


def earnings_numbers_conflict(candidate, reference):
    left, right = earnings_amount(candidate), earnings_amount(reference)
    if left and right:
        # A threshold headline such as "1 trillion surpassed" is less precise
        # than an exact amount. Never permit large discrepancies as rounding.
        tolerance = Decimal("0.10") if left[1] or right[1] else Decimal("0.01")
        if abs(left[0] - right[0]) > max(abs(left[0]), abs(right[0])) * tolerance:
            return True
    def growth_rate(title):
        rates = re.findall(r"([+-]?\d+(?:\.\d+)?)\s*%", title)
        basis = {name for name, pattern in (("yoy", r"전년|동기"), ("qoq", r"전\s*분기"))
                 if re.search(pattern, title)}
        return (Decimal(rates[0]), basis) if len(rates) == 1 and len(basis) == 1 else None
    left, right = growth_rate(candidate), growth_rate(reference)
    if left and right:
        if left[1] != right[1]:
            return True
        tolerance = max(Decimal("0.5"), min(Decimal("2"), max(abs(left[0]), abs(right[0])) * Decimal("0.03")))
        return abs(left[0] - right[0]) > tolerance
    return False


def distinct_subjects(candidate, reference):
    left, right = financial_entities(candidate), financial_entities(reference)
    if left and right and left.isdisjoint(right):
        return True
    # Short-sale restrictions are issuer-specific, even on the same calendar day.
    pattern = r"^\s*(?:\[[^]]+\]\s*)?([a-zA-Z0-9가-힣]+)[,，\s]+.*공매도.*금지"
    left, right = re.search(pattern, candidate), re.search(pattern, reference)
    return bool(left and right and left[1].casefold() != right[1].casefold())


def may_compare_event(candidate, reference):
    if distinct_subjects(candidate, reference):
        return False
    left, right = earnings_context(candidate), earnings_context(reference)
    if left and right and not comparable_earnings(candidate, reference):
        return False
    if left and right and earnings_numbers_conflict(candidate, reference):
        return False
    if (right and EARNINGS_ANALYSIS.search(candidate)
            and not EARNINGS_ANALYSIS.search(reference)):
        return False
    if (left and right and EARNINGS_DOWNSIDE.search(candidate)
            and not EARNINGS_DOWNSIDE.search(reference)):
        return False
    if not has_new_facts(candidate, reference):
        return True
    if not comparable_earnings(candidate, reference):
        return False
    if credit_grades(candidate) - credit_grades(reference):
        return False
    def earnings_direction(title):
        title = re.sub(r"감소|급감|↓", "하락", title)
        return re.sub(r"증가|↑", "상승", title)
    candidate, reference = earnings_direction(candidate), earnings_direction(reference)
    # New earnings numbers go to the judge, not straight to removal. Lifecycle
    # changes and downside reporting still cannot be overridden by the model.
    return not any(re.search(pattern, candidate, re.I) and not re.search(pattern, reference, re.I)
                   for pattern in UPDATE_MARKERS if pattern != r"실적|순이익|영업이익")


def record_for(article):
    if isinstance(article, dict):
        return article
    return {"title": article.title_ko or article.title, "url": article.link,
            "description": article.description}


class RecentArticles:
    def __init__(self, records=()):
        self.records = list(records)
        self.titles = {title_key(row["title"]) for row in self.records}
        self.by_url = {}
        for row in self.records:
            key = canonical_url(row.get("url", ""))
            if key:
                self.by_url.setdefault(key, []).append(row)

    def contains(self, article):
        row = record_for(article)
        if title_key(row["title"]) in self.titles:
            return True
        return any(not has_new_facts(row["title"], previous["title"])
                   for previous in self.by_url.get(canonical_url(row.get("url", "")), []))


def grams(title):
    text = event_text(title)
    return {text[i:i + 2] for i in range(len(text) - 1)}


def similarity(left, right):
    common = len(left & right)
    return 2 * common / (len(left) + len(right)) if common >= 4 else 0


class EventDeduper:
    def __init__(self, judge=None, max_calls=3):
        self.judge = judge
        self.remaining_calls = max_calls
        self.decisions = {}

    def select(self, articles, references=(), *, max_calls=None):
        calls_used = 0
        call_limit = self.remaining_calls if max_calls is None else min(max_calls, self.remaining_calls)
        recent = RecentArticles(references)
        candidates = [article for article in articles if not recent.contains(article)]
        rows = [record_for(article) for article in candidates]
        # Prefer exclusive and fact-rich reporting; preserve original ordering on output.
        order = sorted(range(len(rows)), key=lambda i: (
            -int("단독" in rows[i]["title"]), -len(number_facts(rows[i]["title"])),
            -len(rows[i]["title"]), i))
        unique_references = {}
        for row in recent.records:
            unique_references.setdefault(title_key(row["title"]), row)
        nodes = [("h", i, row) for i, row in enumerate(unique_references.values())]
        nodes += [("c", i, rows[i]) for i in order]
        fingerprints = [grams(row["title"]) for _, _, row in nodes]
        pairs = []
        for i, (kind, _, row) in enumerate(nodes):
            if kind == "h":
                continue
            for j in range(i):
                ref = nodes[j][2]
                if not may_compare_event(row["title"], ref["title"]):
                    continue
                score = similarity(fingerprints[i], fingerprints[j])
                if score >= 0.27:
                    key = (title_key(row["title"]), title_key(ref["title"]))
                    pairs.append((score, i, j, key))
        def priority(pair):
            _, i, j, _ = pair
            earnings = comparable_earnings(nodes[i][2]["title"], nodes[j][2]["title"])
            return (earnings, nodes[j][0] == "c", -j if earnings else pair[0], pair[0])

        unchecked, by_candidate = set(), defaultdict(list)
        for pair in sorted(pairs, key=priority, reverse=True):
            if pair[3] not in self.decisions and pair[3] not in unchecked:
                unchecked.add(pair[3])
                by_candidate[pair[1]].append(pair)
        # Give each candidate its best comparison before spending the limited
        # budget on many near-identical combinations from one dense cluster.
        pending = []
        while by_candidate:
            heads = [group.pop(0) for group in by_candidate.values()]
            pending.extend(sorted(heads, key=priority, reverse=True))
            by_candidate = {i: group for i, group in by_candidate.items() if group}
        while self.judge and pending and self.remaining_calls > 0 and calls_used < call_limit:
            batch, wire = [], []
            while pending and len(batch) < 24:
                pair = pending[0]
                def brief(row):
                    return {"title": row["title"][:240],
                            "description": row.get("description", "")[:100]}
                item = {"id": len(batch), "candidate": brief(nodes[pair[1]][2]),
                        "reference": brief(nodes[pair[2]][2])}
                if comparable_earnings(item["candidate"]["title"], item["reference"]["title"]):
                    item["comparison"] = "same_period_earnings"
                if batch and len(json.dumps(wire + [item], ensure_ascii=False).encode()) > 14000:
                    break
                batch.append(pending.pop(0))
                wire.append(item)
            self.remaining_calls -= 1
            calls_used += 1
            try:
                duplicate_ids = self.judge(wire)
                if (not isinstance(duplicate_ids, list) or any(type(i) is not int or not 0 <= i < len(batch)
                                                            for i in duplicate_ids)):
                    raise ValueError("Invalid event duplicate IDs")
                for i, pair in enumerate(batch):
                    self.decisions[pair[3]] = i in duplicate_ids
            except Exception as error:
                # Event grouping is optional: uncertainty must not suppress financial news.
                LOGGER.warning("news_event_dedupe unavailable: %s; keeping unconfirmed articles", type(error).__name__)
                self.remaining_calls = 0
                break
        edges = {(i, j) for _, i, j, key in pairs if self.decisions.get(key) is True}
        kept_nodes, kept_ids = set(), set()
        for i, (kind, index, row) in enumerate(nodes):
            if kind == "h":
                kept_nodes.add(i)
                continue
            duplicate_of = next((j for j in sorted(kept_nodes) if (i, j) in edges), None)
            if duplicate_of is not None:
                LOGGER.info("news_event_duplicate %s", json.dumps({
                    "title": row["title"], "representative": nodes[duplicate_of][2]["title"],
                    "previously_sent": nodes[duplicate_of][0] == "h"}, ensure_ascii=False))
                continue
            kept_nodes.add(i)
            kept_ids.add(index)
        result = [article for i, article in enumerate(candidates) if i in kept_ids]
        LOGGER.info("news_event_dedupe_summary input=%d exact_removed=%d event_removed=%d "
                    "eligible_pairs=%d unchecked_pairs=%d calls=%d remaining_calls=%d",
                    len(articles), len(articles) - len(candidates), len(candidates) - len(result),
                    len(pairs), len(pending), calls_used, self.remaining_calls)
        return result
