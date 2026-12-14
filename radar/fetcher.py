"""Fetch enabled sources. 10s timeout. Five consecutive failures disable the source."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path

import feedparser
import requests
from bs4 import BeautifulSoup

from radar import ROOT, load_config
from radar.db import (
    enabled_sources,
    insert_article,
    mark_fetch_failure,
    mark_fetch_success,
)
from radar.dedup import clean_url, url_hash

UTC = timezone.utc


def snapshot_text(html_or_text: str, limit: int = 500) -> str:
    raw = unescape(html_or_text or "")
    text = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    text = " ".join(text.split())
    return text[:limit]


def _entry_url(entry: dict) -> str:
    link = (entry.get("link") or "").strip()
    if link:
        return link
    for item in entry.get("links") or []:
        href = (item.get("href") or "").strip()
        if href:
            return href
    return ""


def _entry_content(entry: dict) -> str:
    if entry.get("summary"):
        return str(entry["summary"])
    contents = entry.get("content") or []
    if contents:
        return str(contents[0].get("value") or "")
    return str(entry.get("title") or "")


def _entry_published(entry: dict) -> str | None:
    for key in ("published", "updated", "created"):
        value = entry.get(key)
        if not value:
            continue
        try:
            dt = parsedate_to_datetime(value)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone(UTC).replace(microsecond=0).isoformat()
        except (TypeError, ValueError, OverflowError):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(
                    UTC
                ).replace(microsecond=0).isoformat()
            except (TypeError, ValueError):
                continue
    return None


def _download_feed_entries(
    feed_url: str,
    *,
    timeout: int,
    user_agent: str,
    max_entries: int,
) -> list[dict[str, str | None]]:
    """Fetch and parse a single RSS/Atom feed without touching SQLite."""
    response = requests.get(
        feed_url,
        timeout=timeout,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    response.raise_for_status()
    parsed = feedparser.parse(response.content)
    if getattr(parsed, "bozo", False) and not parsed.entries:
        exc = getattr(parsed, "bozo_exception", None)
        raise RuntimeError(f"feed parse failed: {exc}")

    records: list[dict[str, str | None]] = []
    for entry in parsed.entries[:max_entries]:
        url = _entry_url(entry)
        title = " ".join((entry.get("title") or "").split())
        if not url or not title:
            continue
        records.append(
            {
                "original_url": clean_url(url) or url,
                "url_hash": url_hash(url),
                "title": title,
                "content_snapshot": snapshot_text(_entry_content(entry)),
                "published_at": _entry_published(entry),
            }
        )
    return records



X_INBOX_PATH = ROOT / "data" / "x_inbox.json"
X_INBOX_SOURCE_ID = "x_breaking_inbox"


def _ensure_x_inbox_source(conn: sqlite3.Connection) -> None:
    """Guarantee FK row for X hotspot inbox imports."""
    conn.execute(
        """
        INSERT INTO sources (
            source_id, name, feed_url, category, source_type, source_tier,
            freshness, track, is_core, enabled, consecutive_failures, health_score, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 0, 10.0, ?)
        ON CONFLICT(source_id) DO UPDATE SET
            track = 'breaking',
            freshness = 'news',
            source_type = 'inbox',
            enabled = 0,
            name = excluded.name
        """,
        (
            X_INBOX_SOURCE_ID,
            "X 原生热点收件箱",
            "https://x-news-radar.local/inbox/x-breaking",
            "society",
            "inbox",
            "S",
            "news",
            "breaking",
            "Grok X 热点桥接；不走 RSS",
        ),
    )
    conn.commit()


def import_x_inbox(
    conn: sqlite3.Connection,
    inbox_path: str | Path | None = None,
) -> dict[str, int]:
    """Import data/x_inbox.json into articles as breaking; clear file to []."""
    path = Path(inbox_path) if inbox_path is not None else X_INBOX_PATH
    if not path.exists():
        return {"inserted": 0, "seen": 0, "cleared": 0}
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        path.write_text("[]\n", encoding="utf-8")
        return {"inserted": 0, "seen": 0, "cleared": 1}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"[x_inbox] invalid JSON, leave file untouched: {exc}")
        return {"inserted": 0, "seen": 0, "cleared": 0}
    if not isinstance(payload, list) or not payload:
        path.write_text("[]\n", encoding="utf-8")
        return {"inserted": 0, "seen": 0, "cleared": 1}

    _ensure_x_inbox_source(conn)
    inserted = 0
    for item in payload:
        if not isinstance(item, dict):
            continue
        title = " ".join(str(item.get("title") or item.get("text") or "").split())
        url = str(item.get("url") or item.get("original_url") or item.get("link") or "").strip()
        if not title or not url:
            continue
        published = item.get("published_at") or item.get("posted_at")
        if published is not None:
            published = str(published)
        snapshot = " ".join(
            str(
                item.get("content_snapshot")
                or item.get("summary")
                or item.get("text")
                or title
            ).split()
        )[:500]
        article_id = insert_article(
            conn,
            source_id=X_INBOX_SOURCE_ID,
            original_url=clean_url(url) or url,
            url_hash=url_hash(url),
            title=title,
            content_snapshot=snapshot,
            published_at=published,
            track="breaking",
        )
        if article_id is not None:
            inserted += 1
    path.write_text("[]\n", encoding="utf-8")
    print(f"[x_inbox] imported={inserted} seen={len(payload)} cleared=1")
    return {"inserted": inserted, "seen": len(payload), "cleared": 1}


def fetch_source(
    conn: sqlite3.Connection,
    source: sqlite3.Row,
    *,
    timeout: int,
    user_agent: str,
    max_entries: int,
) -> int:
    records = _download_feed_entries(
        source["feed_url"],
        timeout=timeout,
        user_agent=user_agent,
        max_entries=max_entries,
    )
    inserted = 0
    for rec in records:
        article_id = insert_article(
            conn,
            source_id=source["source_id"],
            original_url=str(rec["original_url"]),
            url_hash=str(rec["url_hash"]),
            title=str(rec["title"]),
            content_snapshot=str(rec["content_snapshot"] or ""),
            published_at=rec["published_at"],
        )
        if article_id is not None:
            inserted += 1
    return inserted


def fetch_all(conn: sqlite3.Connection, cfg: dict | None = None) -> dict[str, int]:
    cfg = cfg or load_config()
    fetch_cfg = cfg["fetch"]
    timeout = int(fetch_cfg["timeout_seconds"])
    max_fail = int(fetch_cfg["max_consecutive_failures"])
    user_agent = str(fetch_cfg["user_agent"])
    max_entries = int(fetch_cfg["max_entries_per_source"])
    max_workers = max(1, int(fetch_cfg.get("max_workers", 8)))

    inbox_stats = import_x_inbox(conn)
    inserted = int(inbox_stats.get("inserted", 0))
    failures = 0
    ok = 0
    skipped = 0
    fetchable: list[sqlite3.Row] = []
    for source in enabled_sources(conn):
        stype = str(source["source_type"] or "").strip().lower()
        if stype in {"reddit", "inbox"}:
            skipped += 1
            print(f"[fetch] {source['source_id']}: skipped ({stype or 'unknown'})")
            continue
        fetchable.append(source)

    if not fetchable:
        return {
            "inserted": inserted,
            "ok": 0,
            "failures": 0,
            "skipped": skipped,
            "x_inbox": int(inbox_stats.get("inserted", 0)),
        }

    results: dict[str, tuple[list[dict[str, str | None]] | None, Exception | None]] = {}
    if max_workers == 1 or len(fetchable) == 1:
        for source in fetchable:
            sid = str(source["source_id"])
            try:
                recs = _download_feed_entries(
                    source["feed_url"],
                    timeout=timeout,
                    user_agent=user_agent,
                    max_entries=max_entries,
                )
                results[sid] = (recs, None)
            except Exception as exc:  # noqa: BLE001 — per-source isolation
                results[sid] = (None, exc)
    else:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(fetchable))) as pool:
            future_map = {
                pool.submit(
                    _download_feed_entries,
                    source["feed_url"],
                    timeout=timeout,
                    user_agent=user_agent,
                    max_entries=max_entries,
                ): str(source["source_id"])
                for source in fetchable
            }
            for fut in as_completed(future_map):
                sid = future_map[fut]
                try:
                    results[sid] = (fut.result(), None)
                except Exception as exc:  # noqa: BLE001 — per-source isolation
                    results[sid] = (None, exc)

    # Persist on the main thread in deterministic source order (SQLite thread-safety).
    for source in fetchable:
        sid = str(source["source_id"])
        recs, exc = results[sid]
        if exc is not None:
            mark_fetch_failure(conn, sid, max_failures=max_fail)
            failures += 1
            print(f"[fetch] {sid}: FAIL {exc.__class__.__name__}: {exc}")
            continue
        n = 0
        for rec in recs or []:
            article_id = insert_article(
                conn,
                source_id=sid,
                original_url=str(rec["original_url"]),
                url_hash=str(rec["url_hash"]),
                title=str(rec["title"]),
                content_snapshot=str(rec["content_snapshot"] or ""),
                published_at=rec["published_at"],
            )
            if article_id is not None:
                n += 1
        mark_fetch_success(conn, sid)
        inserted += n
        ok += 1
        print(f"[fetch] {sid}: +{n}")
    return {
        "inserted": inserted,
        "ok": ok,
        "failures": failures,
        "skipped": skipped,
        "x_inbox": int(inbox_stats.get("inserted", 0)),
    }


def article_body_text(html: str, limit: int = 12000) -> str:
    """Extract readable plain text from an HTML article page."""
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "form"]):
        tag.decompose()
    root = (
        soup.find("article")
        or soup.find("main")
        or soup.find(attrs={"role": "main"})
        or soup.body
        or soup
    )
    text = root.get_text(" ", strip=True) if root else ""
    text = " ".join(text.split())
    return text[:limit]


def enrich_article_body(
    url: str,
    *,
    cfg: dict | None = None,
    max_chars: int = 12000,
    timeout: int | None = None,
) -> str | None:
    """Fetch an article URL and return plain-text body, or None on failure."""
    cfg = cfg or load_config()
    timeout = int(timeout if timeout is not None else cfg["fetch"]["timeout_seconds"])
    user_agent = str(cfg["fetch"]["user_agent"])
    if not url or not str(url).startswith(("http://", "https://")):
        return None
    try:
        response = requests.get(
            url,
            timeout=timeout,
            headers={
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        response.raise_for_status()
        ctype = (response.headers.get("Content-Type") or "").lower()
        if "html" not in ctype and "xml" not in ctype and ctype:
            # Some sites omit content-type; still try if body looks like HTML.
            peek = response.text[:200].lower()
            if "<html" not in peek and "<!doctype" not in peek and "<article" not in peek:
                return None
        text = article_body_text(response.text, limit=max_chars)
        return text or None
    except Exception as exc:  # noqa: BLE001 — enrichment is best-effort
        print(f"[enrich] FAIL {url[:80]}: {exc.__class__.__name__}: {exc}")
        return None
