#!/usr/bin/env python3
"""Sync X (Twitter) posted tweets & engagement stats into SQLite x_posts table.

Usage:
    python3 x_sync.py data/x-posts-sync.json
    python3 x_sync.py data/x-posts-sync.json --db ./data/radar.db

Upserts by post_id (supports 24h/72h stat refreshes). When origin == 'radar' and
article_id matches a known article, upgrades articles.feedback to 'used' if it was
unset/expand/good.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from radar.db import connect, upsert_x_post


def sync_posts_list(conn, posts: list[dict[str, Any]]) -> dict[str, int]:
    if not isinstance(posts, list):
        raise ValueError("JSON root must be a list of X post objects")
    upserted = 0
    radar_n = 0
    organic_n = 0
    marked_used = 0
    for item in posts:
        if not isinstance(item, dict):
            raise ValueError("each entry must be a JSON object")
        res = upsert_x_post(conn, item)
        upserted += 1
        if res["origin"] == "radar":
            radar_n += 1
        else:
            organic_n += 1
        if res["marked_used"]:
            marked_used += 1
    return {
        "upserted": upserted,
        "radar": radar_n,
        "organic": organic_n,
        "marked_used": marked_used,
    }


def sync_file(path: Path, *, db_path: str | Path | None = None) -> dict[str, int]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    conn = connect(db_path)
    try:
        return sync_posts_list(conn, payload)
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync X posts & engagement into radar.db")
    parser.add_argument("json_path", help="Path to JSON array of X post objects")
    parser.add_argument("--db", dest="db_path", default=None, help="Override SQLite path")
    args = parser.parse_args(argv)
    path = Path(args.json_path)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.is_file():
        print(f"[x_sync] file not found: {path}", file=sys.stderr)
        return 2
    try:
        stats = sync_file(path, db_path=args.db_path)
    except Exception as exc:  # noqa: BLE001
        print(f"[x_sync] ERROR: {exc}", file=sys.stderr)
        return 1
    print(
        f"[x_sync] upserted={stats['upserted']} radar={stats['radar']} "
        f"organic={stats['organic']} marked_used={stats['marked_used']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
