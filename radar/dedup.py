"""URL hard-dedup (SHA256 after tracking-param strip) and track-aware Jaccard soft-dedup."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from radar import load_config, normalize_track
from radar.db import mark_dropped, recent_articles_for_jaccard

TRACKING_EXACT = frozenset({"ref", "source", "fbclid", "gclid"})
CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
LATIN_RE = re.compile(r"[a-z0-9]+")
UTC = timezone.utc


def clean_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    kept: list[tuple[str, str]] = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        lower = key.lower()
        if lower.startswith("utm_") or lower in TRACKING_EXACT:
            continue
        kept.append((key, value))
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path,
            parsed.params,
            urlencode(kept, doseq=True),
            "",
        )
    )


def url_hash(url: str) -> str:
    return hashlib.sha256(clean_url(url).encode("utf-8")).hexdigest()


def tokenize_title(title: str) -> set[str]:
    text = (title or "").lower().strip()
    tokens: set[str] = set(LATIN_RE.findall(text))
    for chunk in CJK_RE.findall(text):
        if len(chunk) == 1:
            tokens.add(chunk)
        else:
            tokens.update(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return tokens


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    if union == 0:
        return 0.0
    return inter / union


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    raw = str(ts).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def soft_dedup(conn: sqlite3.Connection, cfg: dict | None = None) -> int:
    """Drop pending near-duplicates; breaking uses 12h window, evergreen 48h."""
    cfg = cfg or load_config()
    threshold = float(cfg["dedup"]["jaccard_threshold"])
    evergreen_hours = int(cfg["dedup"]["window_hours"])
    breaking_hours = int(cfg["dedup"].get("breaking_window_hours", 12))
    max_hours = max(evergreen_hours, breaking_hours)
    rows = recent_articles_for_jaccard(conn, window_hours=max_hours)
    token_cache: dict[int, set[str]] = {}
    dropped = 0
    now = datetime.now(UTC)

    def tokens_for(row: sqlite3.Row) -> set[str]:
        aid = int(row["article_id"])
        if aid not in token_cache:
            token_cache[aid] = tokenize_title(row["title"])
        return token_cache[aid]

    def track_of(row: sqlite3.Row) -> str:
        keys = set(row.keys())
        return normalize_track(row["track"] if "track" in keys else None)

    def within_window(row: sqlite3.Row, hours: int) -> bool:
        seen = _parse_iso(row["first_seen_at"])
        if seen is None:
            return True
        return seen >= (now - timedelta(hours=int(hours)))

    pending = [row for row in rows if row["status"] == "pending"]
    for article in pending:
        mine = tokens_for(article)
        window = breaking_hours if track_of(article) == "breaking" else evergreen_hours
        for other in rows:
            if int(other["article_id"]) >= int(article["article_id"]):
                continue
            if not within_window(other, window):
                continue
            score = jaccard(mine, tokens_for(other))
            if score > threshold:
                mark_dropped(
                    conn,
                    int(article["article_id"]),
                    f"jaccard>{threshold:.2f} vs #{other['article_id']} ({score:.2f})",
                )
                dropped += 1
                break
    return dropped
