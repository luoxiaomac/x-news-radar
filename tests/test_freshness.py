from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.support import RadarTestCase, add_article

from radar import load_config, normalize_track
from radar.db import connect, rank_pool, sync_sources
from radar.ranker import decay_params, final_score, resolve_freshness, select

UTC = timezone.utc


def _seen(now: datetime, hours: float) -> str:
    return (now - timedelta(hours=hours)).replace(microsecond=0).isoformat()


class FreshnessManifestTests(unittest.TestCase):
    def test_every_source_tagged(self) -> None:
        root = Path(__file__).resolve().parent.parent
        items = json.loads((root / "sources.json").read_text(encoding="utf-8"))
        for row in items:
            self.assertIn(row.get("freshness"), {"news", "evergreen"}, row["source_id"])
        by_id = {row["source_id"]: row["freshness"] for row in items}
        for sid in (
            "reuters_breaking_1h",
            "ap_breaking_1h",
            "bloomberg_markets_1h",
            "bbc_world_fast",
            "npr_news_fast",
            "wallstreetcn_live",
            "cls_telegraph",
            "thepaper_fast",
            "chinanews_scroll",
            "chinanews_society",
        ):
            self.assertEqual(by_id[sid], "news", sid)
        for sid in ("caixin_hot", "marginal_revolution", "kr36_main", "quanta_magazine"):
            self.assertEqual(by_id[sid], "evergreen", sid)


class FreshnessDecayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ranker = load_config()["ranker"]

    def _score(self, tier: str, hours: float, ai: float = 8.0, health: float = 10.0) -> float:
        offset, exp = decay_params(self.ranker, tier)
        return final_score(
            ai,
            health,
            hours,
            health_base=float(self.ranker["health_base"]),
            health_coef=float(self.ranker["health_coef"]),
            hours_offset=offset,
            recency_exp=exp,
        )

    def test_config_tiers(self) -> None:
        self.assertEqual(decay_params(self.ranker, "news"), (24.0, 1.6))
        self.assertEqual(decay_params(self.ranker, "evergreen"), (168.0, 0.35))
        # missing / unknown -> default evergreen
        self.assertEqual(resolve_freshness(self.ranker, None), "evergreen")
        self.assertEqual(resolve_freshness(self.ranker, "weird"), "evergreen")
        self.assertEqual(decay_params(self.ranker, None), (168.0, 0.35))

    def test_zero_hours_tiers_start_equal(self) -> None:
        # normalized denominator: ((0 + offset) / offset) ** exp == 1 for every tier
        news_0 = self._score("news", 0)
        evergreen_0 = self._score("evergreen", 0)
        self.assertAlmostEqual(news_0, evergreen_0, places=9)
        self.assertAlmostEqual(news_0, 8.0 * (0.8 + 0.02 * 10.0), places=9)

    def test_news_decays_faster_at_72h(self) -> None:
        news_72 = self._score("news", 72)
        evergreen_72 = self._score("evergreen", 72)
        self.assertLess(news_72, evergreen_72)
        self.assertLess(news_72, evergreen_72 / 5)
        # evergreen keeps most of its score from 6h to 72h; news drops sharply
        self.assertLess(news_72 / self._score("news", 6), 0.3)
        self.assertGreater(evergreen_72 / self._score("evergreen", 6), 0.8)

    def test_legacy_single_keys_still_work(self) -> None:
        legacy = {"hours_offset": 2, "recency_exp": 1.3}
        self.assertEqual(decay_params(legacy, "news"), (2.0, 1.3))
        self.assertEqual(decay_params(legacy, None), (2.0, 1.3))


class FreshnessDbTests(RadarTestCase):
    def test_sync_writes_freshness_and_rank_pool_reads_it(self) -> None:
        rows = {
            r["source_id"]: r["freshness"]
            for r in self.conn.execute("SELECT source_id, freshness FROM sources")
        }
        self.assertEqual(rows["reuters_breaking_1h"], "news")
        self.assertEqual(rows["quanta_magazine"], "evergreen")

        now = datetime.now(UTC)
        news_id = add_article(
            self.conn,
            source_id="reuters_breaking_1h",
            title="news old",
            n=1,
            status="scored",
            ai_base_score=8.0,
            first_seen_at=_seen(now, 6),
        )
        evergreen_id = add_article(
            self.conn,
            source_id="quanta_magazine",
            title="evergreen old",
            n=2,
            status="scored",
            ai_base_score=8.0,
            first_seen_at=_seen(now, 6),
        )
        pool = {r["article_id"]: dict(r) for r in rank_pool(self.conn)}
        self.assertEqual(pool[news_id]["freshness"], "news")
        self.assertEqual(normalize_track(pool[news_id]["track"]), "breaking")
        self.assertEqual(pool[evergreen_id]["freshness"], "evergreen")

        selected = {c["article_id"]: c for c in select(self.conn, now=now)}
        # track-aware ranking resolves reuters onto the steeper breaking tier
        self.assertEqual(selected[news_id]["freshness"], "breaking")
        self.assertEqual(selected[news_id]["track"], "breaking")
        self.assertEqual(selected[evergreen_id]["freshness"], "evergreen")
        self.assertLess(
            selected[news_id]["final_score"], selected[evergreen_id]["final_score"]
        )

    def test_migration_adds_freshness_to_old_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            raw = sqlite3.connect(str(path))
            raw.execute(
                """
                CREATE TABLE sources (
                    source_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    feed_url TEXT NOT NULL,
                    category TEXT NOT NULL,
                    is_core INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    health_score REAL NOT NULL DEFAULT 10.0,
                    last_fetched_at TEXT,
                    notes TEXT
                )
                """
            )
            raw.commit()
            raw.close()
            conn = connect(path)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(sources)")}
            self.assertIn("freshness", cols)
            sync_sources(conn)
            row = conn.execute(
                "SELECT freshness FROM sources WHERE source_id = 'ap_breaking_1h'"
            ).fetchone()
            self.assertEqual(row["freshness"], "news")
            conn.close()


if __name__ == "__main__":
    unittest.main()
