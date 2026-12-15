import json
import os
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = ROOT / "data" / "news-digest-prepared"
CACHE_SCHEMA_VERSION = 2


def cache_dir_from_env():
    configured = Path(os.environ.get("NEWS_DIGEST_PREPARED_CACHE_DIR", str(DEFAULT_CACHE_DIR)))
    return configured if configured.is_absolute() else ROOT / configured


def target_key(target_at):
    return target_at.strftime("%Y-%m-%d-%H%M")


def target_label(target_at):
    return target_at.strftime("%Y-%m-%d %H:%M %Z")


def prepared_digest_path(target_at, cache_dir=None):
    active_dir = Path(cache_dir) if cache_dir is not None else cache_dir_from_env()
    return active_dir / f"{target_key(target_at)}.json"


def new_prepared_digest(target_at, prepared_at=None):
    active_prepared_at = prepared_at or datetime.now(target_at.tzinfo)
    return {
        "schemaVersion": CACHE_SCHEMA_VERSION,
        "targetKey": target_key(target_at),
        "targetAtKst": target_label(target_at),
        "preparedAtKst": target_label(active_prepared_at),
        "status": "preparing",
        "domestic": {"status": "pending", "message": "", "articleCount": 0},
        "english": {"status": "pending", "message": "", "articleCount": 0},
        "marketCommentary": {"status": "pending", "message": "", "mode": ""},
    }


def write_prepared_digest(payload, target_at, cache_dir=None):
    path = prepared_digest_path(target_at, cache_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return path


def load_preparation_state(target_at, cache_dir=None):
    path = prepared_digest_path(target_at, cache_dir)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("schemaVersion") != CACHE_SCHEMA_VERSION:
        return None
    if payload.get("targetKey") != target_key(target_at):
        return None
    return payload


def load_prepared_digest(target_at, cache_dir=None):
    payload = load_preparation_state(target_at, cache_dir)
    if payload is None:
        return None
    domestic = payload.get("domestic", {})
    if not isinstance(domestic, dict) or domestic.get("status") != "ready":
        return None
    if not isinstance(domestic.get("message"), str) or not domestic["message"].strip():
        return None
    return payload
