from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from radar import ROOT as PROJECT_ROOT  # noqa: E402
from radar import source_is_core  # noqa: E402
from radar.db import connect, insert_article, sync_sources  # noqa: E402
from radar.dedup import url_hash  # noqa: E402


def temp_db():
    tmp = tempfile.TemporaryDirectory()
    conn = connect(Path(tmp.name) / "radar.db")
    sync_sources(conn, PROJECT_ROOT / "sources.json")
    return tmp, conn


def add_article(
    conn,
    *,
    source_id: str,
    title: str,
    url: str | None = None,
    status: str = "pending",
    ai_base_score: float | None = None,
    angle: str = "角度",
    first_seen_at: str | None = None,
    n: int = 0,
):
    url = url or f"https://fixtures.local/t/{source_id}/{n}/{title[:12]}"
    aid = insert_article(
        conn,
        source_id=source_id,
        original_url=url,
        url_hash=url_hash(url),
        title=title,
        content_snapshot=title,
        published_at=None,
    )
    if aid is None:
        raise RuntimeError("insert failed (duplicate url?)")
    if status != "pending" or ai_base_score is not None or first_seen_at:
        conn.execute(
            """
            UPDATE articles
            SET status = ?,
                ai_base_score = ?,
                angle = ?,
                fact_certainty = 'high',
                dim_counterintuitive = ?,
                dim_mechanism = ?,
                dim_isomorphism = ?,
                dim_obscurity = ?,
                dim_story = ?,
                first_seen_at = COALESCE(?, first_seen_at)
            WHERE article_id = ?
            """,
            (
                status,
                ai_base_score,
                angle,
                ai_base_score,
                ai_base_score,
                ai_base_score,
                ai_base_score,
                ai_base_score,
                first_seen_at,
                aid,
            ),
        )
        conn.commit()
    return aid


class RadarTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp, self.conn = temp_db()
        self.sources = json.loads(
            (PROJECT_ROOT / "sources.json").read_text(encoding="utf-8")
        )
        self.core_ids = [s["source_id"] for s in self.sources if source_is_core(s)]
        self.explore_ids = [s["source_id"] for s in self.sources if not source_is_core(s)]

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()
