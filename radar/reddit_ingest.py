"""Ingest browser-collected Reddit posts into the shared SQLite news store.

Usage (from project root):

    python3 -m radar.reddit_ingest posts.json
    python3 -m radar.reddit_ingest posts.json --db ./data/radar.db

Does not call DeepSeek. New rows stay pending for the next `python3 run.py`.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from radar.db import connect, insert_article, sync_sources
from radar.dedup import clean_url, url_hash

UTC = timezone.utc

# Known aliases only. Unknown subreddits are rejected; no source is invented.
SOURCE_ALIASES = {
    "reddit_nottheonion": "reddit_nottheonion",
    "nottheonion": "reddit_nottheonion",
    "r/nottheonion": "reddit_nottheonion",
    "reddit_crazyideas": "reddit_crazyideas",
    "crazyideas": "reddit_crazyideas",
    "r/crazyideas": "reddit_crazyideas",
    "reddit_showerthoughts": "reddit_showerthoughts",
    "showerthoughts": "reddit_showerthoughts",
    "r/showerthoughts": "reddit_showerthoughts",
    "reddit_boringdystopia": "reddit_boringdystopia",
    "boringdystopia": "reddit_boringdystopia",
    "r/boringdystopia": "reddit_boringdystopia",
    "reddit_localllama": "reddit_localllama",
    "localllama": "reddit_localllama",
    "r/localllama": "reddit_localllama",
    "reddit_openai": "reddit_openai",
    "openai": "reddit_openai",
    "r/openai": "reddit_openai",
}


def normalize_subreddit_key(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = text.strip("/")
    lower = text.lower()
    prefixes = (
        "https://www.reddit.com/",
        "http://www.reddit.com/",
        "https://reddit.com/",
        "http://reddit.com/",
        "www.reddit.com/",
        "reddit.com/",
    )
    for prefix in prefixes:
        if lower.startswith(prefix):
            text = text[len(prefix) :]
            break
    text = text.strip("/")
    if text.lower().endswith(".rss"):
        text = text[: -len(".rss")]
    # drop trailing path after subreddit name, e.g. r/foo/hot
    parts = [p for p in text.split("/") if p]
    if len(parts) >= 2 and parts[0].lower() == "r":
        text = f"r/{parts[1]}"
    elif len(parts) == 1 and parts[0].lower().startswith("r/"):
        text = parts[0]
    return text.strip().lower()


def resolve_source_id(item: dict[str, Any], known_ids: set[str]) -> str:
    raw = item.get("source_id") or item.get("subreddit") or ""
    key = normalize_subreddit_key(raw)
    source_id = SOURCE_ALIASES.get(key)
    if source_id and source_id in known_ids:
        return source_id
    # allow exact known id even if typography differs after normalize
    if isinstance(raw, str) and raw.strip() in known_ids:
        sid = raw.strip()
        if sid.startswith("reddit_") or sid in SOURCE_ALIASES.values():
            return sid
    raise ValueError(f"unknown subreddit or source_id: {raw!r}")


def _published_at(item: dict[str, Any]) -> str | None:
    raw = item.get("published_at")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    created = item.get("created_utc")
    if created is None or created == "":
        return None
    try:
        ts = float(created)
    except (TypeError, ValueError):
        return None
    # allow millisecond timestamps
    if ts > 1e12:
        ts = ts / 1000.0
    return datetime.fromtimestamp(ts, tz=UTC).replace(microsecond=0).isoformat()


def _snapshot(item: dict[str, Any], title: str) -> str:
    for key in ("snapshot", "body", "selftext"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())
    return title


def _known_reddit_ids(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT source_id FROM sources WHERE source_type = 'reddit'"
    ).fetchall()
    return {str(row["source_id"]) for row in rows}


def ingest_items(
    conn: sqlite3.Connection,
    items: list[dict[str, Any]],
    *,
    sync: bool = True,
) -> dict[str, int]:
    if sync:
        sync_sources(conn)
    known = _known_reddit_ids(conn)
    if not isinstance(items, list):
        raise ValueError("JSON root must be a list of post objects")

    inserted = 0
    skipped = 0
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each post must be a JSON object")
        source_id = resolve_source_id(item, known)
        title = " ".join(str(item.get("title") or "").split())
        url = str(item.get("url") or "").strip()
        if not title:
            raise ValueError(f"missing title for source {source_id}")
        if not url:
            raise ValueError(f"missing url for {title!r}")
        original_url = clean_url(url) or url
        digest = url_hash(original_url)
        article_id = insert_article(
            conn,
            source_id=source_id,
            original_url=original_url,
            url_hash=digest,
            title=title,
            content_snapshot=_snapshot(item, title),
            published_at=_published_at(item),
        )
        if article_id is None:
            skipped += 1
        else:
            inserted += 1
    return {"inserted": inserted, "skipped": skipped}


def ingest_file(
    path: Path,
    *,
    db_path: str | Path | None = None,
) -> dict[str, int]:
    raw = path.read_text(encoding="utf-8")
    payload = json.loads(raw)
    conn = connect(db_path)
    try:
        return ingest_items(conn, payload, sync=True)
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ingest Reddit posts into data/radar.db (pending, no scoring)"
    )
    parser.add_argument(
        "json_path",
        help="Path to a JSON list of posts (title, url, subreddit or source_id)",
    )
    parser.add_argument("--db", dest="db_path", default=None, help="Override SQLite path")
    args = parser.parse_args(argv)
    path = Path(args.json_path)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.is_file():
        print(f"[reddit_ingest] file not found: {path}", file=sys.stderr)
        return 2
    try:
        stats = ingest_file(path, db_path=args.db_path)
    except Exception as exc:  # noqa: BLE001
        print(f"[reddit_ingest] ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"[reddit_ingest] inserted={stats['inserted']} skipped={stats['skipped']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
