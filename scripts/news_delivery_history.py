"""Recipient-scoped history of acknowledged news, never merely prepared news."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
from html.parser import HTMLParser
import os
from pathlib import Path
import sqlite3

from news_deduplication import RecentArticles, canonical_url, title_key


ROOT = Path(__file__).resolve().parents[1]


def history_path():
    path = Path(os.environ.get("NEWS_DIGEST_HISTORY_PATH", "data/news-delivery/history.sqlite3"))
    return path if path.is_absolute() else ROOT / path


def history_hours():
    return max(0, float(os.environ.get("NEWS_DIGEST_RECENT_HOURS", "24")))


def scope_key(token, chat_id):
    # A token rotation does not change a bot's identity. Never persist the secret.
    bot_id = token.split(":", 1)[0]
    return hashlib.sha256(f"{bot_id}:{chat_id}".encode()).hexdigest()


class ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.url = None
        self.parts = []
        self.plain = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.url = dict(attrs).get("href")
            self.parts = []

    def handle_data(self, data):
        self.plain.append(data)
        if self.url is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.url is not None:
            self.links.append({"title": "".join(self.parts), "url": self.url})
            self.url = None


def message_articles(message):
    rows = []
    for line_number, line in enumerate(message.splitlines()):
        if not line.lstrip().startswith("• "):
            continue
        parser = ArticleParser()
        parser.feed(line.lstrip()[2:])
        entries = parser.links or [{"title": "".join(parser.plain).strip(), "url": ""}]
        for row in entries:
            if not row["title"]:
                continue
            rows.append({**row, "line": line_number})
    return rows


def without_recent(message, records):
    recent = RecentArticles(records)
    articles = message_articles(message)
    removed = {row["line"] for row in articles if recent.contains(row)}
    if not removed:
        return message, len(articles)
    lines = [line for i, line in enumerate(message.splitlines()) if i not in removed]
    paragraphs = []
    for paragraph in "\n".join(lines).split("\n\n"):
        if paragraph.lstrip().startswith("<b>[") and not message_articles(paragraph):
            continue
        if paragraph.strip():
            paragraphs.append(paragraph.strip())
    count = len(articles) - len(removed)
    if not count:
        paragraphs.append("중복을 제외한 새 금융뉴스가 없습니다.")
    return "\n\n".join(paragraphs), count


class DeliveryHistory:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else history_path()

    def recent(self, token, chat_id, now=None):
        if not self.path.exists() or history_hours() == 0:
            return []
        stamp = (now or datetime.now(timezone.utc)).timestamp()
        with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as db:
            rows = db.execute(
                "SELECT title, url FROM deliveries WHERE scope=? AND sent_at>? AND sent_at<=? ORDER BY sent_at DESC",
                (scope_key(token, chat_id), stamp - history_hours() * 3600, stamp),
            ).fetchall()
        return [{"title": title, "url": url} for title, url in rows]

    def common_recent(self, token, chat_ids, now=None):
        if not token or not chat_ids:
            return []
        histories = [self.recent(token, chat, now) for chat in chat_ids]
        # Only skip at collection when every intended recipient already has it.
        indexes = [RecentArticles(rows) for rows in histories[1:]]
        return [row for row in histories[0] if all(index.contains(row) for index in indexes)]

    def record(self, records, token, chat_id, sent_at=None):
        if not records:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = (sent_at or datetime.now(timezone.utc)).timestamp()
        scope = scope_key(token, chat_id)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS deliveries (scope TEXT, identity TEXT, title TEXT, url TEXT, "
                       "sent_at REAL, PRIMARY KEY (scope, identity))")
            db.execute("CREATE INDEX IF NOT EXISTS delivery_time ON deliveries(scope, sent_at)")
            for row in records:
                url = canonical_url(row.get("url", ""))
                identity = hashlib.sha256(f"{url}|{title_key(row['title'])}".encode()).hexdigest()
                db.execute("INSERT INTO deliveries VALUES (?, ?, ?, ?, ?) ON CONFLICT(scope, identity) "
                           "DO UPDATE SET sent_at=max(sent_at,excluded.sent_at)",
                           (scope, identity, row["title"], url, stamp))
            db.execute("DELETE FROM deliveries WHERE sent_at<?", (stamp - max(168, history_hours()) * 3600,))
        self.path.chmod(0o600)

    @contextmanager
    def delivery_lock(self, token, chat_id):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.path.parent / f"{scope_key(token, chat_id)}.lock"
        with path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
