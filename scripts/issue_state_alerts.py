"""실제로 게시된 이슈의 수준·방향 변화를 개인 승인방에만 전달합니다."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
import math
from typing import Callable
import urllib.error
import urllib.request

from scripts.issue_radar_llm import KST, fingerprint, parsed_time
from scripts.issue_evidence import MAX_SPAN_HOURS, MIN_REPORTS, POLICY_VERSION
from scripts.issue_review_store import ReviewStore

PUBLIC_URL = "https://ymh1989.github.io/market-risk-dashboard/data/risk-dashboard.json"
DASHBOARD_URL = "https://ymh1989.github.io/market-risk-dashboard/#market-issues"
POLL_SECONDS = 300
KEY = "issueStateAlerts"
LEVELS = {"보통", "주의", "경계"}
DIRECTIONS = {"악화", "완화", "혼조", "뚜렷한 변화 없음"}
LIFECYCLES = {"active": "활성", "watch": "관찰", "archived": "보관"}


def fetch_published_radar(etag: str | None = None) -> tuple[dict | None, str | None]:
    """조건부 조회로 미게시 로컬 파일과 동일 파일의 반복 다운로드를 피합니다."""
    headers = {"Cache-Control": "no-cache", "User-Agent": "market-lab-issue-state/1.0"}
    if etag:
        headers["If-None-Match"] = etag
    request = urllib.request.Request(PUBLIC_URL, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = response.read(8_000_001)
            if len(payload) > 8_000_000:
                raise ValueError("공개 대시보드 크기 제한 초과")
            data = json.loads(payload)
            sections = [s for s in data["sections"] if s.get("id") == "market"]
            if len(sections) != 1 or not isinstance(sections[0].get("issueRadar"), dict):
                raise ValueError("공개 시장 이슈 판독 없음")
            return sections[0]["issueRadar"], response.headers.get("ETag")
    except urllib.error.HTTPError as error:
        if error.code == 304:
            return None, etag
        raise


def finite(value: object) -> bool:
    """JSON의 비정상 수치와 불리언을 수치로 해석하지 않습니다."""
    return type(value) in {int, float} and math.isfinite(value)


def fresh_date(value: object, now: datetime) -> bool:
    """기존 레이더와 같은 공통 평일 5일 기준이며 미래 날짜는 제외합니다."""
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        return False
    lag = (now.astimezone(KST).date() - day).days
    return 0 <= lag <= 10 and sum((day + timedelta(days=i)).weekday() < 5 for i in range(1, lag + 1)) <= 5


def reading_snapshot(issue: dict, now: datetime) -> dict | None:
    """자료가 충분한 판독만 축약하며 기사 수집 실패는 시장수치와 구분합니다."""
    reading = issue.get("reading", {})
    metrics = [m for m in issue.get("metrics", []) if m.get("riskSign")]
    components = reading.get("scoreComponents", [])
    if (reading.get("partial") is not False or reading.get("level") not in LEVELS
            or reading.get("direction") not in DIRECTIONS or len(metrics) < 2
            or reading.get("available") != len(metrics) or not components
            or not finite(reading.get("levelScore")) or not 0 <= reading["levelScore"] <= 100
            or not fresh_date(reading.get("asOf"), now)):
        return None
    if any(m.get("status") != "ok" or not fresh_date(m.get("asOf"), now)
           or not finite(m.get("change1w")) for m in metrics):
        return None
    if any(not c.get("id") or not finite(c.get("value")) or not fresh_date(c.get("date"), now) for c in components):
        return None
    dates = {"metric:" + m["id"]: m["asOf"] for m in metrics}
    dates.update({"score:" + c["id"]: c["date"] for c in components})
    if len(dates) != len(metrics) + len(components):
        return None
    top = max(components, key=lambda c: c["value"])
    return {"level": reading["level"], "direction": reading["direction"], "score": reading["levelScore"],
            "asOf": reading["asOf"], "dates": dates,
            "topScore": {"label": str(top.get("label", top["id"]))[:80], "value": top["value"]},
            "metrics": [{"label": str(m.get("label", m["id"]))[:80], "change1w": m["change1w"],
                         "deltaUnit": str(m.get("deltaUnit", ""))[:12], "asOf": m["asOf"]} for m in metrics[:3]]}


def comparable(previous: dict, current: dict) -> bool:
    """구성 카드 누락 또는 원자료 기준일 후퇴를 완화 신호로 전달하지 않습니다."""
    before, after = previous["dates"], current["dates"]
    return before.keys() == after.keys() and all(after[key] >= before[key] for key in before)


def notification_text(event: dict) -> str:
    """위험 수준·변화 방향·승인 상태를 서로 다른 축으로 설명합니다."""
    lines = ["[시장 이슈 상태 변화]", event["title"], ""]
    before, after = event["before"], event["after"]
    if event["readingChanged"]:
        left, right = before["reading"], after["reading"]
        lines += [f"위험 수준: {left['level']} → {right['level']}",
                  f"변화 방향: {left['direction']} → {right['direction']}",
                  f"연결카드 최고 점수: {left['score']:.1f} → {right['score']:.1f} / 100"]
        if left["direction"] == "악화" and right["direction"] != "악화" and right["level"] == "경계":
            lines += ["악화 방향 판정 해제 · 현재 위험 수준은 경계 유지"]
        lines += ["", "현재 판독 근거", f"• {right['topScore']['label']}: {right['topScore']['value']:.1f}점",
                  "방향 입력 · 최근 5개 관측 변화"]
        for metric in right["metrics"]:
            lines.append(f"• {metric['label']}: {metric['change1w']:+.2f}{metric['deltaUnit']} ({metric['asOf']})")
    if before["lifecycle"] != after["lifecycle"]:
        lines += [f"승인 상태: {LIFECYCLES[before['lifecycle']]} → {LIFECYCLES[after['lifecycle']]}"]
    published = parsed_time(event["publishedAt"])
    lines += ["", f"홈페이지 판독 갱신: {published:%m/%d %H:%M} KST", "개인방 전용 · 시장점수·승인 규칙 변경 없음", DASHBOARD_URL]
    return "\n".join(lines)


def record_snapshot(store: ReviewStore, radar: dict, etag: str | None, now: datetime) -> None:
    """비교 기준과 미발송 알림을 함께 저장해 재시작 시 중복 생성하지 않습니다."""
    stamp = parsed_time(radar.get("generatedAt"))
    if not stamp or not -timedelta(minutes=5) <= now - stamp <= timedelta(hours=48):
        raise ValueError("공개 이슈 판독 생성시각 지연·이상")
    issues = radar.get("issues")
    if not isinstance(issues, list):
        raise ValueError("공개 이슈 목록 형식 오류")
    ids = [item.get("id") for item in issues]
    if any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
        raise ValueError("공개 이슈 ID 누락·중복")
    with store.transaction() as db:
        state = store._get(db, KEY, {})
        last = parsed_time(state.get("publishedAt"))
        if last and stamp < last:
            raise ValueError("공개 이슈 판독 생성시각 후퇴")
        if last == stamp:
            state.update(checkedAt=now.isoformat(), etag=etag)
            store._put(db, KEY, state)
            return
        baseline, outbox = state.setdefault("baseline", {}), state.setdefault("outbox", [])
        skipped = []
        for issue in issues:
            identifier = issue["id"]
            lifecycle = issue.get("lifecycle", {}).get("state", "active")
            if lifecycle not in LIFECYCLES:
                skipped.append(identifier)
                continue
            previous = baseline.get(identifier)
            version = issue.get("lifecycle", {}).get("version", 0)
            current = {"lifecycle": lifecycle, "version": version, "reading": None}
            reading = reading_snapshot(issue, now) if lifecycle != "archived" else None
            old_reading = previous.get("reading") if previous else None
            # 보관 전환·재활성화 시 동결 판독을 새 시장 변화로 비교하지 않습니다.
            if reading and old_reading and previous["lifecycle"] != "archived" and not comparable(old_reading, reading):
                reading = None
            if not reading and lifecycle != "archived":
                skipped.append(identifier)
            current["reading"] = reading or (old_reading if previous and previous["lifecycle"] == lifecycle else None)
            changed = bool(reading and old_reading and previous["lifecycle"] != "archived"
                           and (reading["level"], reading["direction"]) != (old_reading["level"], old_reading["direction"]))
            if previous and (changed or previous["lifecycle"] != lifecycle):
                event = {"issueId": identifier, "title": str(issue.get("title", identifier))[:180],
                         "publishedAt": stamp.isoformat(), "detectedAt": now.isoformat(),
                         "before": previous, "after": current, "readingChanged": changed}
                event["id"] = fingerprint(event)
                outbox.append(event)
            baseline[identifier] = current
        # 목록에서 사라진 이슈는 해결·보관으로 추측하지 않고 마지막 기준을 보존합니다.
        state.update(publishedAt=stamp.isoformat(), checkedAt=now.isoformat(), etag=etag,
                     heldIssues=skipped, publishedIds=ids)
        state.setdefault("initializedAt", now.isoformat())
        store._put(db, KEY, state)


def notify_verified_followups(store: ReviewStore, bot, now: datetime) -> None:
    """독립 보도 검증과 최신 공개 판독을 모두 통과한 기존 이슈만 개인방에 전달한다."""
    owner = store.get("ownerId")
    discovery = store.get("discovery", {})
    if (type(owner) is not int or owner <= 0 or not discovery.get("followups")
            or discovery.get("status") not in {"ok", "partial"}):
        return
    state = store.get(KEY, {})
    published = parsed_time(state.get("publishedAt"))
    attempted = parsed_time(discovery.get("attemptedAt"))
    if (not attempted or not timedelta(0) <= now - attempted <= timedelta(hours=2)
            or not published or not timedelta(0) <= now - published <= timedelta(hours=26)):
        return
    active = {item["definition"]["id"] for item in store.registry()
              if item["lifecycle"]["state"] in {"active", "watch"}}
    sent = store.get("privateFollowupAlerts", {})
    for item in discovery["followups"]:
        key = item.get("issueId")
        evidence_id = item.get("evidenceId")
        proof = item.get("corroboration", {})
        news_at = parsed_time(item.get("newsAt"))
        if (key not in active or key not in state.get("publishedIds", []) or not evidence_id
                or key in state.get("heldIssues", [])
                or proof.get("policyVersion") != POLICY_VERSION or proof.get("sourceGroups", 0) < MIN_REPORTS
                or proof.get("spanHours", 99) > MAX_SPAN_HOURS
                or not news_at or not timedelta(0) <= now - news_at <= timedelta(hours=24)):
            continue
        current = state.get("baseline", {}).get(key, {})
        reading = current.get("reading") or {}
        if (current.get("lifecycle") not in {"active", "watch"} or reading.get("level") != "경계"
                or reading.get("direction") != "악화" or not fresh_date(reading.get("asOf"), now)):
            continue
        last = sent.get(key, {})
        last_at = parsed_time(last.get("sentAt"))
        if last.get("evidenceId") == evidence_id or (last_at and now - last_at < timedelta(days=1)):
            continue
        # 직전에 같은 이슈의 상태 변화가 발송됐거나 대기 중이면 한 번만 알린다.
        if any(event["issueId"] == key and (parsed_time(event.get("sentAt")) or now) >= attempted - timedelta(hours=2)
               for event in state.get("history", []) + state.get("outbox", [])):
            continue
        text = (f"[시장 이슈 후속 보도] {item['issue']}\n"
                f"시장 판독: 경계 · 악화 ({reading['asOf']})\n"
                f"독립 출처 {proof['sourceGroups']}개 · {proof['spanHours']:g}시간 이내 집중 보도\n"
                f"최근 기사: {item['headline']}\n기존 이슈 · 별도 승인 불필요\n{DASHBOARD_URL}")
        result = bot.call("sendMessage", chat_id=owner, text=text, disable_web_page_preview=True)
        if not isinstance(result, dict) or not result.get("message_id"):
            raise RuntimeError("후속 보도 알림 발송 확인 실패")
        sent[key] = {"sentAt": now.isoformat(), "evidenceId": evidence_id}
        store.put("privateFollowupAlerts", sent)


def notify_published_issue_changes(store: ReviewStore, bot, now: datetime,
                                   fetcher: Callable = fetch_published_radar) -> None:
    """5분마다 게시본을 비교하고 등록된 개인 계정에만 미발송 변화를 알립니다."""
    owner = store.get("ownerId")
    if type(owner) is not int or owner <= 0:
        return
    state = store.get(KEY, {})
    checked = parsed_time(state.get("checkedAt"))
    fetch_error = None
    if not checked or now - checked >= timedelta(seconds=POLL_SECONDS):
        try:
            radar, etag = fetcher(state.get("etag"))
            if radar is None:
                if not state.get("initializedAt"):
                    raise ValueError("초기 비교 기준 없이 변경 없음 응답")
                state.update(checkedAt=now.isoformat(), etag=etag)
                store.put(KEY, state)
            else:
                record_snapshot(store, radar, etag, now)
        except Exception as error:
            # 홈페이지 조회가 실패해도 이미 확인한 변화의 발송 재시도는 유지합니다.
            fetch_error = error
    state = store.get(KEY, {})
    for event in list(state.get("outbox", []))[:5]:
        result = bot.call("sendMessage", chat_id=owner, text=notification_text(event), disable_web_page_preview=True)
        if not isinstance(result, dict) or not result.get("message_id"):
            raise RuntimeError("상태 변화 알림 발송 확인 실패")
        with store.transaction() as db:
            state = store._get(db, KEY, {})
            state["outbox"] = [item for item in state.get("outbox", []) if item["id"] != event["id"]]
            history = state.setdefault("history", [])
            history.append({**event, "sentAt": now.isoformat(), "messageId": result["message_id"]})
            state["history"] = history[-50:]
            state["lastSentAt"] = now.isoformat()
            store._put(db, KEY, state)
    if fetch_error is not None:
        raise fetch_error
    notify_verified_followups(store, bot, now)


def status_text(store: ReviewStore) -> str:
    """개인 /status 명령에 비교 기준과 발송 대기 상태를 표시합니다."""
    state = store.get(KEY, {})
    stamp = parsed_time(state.get("checkedAt"))
    return ("상태 변화: 게시본 5분 간격 확인 · 개인방 전용\n"
            + (f"최근 확인 {stamp:%m/%d %H:%M} KST · 발송 대기 {len(state.get('outbox', []))}건"
               f" · 자료 확인 보류 {len(state.get('heldIssues', []))}건" if stamp else "최초 비교 기준 대기"))
