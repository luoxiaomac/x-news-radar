"""SQLite schema, WAL mode, and article/source accessors."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from radar import DIM_FIELDS, ROOT, feed_url_of, load_config, source_is_core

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
            drop_reason TEXT,
            FOREIGN KEY (source_id) REFERENCES sources(source_id)
        );

        CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
        CREATE INDEX IF NOT EXISTS idx_articles_url_hash ON articles(url_hash);
        CREATE INDEX IF NOT EXISTS idx_articles_first_seen ON articles(first_seen_at);
        CREATE INDEX IF NOT EXISTS idx_articles_source ON articles(source_id);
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
    article_cols = {
        row[1]
        for row in conn.execute("PRAGMA table_info(articles)").fetchall()
    }
    if "summary" not in article_cols:
        conn.execute("ALTER TABLE articles ADD COLUMN summary TEXT")
    conn.commit()


def sync_sources(conn: sqlite3.Connection, sources_path: Path | None = None) -> int:
    """Insert new sources; refresh static fields; keep runtime health/enabled."""
    path = sources_path or (ROOT / "sources.json")
    items = json.loads(path.read_text(encoding="utf-8"))
    upserted = 0
    keep_ids: list[str] = []
    for item in items:
        source_id = item["source_id"]
        keep_ids.append(source_id)
        feed_url = feed_url_of(item)
        if not feed_url:
            raise ValueError(f"source {source_id} missing url/feed_url")
        existing = conn.execute(
            "SELECT source_id, feed_url FROM sources WHERE source_id = ?", (source_id,)
        ).fetchone()
        is_core = 1 if source_is_core(item) else 0
        source_type = item.get("source_type")
        source_tier = item.get("source_tier")
        freshness = item.get("freshness")
        if existing:
            url_changed = (existing["feed_url"] or "") != feed_url
            if url_changed:
                conn.execute(
                    """
                    UPDATE sources
                    SET name = ?, feed_url = ?, category = ?, is_core = ?,
                        source_type = ?, source_tier = ?, freshness = ?, notes = ?,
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
                        item.get("notes"),
                        source_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE sources
                    SET name = ?, feed_url = ?, category = ?, is_core = ?,
                        source_type = ?, source_tier = ?, freshness = ?, notes = ?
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
                        item.get("notes"),
                        source_id,
                    ),
                )
        else:
            conn.execute(
                """
                INSERT INTO sources (
                    source_id, name, feed_url, category, source_type, source_tier,
                    freshness, is_core, enabled, consecutive_failures, health_score, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 10.0, ?)
                """,
                (
                    source_id,
                    item["name"],
                    feed_url,
                    item["category"],
                    source_type,
                    source_tier,
                    freshness,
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


def insert_article(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    original_url: str,
    url_hash: str,
    title: str,
    content_snapshot: str,
    published_at: str | None,
) -> int | None:
    if url_hash_exists(conn, url_hash):
        return None
    cur = conn.execute(
        """
        INSERT INTO articles (
            source_id, original_url, url_hash, title, content_snapshot,
            published_at, first_seen_at, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
        """,
        (
            source_id,
            original_url,
            url_hash,
            title,
            content_snapshot,
            published_at,
            now_iso(),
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
            SELECT article_id, title, status, first_seen_at
            FROM articles
            WHERE first_seen_at >= ?
            ORDER BY article_id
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
            SELECT a.*, s.category, s.name AS source_name, s.is_core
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
            SELECT a.*, s.health_score, s.is_core, s.category, s.freshness,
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


def apply_feedback(conn: sqlite3.Connection, article_id: int, feedback: str) -> sqlite3.Row:
    row = get_article(conn, article_id)
    if row is None:
        raise KeyError(f"article_id={article_id} not found")
    conn.execute(
        """
        UPDATE articles
        SET feedback = ?, feedback_at = ?
        WHERE article_id = ?
        """,
        (feedback, now_iso(), article_id),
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


def feedback_stats(
    conn: sqlite3.Connection, window_days: int = 90
) -> dict[str, dict[str, dict[str, int]]]:
    """Aggregate recent user feedback counts by source_id and category."""
    cutoff = (datetime.now(UTC) - timedelta(days=max(1, int(window_days)))).replace(
        microsecond=0
    ).isoformat()
    rows = conn.execute(
        """
        SELECT a.source_id, s.category, a.feedback, COUNT(*) AS cnt
        FROM articles a
        JOIN sources s ON s.source_id = a.source_id
        WHERE a.feedback IN ('used', 'good', 'garbage')
          AND (a.feedback_at IS NULL OR a.feedback_at >= ?)
        GROUP BY a.source_id, s.category, a.feedback
        """,
        (cutoff,),
    ).fetchall()
    by_source: dict[str, dict[str, int]] = {}
    by_category: dict[str, dict[str, int]] = {}
    for row in rows:
        sid = str(row["source_id"])
        cat = str(row["category"])
        fb = str(row["feedback"])
        cnt = int(row["cnt"])
        src_bucket = by_source.setdefault(sid, {"used": 0, "good": 0, "garbage": 0})
        src_bucket[fb] = src_bucket.get(fb, 0) + cnt
        cat_bucket = by_category.setdefault(cat, {"used": 0, "good": 0, "garbage": 0})
        cat_bucket[fb] = cat_bucket.get(fb, 0) + cnt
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
