import argparse
import os
from datetime import datetime, time as clock_time, timedelta

from news_digest_cache import (
    load_prepared_digest,
    new_prepared_digest,
    prepared_digest_path,
    write_prepared_digest,
)
from market_briefing_commentary import (
    build_market_commentary,
    should_build_market_commentary,
)
from send_risk_news_digest import (
    KST,
    build_digest,
    build_english_digest,
    configure_logging,
    env_int,
    is_news_business_day,
    load_env_file,
    non_business_day_reason,
    scheduled_digest_options,
    scheduled_times,
    should_send_english_news,
)


def preparation_target_for_now(now, target_times, lead_minutes):
    now_minute = now.replace(second=0, microsecond=0)
    for day_offset in (0, 1):
        target_date = now.date() + timedelta(days=day_offset)
        for hour, minute in target_times:
            target_at = datetime.combine(
                target_date,
                clock_time(hour=hour, minute=minute),
                tzinfo=KST,
            )
            if target_at - timedelta(minutes=lead_minutes) == now_minute:
                return target_at
    return None


def parse_target(value):
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d %H:%M")
    except ValueError as error:
        raise SystemExit("--target must use YYYY-MM-DD HH:MM in KST") from error
    return parsed.replace(tzinfo=KST)


def prepare_for_target(target_at, force=False, cache_dir=None):
    existing = load_prepared_digest(target_at, cache_dir)
    if existing and existing.get("status") == "complete" and not force:
        return existing, False

    payload = new_prepared_digest(target_at)
    payload["leadMinutes"] = env_int("NEWS_DIGEST_PREPARE_MINUTES_BEFORE", 30)
    domestic_options = scheduled_digest_options(target_at)
    window_start = domestic_options.get("published_after")
    payload["windowStartKst"] = (
        window_start.strftime("%Y-%m-%d %H:%M:%S %Z") if window_start else ""
    )
    domestic_error = None
    write_prepared_digest(payload, target_at, cache_dir)
    try:
        domestic_message, domestic_count = build_digest(
            briefing_time=target_at,
            **domestic_options,
        )
        payload["domestic"] = {
            "status": "ready",
            "message": domestic_message,
            "articleCount": domestic_count,
        }
    except Exception as error:
        domestic_error = error
        payload["domestic"] = {
            "status": "failed",
            "message": "",
            "articleCount": 0,
            "error": str(error),
        }
    write_prepared_digest(payload, target_at, cache_dir)

    if domestic_error:
        payload["english"]["status"] = "deferred"
    elif should_send_english_news(target_at):
        try:
            english_options = scheduled_digest_options(target_at, english=True)
            english_message, english_count = build_english_digest(
                briefing_time=target_at,
                reference_message=domestic_message,
                **english_options,
            )
            payload["english"] = {
                "status": "ready",
                "message": english_message,
                "articleCount": english_count,
            }
        except Exception as error:
            payload["english"] = {
                "status": "failed",
                "message": "",
                "articleCount": 0,
                "error": str(error),
            }
    else:
        payload["english"] = {
            "status": "not_required",
            "message": "",
            "articleCount": 0,
        }

    if should_build_market_commentary(target_at):
        try:
            # 분류 장애가 발생해도 검증된 수치 코멘트는 독립적으로 보존한다.
            payload["marketCommentary"] = (build_market_commentary(target_at, force_fallback=True)
                                           if domestic_error else build_market_commentary(target_at))
        except Exception as error:
            payload["marketCommentary"] = {
                "status": "failed",
                "message": "",
                "mode": "",
                "error": str(error),
            }
    else:
        payload["marketCommentary"] = {
            "status": "not_required",
            "message": "",
            "mode": "",
        }

    payload["status"] = "failed" if domestic_error else "complete"
    write_prepared_digest(payload, target_at, cache_dir)
    if domestic_error:
        raise domestic_error
    return payload, True


def parse_args():
    parser = argparse.ArgumentParser(description="Prepare LLM news digests before scheduled send time.")
    parser.add_argument("--only-at-preparation-kst", action="store_true")
    parser.add_argument("--target", help="Explicit target in YYYY-MM-DD HH:MM KST")
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def main():
    load_env_file()
    configure_logging()
    os.environ["LLM_RELEVANCE_MODE"] = "enforce"
    args = parse_args()
    lead_minutes = env_int("NEWS_DIGEST_PREPARE_MINUTES_BEFORE", 30)
    now = datetime.now(KST)

    if args.target:
        target_at = parse_target(args.target)
    else:
        target_at = preparation_target_for_now(now, scheduled_times(), lead_minutes)

    if args.only_at_preparation_kst and target_at is None:
        print(f"[{now.strftime('%Y-%m-%d %H:%M:%S %Z')}] Skipped: not a preparation time")
        return
    if target_at is None:
        raise SystemExit("No preparation target; use --target or --only-at-preparation-kst")

    if not is_news_business_day(target_at.date()):
        reason = non_business_day_reason(target_at.date())
        print(
            f"[{now.strftime('%Y-%m-%d %H:%M:%S %Z')}] "
            f"Skipped: non-business day ({reason})"
        )
        return

    payload, prepared = prepare_for_target(target_at, force=args.force)
    path = prepared_digest_path(target_at)
    action = "Prepared" if prepared else "Skipped existing"
    print(
        f"[{datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S %Z')}] {action} "
        f"{payload['domestic']['articleCount']} domestic + "
        f"{payload['english']['articleCount']} English articles "
        f"+ commentary {payload['marketCommentary']['status']} for "
        f"{target_at.strftime('%Y-%m-%d %H:%M KST')} at {path}"
    )


if __name__ == "__main__":
    main()
