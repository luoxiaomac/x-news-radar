"""SQLite schema, WAL mode, and article/source accessors."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from radar import (
    DIM_FIELDS,
    ROOT,
    feed_url_of,
    freshness_of_track,
    load_config,
    normalize_track,
    source_is_core,
)

UTC = timezone.utc


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    cfg = load_config()
    path = Path(db_path) if db_path is not None else Path(cfg["db_path"])
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sources (
            source_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            feed_url TEXT NOT NULL,
            category TEXT NOT NULL,
            source_type TEXT,
            source_tier TEXT,
            is_core INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            health_score REAL NOT NULL DEFAULT 10.0,
            last_fetched_at TEXT,
            notes TEXT
        );

        CREATE TABLE IF NOT EXISTS articles (
            article_id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT NOT NULL,
            original_url TEXT NOT NULL,
            url_hash TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            content_snapshot TEXT,
            published_at TEXT,
            first_seen_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            dim_counterintuitive REAL,
            dim_mechanism REAL,
            dim_isomorphism REAL,
            dim_obscurity REAL,
            dim_story REAL,
            ai_base_score REAL,
            fact_certainty TEXT,
            angle TEXT,
            summary TEXT,
            slot TEXT,
            pushed_count INTEGER NOT NULL DEFAULT 0,
            pushed_at TEXT,
            feedback TEXT,
            feedback_at TEXT,
            feedback_reason TEXT,
            drop_reason TEXT,
            FOREIGN KEY (source_id) REFERENCES sources(source_id)
        );

        CREATE TABLE IF NOT EXISTS x_posts (
            post_id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            posted_at TEXT NOT NULL,
            text TEXT NOT NULL,
            origin TEXT NOT NULL,
            article_id INTEGER,
            views INTEGER NOT NULL DEFAULT 0,
            likes INTEGER NOT NULL DEFAULT 0,
            reposts INTEGER NOT NULL DEFAULT 0,
            replies INTEGER NOT NULL DEFAULT 0,
            bookmarks INTEGER,
            engagement_score REAL NOT NULL DEFAULT 0.0,
            evolved_at TEXT,
            synced_at TEXT NOT NULL,
            FOREIGN KEY (article_id) REFERENCES articles(article_id)
        );

        CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
        CREATE INDEX IF NOT EXISTS idx_articles_url_hash ON articles(url_hash);
        CREATE INDEX IF NOT EXISTS idx_articles_first_seen ON articles(first_seen_at);
        CREATE INDEX IF NOT EXISTS idx_articles_source ON articles(source_id);
        CREATE INDEX IF NOT EXISTS idx_x_posts_posted_at ON x_posts(posted_at);
        CREATE INDEX IF NOT EXISTS idx_x_posts_origin ON x_posts(origin);
        CREATE INDEX IF NOT EXISTS idx_x_posts_article_id ON x_posts(article_id);
        """
    )
    cols = {
        row[1]
        for row in conn.execute("PRAGMA table_info(sources)").fetchall()
    }
    if "source_type" not in cols:
        conn.execute("ALTER TABLE sources ADD COLUMN source_type TEXT")
    if "source_tier" not in cols:
        conn.execute("ALTER TABLE sources ADD COLUMN source_tier TEXT")
    if "freshness" not in cols:
        conn.execute("ALTER TABLE sources ADD COLUMN freshness TEXT")
    if "track" not in cols:
        conn.execute("ALTER TABLE sources ADD COLUMN track TEXT")
    article_cols = {
        row[1]
        for row in conn.execute("PRAGMA table_info(articles)").fetchall()
    }
    if "summary" not in article_cols:
        conn.execute("ALTER TABLE articles ADD COLUMN summary TEXT")
    if "feedback_reason" not in article_cols:
        conn.execute("ALTER TABLE articles ADD COLUMN feedback_reason TEXT")
    if "track" not in article_cols:
        conn.execute("ALTER TABLE articles ADD COLUMN track TEXT")
    # Backfill track from freshness aliases (news -> breaking).
    conn.execute(
        """
        UPDATE sources
        SET track = CASE
            WHEN lower(coalesce(track, '')) IN ('breaking', 'news') THEN 'breaking'
            WHEN lower(coalesce(track, '')) = 'evergreen' THEN 'evergreen'
            WHEN lower(coalesce(freshness, '')) IN ('news', 'breaking') THEN 'breaking'
            WHEN lower(coalesce(freshness, '')) = 'evergreen' THEN 'evergreen'
            ELSE 'evergreen'
        END
        WHERE track IS NULL OR trim(track) = ''
           OR lower(track) = 'news'
        """
    )
    conn.execute(
        """
        UPDATE sources
        SET freshness = CASE
            WHEN lower(coalesce(track, '')) = 'breaking' THEN 'news'
            ELSE 'evergreen'
        END
        WHERE freshness IS NULL OR trim(freshness) = ''
           OR (lower(track) = 'breaking' AND lower(freshness) != 'news')
           OR (lower(track) = 'evergreen' AND lower(freshness) != 'evergreen')
        """
    )
    conn.execute(
        """
        UPDATE articles
        SET track = (
            SELECT CASE
                WHEN lower(coalesce(s.track, '')) IN ('breaking', 'news') THEN 'breaking'
                WHEN lower(coalesce(s.freshness, '')) IN ('news', 'breaking') THEN 'breaking'
                ELSE 'evergreen'
            END
            FROM sources s WHERE s.source_id = articles.source_id
        )
        WHERE track IS NULL OR trim(track) = '' OR lower(track) = 'news'
        """
    )
    x_post_cols = {
        row[1]
        for row in conn.execute("PRAGMA table_info(x_posts)").fetchall()
    }
    if "evolved_at" not in x_post_cols:
        conn.execute("ALTER TABLE x_posts ADD COLUMN evolved_at TEXT")
    conn.commit()


def sync_sources(conn: sqlite3.Connection, sources_path: Path | None = None) -> int:
    """Insert new sources; refresh static fields; re-enable JSON sources unless flapping."""
    path = sources_path or (ROOT / "sources.json")
    items = json.loads(path.read_text(encoding="utf-8"))
    upserted = 0
    keep_ids: list[str] = []
    max_failures = int(load_config().get("fetch", {}).get("max_consecutive_failures", 5))
    for item in items:
        source_id = item["source_id"]
        keep_ids.append(source_id)
        feed_url = feed_url_of(item)
        if not feed_url:
            raise ValueError(f"source {source_id} missing url/feed_url")
        existing = conn.execute(
            "SELECT source_id, feed_url, consecutive_failures FROM sources WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        is_core = 1 if source_is_core(item) else 0
        source_type = item.get("source_type")
        source_tier = item.get("source_tier")
        track = normalize_track(item.get("track"), item.get("freshness"))
        freshness = freshness_of_track(track, item.get("freshness"))
        if existing:
            url_changed = (existing["feed_url"] or "") != feed_url
            failures = int(existing["consecutive_failures"] or 0)
            if url_changed:
                conn.execute(
                    """
                    UPDATE sources
                    SET name = ?, feed_url = ?, category = ?, is_core = ?,
                        source_type = ?, source_tier = ?, freshness = ?, track = ?, notes = ?,
                        enabled = 1, consecutive_failures = 0
                    WHERE source_id = ?
                    """,
                    (
                        item["name"],
                        feed_url,
                        item["category"],
                        is_core,
                        source_type,
                        source_tier,
                        freshness,
                        track,
                        item.get("notes"),
                        source_id,
                    ),
                )
            else:
                # Present in JSON: refresh metadata and re-enable unless auto-disabled by failures.
                enabled_sql = "1" if failures < max_failures else "enabled"
                conn.execute(
                    f"""
                    UPDATE sources
                    SET name = ?, feed_url = ?, category = ?, is_core = ?,
                        source_type = ?, source_tier = ?, freshness = ?, track = ?, notes = ?,
                        enabled = {enabled_sql}
                    WHERE source_id = ?
                    """,
                    (
                        item["name"],
                        feed_url,
                        item["category"],
                        is_core,
                        source_type,
                        source_tier,
                        freshness,
                        track,
                        item.get("notes"),
                        source_id,
                    ),
                )
        else:
            conn.execute(
                """
                INSERT INTO sources (
                    source_id, name, feed_url, category, source_type, source_tier,
                    freshness, track, is_core, enabled, consecutive_failures, health_score, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 10.0, ?)
                """,
                (
                    source_id,
                    item["name"],
                    feed_url,
                    item["category"],
                    source_type,
                    source_tier,
                    freshness,
                    track,
                    is_core,
                    item.get("notes"),
                ),
            )
        upserted += 1
    if keep_ids:
        placeholders = ",".join("?" * len(keep_ids))
        conn.execute(
            f"UPDATE sources SET enabled = 0 WHERE source_id NOT IN ({placeholders})",
            keep_ids,
        )
    # Inbox bridge is never RSS-fetched; keep row for FK but disabled for fetch_all.
    conn.execute(
        "UPDATE sources SET enabled = 0 WHERE source_type = 'inbox'"
    )
    conn.commit()
    return upserted


def enabled_sources(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sources WHERE enabled = 1 ORDER BY source_id"
        ).fetchall()
    )


def mark_fetch_success(conn: sqlite3.Connection, source_id: str) -> None:
    conn.execute(
        """
        UPDATE sources
        SET consecutive_failures = 0,
            health_score = MIN(10.0, health_score + 0.5),
            last_fetched_at = ?
        WHERE source_id = ?
        """,
        (now_iso(), source_id),
    )
    conn.commit()


def mark_fetch_failure(
    conn: sqlite3.Connection, source_id: str, max_failures: int = 5
) -> None:
    conn.execute(
        """
        UPDATE sources
        SET consecutive_failures = consecutive_failures + 1,
            health_score = MAX(0.0, health_score - 2.0),
            last_fetched_at = ?
        WHERE source_id = ?
        """,
        (now_iso(), source_id),
    )
    conn.execute(
        """
        UPDATE sources
        SET enabled = 0
        WHERE source_id = ? AND consecutive_failures >= ?
        """,
        (source_id, max_failures),
    )
    conn.commit()


def url_hash_exists(conn: sqlite3.Connection, url_hash: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM articles WHERE url_hash = ?", (url_hash,)
    ).fetchone()
    return row is not None


def _source_track(conn: sqlite3.Connection, source_id: str) -> str:
    row = conn.execute(
        "SELECT track, freshness FROM sources WHERE source_id = ?",
        (source_id,),
    ).fetchone()
    if row is None:
        return normalize_track(None, None)
    keys = set(row.keys())
    track = row["track"] if "track" in keys else None
    freshness = row["freshness"] if "freshness" in keys else None
    return normalize_track(track, freshness)


def insert_article(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    original_url: str,
    url_hash: str,
    title: str,
    content_snapshot: str,
    published_at: str | None,
    track: str | None = None,
) -> int | None:
    if url_hash_exists(conn, url_hash):
        return None
    resolved_track = normalize_track(track) if track else _source_track(conn, source_id)
    cur = conn.execute(
        """
        INSERT INTO articles (
            source_id, original_url, url_hash, title, content_snapshot,
            published_at, first_seen_at, status, track
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            source_id,
            original_url,
            url_hash,
            title,
            content_snapshot,
            published_at,
            now_iso(),
            resolved_track,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def recent_articles_for_jaccard(
    conn: sqlite3.Connection, window_hours: int = 48
) -> list[sqlite3.Row]:
    cutoff = (datetime.now(UTC) - timedelta(hours=int(window_hours))).replace(
        microsecond=0
    ).isoformat()
    return list(
        conn.execute(
            """
            SELECT a.article_id, a.title, a.status, a.first_seen_at,
                   coalesce(nullif(a.track, ''), s.track, s.freshness, 'evergreen') AS track
            FROM articles a
            LEFT JOIN sources s ON s.source_id = a.source_id
            WHERE a.first_seen_at >= ?
            ORDER BY a.article_id
            """,
            (cutoff,),
        ).fetchall()
    )


def mark_dropped(conn: sqlite3.Connection, article_id: int, reason: str) -> None:
    conn.execute(
        """
        UPDATE articles
        SET status = 'dropped', drop_reason = ?
        WHERE article_id = ?
        """,
        (reason, article_id),
    )
    conn.commit()


def list_pending(
    conn: sqlite3.Connection,
    limit: int | None = None,
    exclude_ids: Iterable[int] | None = None,
) -> list[sqlite3.Row]:
    rows = list(
        conn.execute(
            """
            SELECT a.*, s.category, s.name AS source_name, s.is_core,
                   coalesce(nullif(a.track, ''), s.track, s.freshness, 'evergreen') AS track,
                   s.freshness AS source_freshness
            FROM articles a
            JOIN sources s ON s.source_id = a.source_id
            WHERE a.status = 'pending'
            ORDER BY a.article_id
            """
        ).fetchall()
    )
    if exclude_ids:
        skip = {int(x) for x in exclude_ids}
        rows = [row for row in rows if int(row["article_id"]) not in skip]
    if limit is not None:
        rows = rows[: int(limit)]
    return rows


def sample_pending_round_robin(
    conn: sqlite3.Connection,
    limit: int = 40,
    exclude_ids: Iterable[int] | None = None,
) -> list[sqlite3.Row]:
    """Take up to `limit` pending rows, one-from-each-source, core/explore interleaved."""
    from collections import deque

    rows = list_pending(conn, limit=None, exclude_ids=exclude_ids)
    if not rows or limit <= 0:
        return []
    buckets: dict[str, deque] = {}
    source_order: list[str] = []
    for row in rows:
        sid = str(row["source_id"])
        if sid not in buckets:
            buckets[sid] = deque()
            source_order.append(sid)
        buckets[sid].append(row)
    core_q: list[deque] = []
    explore_q: list[deque] = []
    for sid in source_order:
        queue = buckets[sid]
        if queue[0]["is_core"]:
            core_q.append(queue)
        else:
            explore_q.append(queue)
    queues: list[deque] = []
    for i in range(max(len(core_q), len(explore_q))):
        if i < len(core_q):
            queues.append(core_q[i])
        if i < len(explore_q):
            queues.append(explore_q[i])
    picked: list[sqlite3.Row] = []
    while len(picked) < int(limit) and any(queues):
        for queue in queues:
            if queue and len(picked) < int(limit):
                picked.append(queue.popleft())
    return picked


def apply_score(conn: sqlite3.Connection, item: dict[str, Any]) -> None:
    fields = ", ".join(f"{name} = ?" for name in DIM_FIELDS)
    values = [item[name] for name in DIM_FIELDS]
    conn.execute(
        f"""
        UPDATE articles
        SET status = 'scored',
            ai_base_score = ?,
            fact_certainty = ?,
            angle = ?,
            {fields}
        WHERE article_id = ? AND status = 'pending'
        """,
        [
            item["ai_base_score"],
            item["fact_certainty"],
            item["angle"],
            *values,
            item["article_id"],
        ],
    )
    conn.commit()


def rank_pool(conn: sqlite3.Connection, min_score: float = 0.0) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT a.*, s.health_score, s.is_core, s.category,
                   coalesce(nullif(a.track, ''), s.track, s.freshness, 'evergreen') AS track,
                   coalesce(s.freshness, CASE
                       WHEN lower(coalesce(nullif(a.track, ''), s.track, '')) = 'breaking'
                       THEN 'news' ELSE 'evergreen' END) AS freshness,
                   s.name AS source_name
            FROM articles a
            JOIN sources s ON s.source_id = a.source_id
            WHERE a.status = 'scored'
              AND a.pushed_count = 0
              AND a.ai_base_score >= ?
            ORDER BY a.article_id
            """,
            (min_score,),
        ).fetchall()
    )


def original_url_by_id(conn: sqlite3.Connection, article_id: int) -> str | None:
    row = conn.execute(
        "SELECT original_url FROM articles WHERE article_id = ?",
        (article_id,),
    ).fetchone()
    return None if row is None else row["original_url"]


def get_article(conn: sqlite3.Connection, article_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT a.*, s.health_score, s.is_core, s.category, s.name AS source_name
        FROM articles a
        JOIN sources s ON s.source_id = a.source_id
        WHERE a.article_id = ?
        """,
        (article_id,),
    ).fetchone()


def mark_pushed(
    conn: sqlite3.Connection, article_ids: Iterable[int], slot_by_id: dict[int, str]
) -> None:
    ts = now_iso()
    for aid in article_ids:
        conn.execute(
            """
            UPDATE articles
            SET status = 'pushed',
                pushed_count = 1,
                pushed_at = ?,
                slot = ?
            WHERE article_id = ?
            """,
            (ts, slot_by_id.get(aid), aid),
        )
    conn.commit()


def apply_feedback(
    conn: sqlite3.Connection,
    article_id: int,
    feedback: str,
    *,
    reason: str | None = None,
) -> sqlite3.Row:
    row = get_article(conn, article_id)
    if row is None:
        raise KeyError(f"article_id={article_id} not found")
    conn.execute(
        """
        UPDATE articles
        SET feedback = ?, feedback_at = ?, feedback_reason = ?
        WHERE article_id = ?
        """,
        (feedback, now_iso(), reason, article_id),
    )
    conn.commit()
    return get_article(conn, article_id)


def update_content_snapshot(
    conn: sqlite3.Connection, article_id: int, content_snapshot: str
) -> None:
    conn.execute(
        """
        UPDATE articles
        SET content_snapshot = ?
        WHERE article_id = ?
        """,
        (content_snapshot, article_id),
    )
    conn.commit()


def compute_engagement_score(
    *,
    views: int = 0,
    likes: int = 0,
    reposts: int = 0,
    replies: int = 0,
    bookmarks: int | None = None,
) -> float:
    """Deterministic X post performance score balancing volume and engagement rate."""
    v = max(0, int(views or 0))
    l = max(0, int(likes or 0))
    rp = max(0, int(reposts or 0))
    re_ = max(0, int(replies or 0))
    bm = max(0, int(bookmarks)) if bookmarks is not None else 0
    raw = float(l + 3 * rp + 2 * re_ + 4 * bm)
    if raw <= 0.0:
        return 0.0
    if v <= 0:
        return round(raw, 2)
    rate = raw / float(max(v, 100))
    return round(raw * (1.0 + 10.0 * min(rate, 0.25)), 2)


def upsert_x_post(conn: sqlite3.Connection, post: dict[str, Any]) -> dict[str, Any]:
    """Insert or refresh an X post record; auto-marks linked radar article as used."""
    post_id = str(post.get("post_id") or "").strip()
    url = str(post.get("url") or "").strip()
    posted_at = str(post.get("posted_at") or "").strip() or now_iso()
    text = " ".join(str(post.get("text") or "").split())
    origin = str(post.get("origin") or "organic").strip().lower()
    if not post_id:
        raise ValueError("x_post missing post_id")
    if not url:
        raise ValueError(f"x_post {post_id} missing url")
    if origin not in {"radar", "organic"}:
        raise ValueError(f"x_post {post_id} invalid origin: {origin!r}")

    raw_aid = post.get("article_id")
    article_id: int | None = None
    if raw_aid is not None and str(raw_aid).strip() != "":
        article_id = int(raw_aid)
        if get_article(conn, article_id) is None:
            article_id = None
            origin = "organic"

    views = max(0, int(post.get("views") or 0))
    likes = max(0, int(post.get("likes") or 0))
    reposts = max(0, int(post.get("reposts") or 0))
    replies = max(0, int(post.get("replies") or 0))
    raw_bm = post.get("bookmarks")
    bookmarks = max(0, int(raw_bm)) if raw_bm is not None and str(raw_bm).strip() != "" else None
    eng = compute_engagement_score(
        views=views, likes=likes, reposts=reposts, replies=replies, bookmarks=bookmarks
    )
    synced = now_iso()

    conn.execute(
        """
        INSERT INTO x_posts (
            post_id, url, posted_at, text, origin, article_id,
            views, likes, reposts, replies, bookmarks, engagement_score, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(post_id) DO UPDATE SET
            url = excluded.url,
            posted_at = excluded.posted_at,
            text = excluded.text,
            origin = excluded.origin,
            article_id = COALESCE(excluded.article_id, x_posts.article_id),
            views = excluded.views,
            likes = excluded.likes,
            reposts = excluded.reposts,
            replies = excluded.replies,
            bookmarks = COALESCE(excluded.bookmarks, x_posts.bookmarks),
            engagement_score = excluded.engagement_score,
            synced_at = excluded.synced_at
        """,
        (
            post_id,
            url,
            posted_at,
            text,
            origin,
            article_id,
            views,
            likes,
            reposts,
            replies,
            bookmarks,
            eng,
            synced,
        ),
    )

    marked_used = False
    if origin == "radar" and article_id is not None:
        art = get_article(conn, article_id)
        if art is not None and (art["feedback"] in {None, "", "expand", "good"}):
            conn.execute(
                """
                UPDATE articles
                SET feedback = 'used', feedback_at = ?
                WHERE article_id = ?
                """,
                (synced, article_id),
            )
            marked_used = True
    conn.commit()
    return {
        "post_id": post_id,
        "origin": origin,
        "article_id": article_id,
        "engagement_score": eng,
        "marked_used": marked_used,
    }


def recent_x_posts(
    conn: sqlite3.Connection, *, days: int = 3, origin: str | None = None
) -> list[sqlite3.Row]:
    cutoff = (datetime.now(UTC) - timedelta(days=max(1, int(days)))).replace(
        microsecond=0
    ).isoformat()
    if origin:
        return list(
            conn.execute(
                """
                SELECT x.*, a.source_id, a.title AS article_title, s.category
                FROM x_posts x
                LEFT JOIN articles a ON a.article_id = x.article_id
                LEFT JOIN sources s ON s.source_id = a.source_id
                WHERE x.posted_at >= ? AND x.origin = ?
                ORDER BY x.engagement_score DESC, x.posted_at DESC
                """,
                (cutoff, origin),
            ).fetchall()
        )
    return list(
        conn.execute(
            """
            SELECT x.*, a.source_id, a.title AS article_title, s.category
            FROM x_posts x
            LEFT JOIN articles a ON a.article_id = x.article_id
            LEFT JOIN sources s ON s.source_id = a.source_id
            WHERE x.posted_at >= ?
            ORDER BY x.engagement_score DESC, x.posted_at DESC
            """,
            (cutoff,),
        ).fetchall()
    )


def mark_x_posts_evolved(conn: sqlite3.Connection, post_ids: Iterable[str]) -> None:
    ts = now_iso()
    for pid in post_ids:
        conn.execute(
            "UPDATE x_posts SET evolved_at = ? WHERE post_id = ?",
            (ts, str(pid)),
        )
    conn.commit()


def feedback_stats(
    conn: sqlite3.Connection, window_days: int = 90
) -> dict[str, dict[str, dict[str, int]]]:
    """Aggregate recent user feedback and high-performing radar X posts by source & category."""
    cutoff = (datetime.now(UTC) - timedelta(days=max(1, int(window_days)))).replace(
        microsecond=0
    ).isoformat()
    rows = conn.execute(
        """
        SELECT a.source_id, s.category, a.feedback, COUNT(*) AS cnt
        FROM articles a
        JOIN sources s ON s.source_id = a.source_id
        WHERE a.feedback IN ('used', 'good', 'garbage', 'muted')
          AND (a.feedback_at IS NULL OR a.feedback_at >= ?)
        GROUP BY a.source_id, s.category, a.feedback
        """,
        (cutoff,),
    ).fetchall()
    by_source: dict[str, dict[str, int]] = {}
    by_category: dict[str, dict[str, int]] = {}

    def _empty_bucket() -> dict[str, int]:
        return {"used": 0, "good": 0, "garbage": 0, "muted": 0, "x_hits": 0}

    for row in rows:
        sid = str(row["source_id"])
        cat = str(row["category"])
        fb = str(row["feedback"])
        cnt = int(row["cnt"])
        src_bucket = by_source.setdefault(sid, _empty_bucket())
        src_bucket[fb] = src_bucket.get(fb, 0) + cnt
        cat_bucket = by_category.setdefault(cat, _empty_bucket())
        cat_bucket[fb] = cat_bucket.get(fb, 0) + cnt

    # Feed high-performing radar-originated X posts back into source & category affinity.
    avg_row = conn.execute(
        """
        SELECT AVG(engagement_score) AS avg_eng
        FROM x_posts
        WHERE posted_at >= ? AND engagement_score > 0
        """,
        (cutoff,),
    ).fetchone()
    avg_eng = float(avg_row["avg_eng"] or 0.0) if avg_row else 0.0
    hit_threshold = max(10.0, avg_eng)

    hit_rows = conn.execute(
        """
        SELECT a.source_id, s.category, COUNT(*) AS cnt
        FROM x_posts x
        JOIN articles a ON a.article_id = x.article_id
        JOIN sources s ON s.source_id = a.source_id
        WHERE x.origin = 'radar'
          AND x.posted_at >= ?
          AND x.engagement_score >= ?
        GROUP BY a.source_id, s.category
        """,
        (cutoff, hit_threshold),
    ).fetchall()
    for row in hit_rows:
        sid = str(row["source_id"])
        cat = str(row["category"])
        cnt = int(row["cnt"])
        src_bucket = by_source.setdefault(sid, _empty_bucket())
        src_bucket["x_hits"] += cnt
        cat_bucket = by_category.setdefault(cat, _empty_bucket())
        cat_bucket["x_hits"] += cnt

    return {"by_source": by_source, "by_category": by_category}


def update_summary(conn: sqlite3.Connection, article_id: int, summary: str) -> None:
    conn.execute(
        """
        UPDATE articles
        SET summary = ?
        WHERE article_id = ?
        """,
        (summary, article_id),
    )
    conn.commit()
