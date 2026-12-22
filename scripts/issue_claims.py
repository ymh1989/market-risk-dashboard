"""뉴스 제목에 명시된 수치만 사용한다. 기사 사이에서 기간이나 대상을 빌리지 않는다."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
import unicodedata


FIGURE = re.compile(
    r"(?P<sign>[+-]?)(?P<value>\d+(?:\.\d+)?)\s*"
    r"(?:(?P<scale>조|억|만)(?:\s*(?P<extra>\d+(?:\.\d+)?)\s*억)?\s*(?P<currency>달러|원|엔|유로|위안)?"
    r"|(?P<unit>%포인트|%p|%대|%|bps?|달러|원|엔|위안|유로|포인트|천선|선|배|명|건))", re.I)
SCALE = {"조": 10**12, "억": 10**8, "만": 10**4, None: 1}
PERIOD = re.compile(r"올해|연초이후|연간|지난해|이번달|이달|지난달|오늘|하루|당일|주간|월간|전월대비|전년대비|"
                    r"\d+(?:년|월|거래일|영업일|일|주|개월|분기)(?:간|째)?")
ALIASES = {"연초이후": "올해", "이번달": "이달", "하루": "당일", "오늘": "당일"}
SUBJECT = re.compile(r"외국인|기관|개인|연기금|코스피200|코스피|코스닥|삼성전자|하이닉스|나스닥|엔비디아|"
                     r"미국|독일|프랑스|일본|중국|한국|국채|원달러|브렌트유|wti|두바이유|유가|비트코인")
FLOW = re.compile(r"순매수|순매도|(?<!공)매도|매수|유출|유입|팔자|사자")
MOVE = re.compile(r"급락|폭락|하락|급등|폭등|상승|인상|인하")
STREAK = re.compile(r"\d+(?:거래일|영업일|일|개월|주)연속")
COMPOUND_EOK = re.compile(r"(?<![\d.])(\d{1,12})억(?:(\d{1,4})|(\d)천)만(?=달러|원|엔|유로|위안)")


def combine_eok(match: re.Match) -> str:
    """통화가 명시된 ‘2억 2천만’, ‘2억 2000만’을 한 금액으로 묶는다."""
    man = int(match[2]) if match[2] else int(match[3]) * 1000
    return str(int(match[1]) * SCALE["억"] + man * SCALE["만"])


def canonical(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().replace("−", "-")
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = re.sub(r"[\s'‘’“”·/]", "", text)
    text = COMPOUND_EOK.sub(combine_eok, text)
    text = re.sub(r"佛(?=전통은행|은행|금융|국채|정부)", "프랑스", text)
    text = re.sub(r"(\d+(?:거래일|영업일|일|개월|주))(?:째(?:연속)?|간연속)", r"\1연속", text)
    text = text.replace("↑", "상승").replace("↓", "하락")
    return text.replace("외인", "외국인").replace("kospi", "코스피").replace("kosdaq", "코스닥")


@dataclass(frozen=True)
class Claim:
    value: Decimal
    unit: str
    periods: frozenset[str]
    subjects: frozenset[str]
    direction: str
    qualifier: str = ""


def claims(text: str):
    """복수 숫자는 문장 전체가 아니라 각 숫자 주변의 절에서 대조한다."""
    for clause in re.split(r"[;。!\n]|(?<!\d)\.|\.(?!\d)|,?\s*반면", text):
        clause = canonical(clause)
        matches = list(FIGURE.finditer(clause))
        for i, match in enumerate(matches):
            start = matches[i-1].end() if i else 0
            end = matches[i+1].start() if i+1 < len(matches) else len(clause)
            left = re.split(r"[,]|\.{2,}", clause[start:match.start()])
            right = re.split(r"[,]|\.{2,}", clause[match.end():end])
            # '외국인, 올해 237조원 순매도'의 주체는 쉼표 앞에 있다.
            context = left[-1] + right[0]
            if len(left) > 1 and re.fullmatch(r"(?:외국인|기관|개인|연기금|코스피|코스닥)[은는이가]?", left[-2]):
                context = left[-2] + context
            unit = match["unit"] or match["currency"] or "원"
            unit = {"%포인트": "%p", "bps": "bp"}.get(unit, unit)
            value = Decimal(match["value"]) * SCALE[match["scale"]] + Decimal(match["extra"] or 0) * 10**8
            periods = frozenset(ALIASES.get(p, p.removesuffix("간") if p[0].isdigit() else p)
                                for p in PERIOD.findall(context))
            flow = FLOW.search(context) if unit in {"원", "달러", "위안", "엔", "유로"} else None
            move = MOVE.search(context)
            direction = flow_direction(flow[0]) if flow else ""
            if not direction and move:
                direction = "-" if move[0] in {"급락", "하락", "폭락", "인하"} else "+"
            if match["sign"] and direction and match["sign"] != {"순매도": "-", "순매수": "+",
                    "매도": "-", "매수": "+", "유출": "-", "유입": "+"}.get(direction, direction):
                raise ValueError("수치 부호와 방향 불일치")
            bound = re.match(r"이상|초과|이하|미만", right[0])
            qualifier = bound[0] if bound else "약" if left[-1].endswith("약") and unit == "%" else ""
            if bound and match["sign"] == "-":
                raise ValueError("음수 범위는 별도 검증 필요")
            yield Claim(value, unit, periods, frozenset(SUBJECT.findall(context)), direction or match["sign"], qualifier)


def flow_direction(word: str) -> str:
    return {"팔자": "매도", "사자": "매수"}.get(word, word)


def supports(source: Claim, claim: Claim) -> bool:
    if source.qualifier:
        amount_ok = (source.unit, source.value, source.qualifier) == (claim.unit, claim.value, claim.qualifier)
    elif claim.qualifier and source.unit == claim.unit == "%":
        # 정확한 등락률에서만 범위·명시적 근삿값으로 변환한다. 반대 방향 변환은 금지한다.
        if claim.qualifier == "약":
            try:
                rounded = source.value.quantize(claim.value, rounding=ROUND_HALF_UP)
            except InvalidOperation:
                return False
            amount_ok = (rounded == claim.value
                         and abs(source.value - claim.value) <= source.value * Decimal("0.02"))
        else:
            amount_ok = {"이상": source.value >= claim.value, "초과": source.value > claim.value,
                         "이하": source.value <= claim.value, "미만": source.value < claim.value}[claim.qualifier]
        amount_ok = amount_ok and bool(claim.subjects and claim.direction)
    elif claim.qualifier:
        amount_ok = False
    elif source.unit == "%" and claim.unit == "%대":
        amount_ok = claim.value <= source.value < claim.value + 1
    else:
        amount_ok = source.unit == claim.unit and source.value == claim.value
    direction_ok = (not claim.direction or claim.direction == source.direction or
                    (claim.direction in {"매도", "매수"} and source.direction == "순" + claim.direction))
    return amount_ok and claim.periods == source.periods and claim.subjects <= source.subjects and direction_ok


def supports_streak(clause: str, window: str, title: str) -> bool:
    """연속 기간을 같은 절의 시장·주체·매매 방향에 묶는다."""
    actors = set(SUBJECT.findall(clause))
    flows = {flow_direction(w) for w in FLOW.findall(clause)}
    for part in re.split(r"\.{2,}|;|반면|[!?]", canonical(title)):
        if window not in STREAK.findall(part) or not actors <= set(SUBJECT.findall(part)):
            continue
        actual = {flow_direction(w) for w in FLOW.findall(part)}
        if flows and (len(actual) != 1 or not all(w in actual or "순" + w in actual for w in flows)):
            continue
        if MOVE.search(clause) and not set(MOVE.findall(clause)) <= set(MOVE.findall(part)):
            continue
        return True
    return False


def verify_claims(text: str, evidence: list[dict]) -> None:
    targets = list(claims(text))
    titles = [a["title"].split(" - ")[0] for a in evidence]
    for clause in re.split(r"…|;|반면|[!?\n]|(?<!\d)\.|\.(?!\d)", canonical(text)):
        for window in STREAK.findall(clause):
            if not any(supports_streak(clause, window, title) for title in titles):
                raise ValueError("연속 기간이 기사 제목과 불일치")
    if not targets:
        return
    facts = []
    for title in titles:
        try:
            markets = set(re.findall(r"코스피200|코스피|코스닥|나스닥", canonical(title)))
            for fact in claims(title):
                # '코스피 2% 상승…외국인 1조원 순매도'처럼 단일 시장명만 별도 절에 있는 경우.
                if len(markets) == 1 and fact.direction in {"매도", "매수", "순매도", "순매수"}:
                    fact = replace(fact, subjects=fact.subjects | markets)
                facts.append(fact)
        except ValueError:
            continue
    if any(not any(supports(fact, target) for fact in facts) for target in targets):
        raise ValueError("수치·단위·기간·주체·방향이 단일 기사 제목과 불일치")


def flow_event(title: str) -> tuple | None:
    """같은 시장·투자주체·순매매 방향일 때만 표현 차이와 액수를 무시한다."""
    text = canonical(title)
    market = set(re.findall(r"코스피200|코스피|코스닥|국내증시|한국주식|국내주식|국장|일본증시|미국증시|채권|선물", text))
    actors = set(re.findall(r"외국인|기관|개인|연기금", text))
    sides = set(re.findall(r"순매도|순매수|팔자|사자|(?<!공)매도|매수", text))
    if len(market) == len(actors) == len(sides) == 1:
        side = sides.pop()
        return market.pop(), actors.pop(), {"팔자": "순매도", "사자": "순매수", "매도": "순매도", "매수": "순매수"}.get(side, side)
    return None
