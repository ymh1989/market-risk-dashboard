"""게시된 마감 점수와 장중 동시간대 거래량만 읽는다. 당일 재실행은 표본에 넣지 않는다."""

from __future__ import annotations

import json
import math
import statistics
import subprocess
from datetime import datetime

if __package__:
    from .market_session_schedule import KST, SESSION_EXCEPTIONS, breadth_reference_date
else:
    from market_session_schedule import KST, SESSION_EXCEPTIONS, breadth_reference_date


SNAPSHOT = "data/market-risk-snapshot.json"
MIN_SESSIONS = 20


def live_hour(now: datetime) -> int | None:
    """개장 직후·순연일·정각에서 크게 벗어난 재시도는 정시 표본과 섞지 않는다."""
    if (10 <= now.hour <= 15 and now.minute < 5
            and now.date().isoformat() not in SESSION_EXCEPTIONS):
        return now.hour
    return None


def published_snapshots(root, now, previous_date, hour, ref="HEAD"):
    """운영 워크트리의 조상만 조회한다. 커밋 시각은 읽을 파일을 줄이는 용도로만 쓴다."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=8)

    try:
        commits = git("log", "--first-parent", "-720", "--format=%H %at", ref, "--", SNAPSHOT)
        for line in commits.decode().splitlines():
            commit, stamp = line.split()
            local = datetime.fromtimestamp(int(stamp), KST)
            day = local.date().isoformat()
            if hour is None and day < previous_date:
                break
            if not (day == previous_date and local.hour >= 15) and local.hour != hour:
                continue
            if local > now:
                continue
            try:
                yield json.loads(git("show", f"{commit}:{SNAPSHOT}"))
            except (json.JSONDecodeError, subprocess.CalledProcessError):
                continue
    except (OSError, subprocess.SubprocessError) as error:
        print(f"게시 이력 조회 제한: {type(error).__name__}", flush=True)


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def published_close(snapshot, day):
    """가중 항목의 게시값과 반올림된 기여도를 함께 보존한다."""
    if snapshot.get("yahooSymbols", {}).get("kospi", {}).get("lastDate") != day:
        return None
    items = {}
    for item in snapshot.get("indicators", []):
        if not positive(item.get("weight")):
            continue
        if not all(type(item.get(k)) in (int, float) and 0 <= item[k] <= 100 for k in ("value", "contribution")):
            return None
        items[item["id"]] = {k: item[k] for k in ("value", "contribution", "weight")}
    if "trading_activity_heat" not in items:
        return None
    return {"date": day, "runId": snapshot["publication"]["runId"], "indicators": items,
            "score": round(sum(item["contribution"] for item in items.values()), 2)}


def collect_history(snapshots, sessions, hour, keys):
    """최근 60거래일 이내 다섯 종목이 모두 유효한 날짜만 한 번씩 사용한다."""
    close, slots = None, {}
    for snapshot in snapshots:
        publication = snapshot.get("publication") or {}
        if not publication.get("runId"):
            continue
        try:
            captured = datetime.strptime(snapshot["generatedAt"], "%Y-%m-%d %H:%M:%S KST").replace(tzinfo=KST)
        except (KeyError, TypeError, ValueError):
            continue
        day = captured.date().isoformat()
        if day not in sessions:
            continue
        mode = publication.get("mode")
        if (close is None and day == sessions[-1] and mode in ("full", "krx")
                and breadth_reference_date(captured) == captured.date()):
            close = published_close(snapshot, day)
            if close and hour is None:
                break
        if hour is None or mode != "live" or live_hour(captured) != hour or day in slots:
            continue
        symbols = snapshot.get("naverSymbols", {})
        rows = [symbols.get(key, {}) for key in keys]
        if all(row.get("lastDate") == day and positive(row.get("lastVolume")) for row in rows):
            slots[day] = {key: symbols[key]["lastVolume"] for key in keys}
    return close, slots


def volume_context(root, naver_map, now, keys, ref="HEAD"):
    """장중은 동시간대 누적량 기준, 표본이 모자라면 직전 마감 기준으로 구분한다."""
    today = now.date().isoformat()
    dates = sorted({row["date"] for key in keys for row in naver_map[key] if row["date"] < today})[-60:]
    intraday = now.weekday() < 5 and now.hour >= 9 and breadth_reference_date(now) < now.date()
    current = [naver_map[key][-1] for key in keys]
    ready = all(row["date"] == today and positive(row.get("volume")) for row in current)
    hour = live_hour(now) if intraday and ready else None
    close, slots = (collect_history(published_snapshots(root, now, dates[-1], hour, ref), dates, hour, keys)
                    if dates else (None, {}))
    if not intraday:
        return close, None
    context = {"date": today if any(row["date"] == today for row in current) else None,
               "sampleCount": len(slots)}
    if len(slots) >= MIN_SESSIONS:
        context.update(basis="sameHour", hour=hour, averages={
            key: statistics.fmean(row[key] for row in slots.values()) for key in keys
        })
    else:
        context.update(basis="priorClose" if close else "priorDaily", referenceDate=dates[-1] if dates else None)
    return close, context
