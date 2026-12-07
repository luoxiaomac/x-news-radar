"""Fetch enabled sources. 10s timeout. Five consecutive failures disable the source."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape

import feedparser
import requests
from bs4 import BeautifulSoup

from radar import load_config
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


def fetch_source(
    conn: sqlite3.Connection,
    source: sqlite3.Row,
    *,
    timeout: int,
    user_agent: str,
    max_entries: int,
) -> int:
    response = requests.get(
        source["feed_url"],
        timeout=timeout,
        headers={"User-Agent": user_agent, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"},
    )
    response.raise_for_status()
    parsed = feedparser.parse(response.content)
    if getattr(parsed, "bozo", False) and not parsed.entries:
        exc = getattr(parsed, "bozo_exception", None)
        raise RuntimeError(f"feed parse failed: {exc}")

    inserted = 0
    for entry in parsed.entries[:max_entries]:
        url = _entry_url(entry)
        title = " ".join((entry.get("title") or "").split())
        if not url or not title:
            continue
        digest = url_hash(url)
        snapshot = snapshot_text(_entry_content(entry))
        article_id = insert_article(
            conn,
            source_id=source["source_id"],
            original_url=clean_url(url) or url,
            url_hash=digest,
            title=title,
            content_snapshot=snapshot,
            published_at=_entry_published(entry),
        )
        if article_id is not None:
            inserted += 1
    return inserted


def fetch_all(conn: sqlite3.Connection, cfg: dict | None = None) -> dict[str, int]:
    cfg = cfg or load_config()
    timeout = int(cfg["fetch"]["timeout_seconds"])
    max_fail = int(cfg["fetch"]["max_consecutive_failures"])
    user_agent = str(cfg["fetch"]["user_agent"])
    max_entries = int(cfg["fetch"]["max_entries_per_source"])

    inserted = 0
    failures = 0
    ok = 0
    skipped = 0
    for source in enabled_sources(conn):
        if str(source["source_type"] or "").strip().lower() == "reddit":
            skipped += 1
            print(f"[fetch] {source['source_id']}: skipped (reddit)")
            continue
        try:
            n = fetch_source(
                conn,
                source,
                timeout=timeout,
                user_agent=user_agent,
                max_entries=max_entries,
            )
            mark_fetch_success(conn, source["source_id"])
            inserted += n
            ok += 1
            print(f"[fetch] {source['source_id']}: +{n}")
        except Exception as exc:  # noqa: BLE001 — per-source isolation
            mark_fetch_failure(conn, source["source_id"], max_failures=max_fail)
            failures += 1
            print(f"[fetch] {source['source_id']}: FAIL {exc.__class__.__name__}: {exc}")
    return {"inserted": inserted, "ok": ok, "failures": failures, "skipped": skipped}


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
