from __future__ import annotations

import unittest

from tests.support import RadarTestCase, add_article

from radar.analyzer import MockDeepSeekClient, analyze_pending
from radar.db import sample_pending_round_robin


class RoundRobinPendingTests(RadarTestCase):
    def test_round_robin_does_not_starve_late_sources(self) -> None:
        # Many early explore rows, then a handful of core — article_id order
        # would otherwise fill a batch of 40 with only explore.
        explore = self.explore_ids[0]
        core = self.core_ids[0]
        for i in range(50):
            add_article(
                self.conn,
                source_id=explore,
                title=f"explore flood {i}",
                n=i + 1,
            )
        core_ids = []
        for i in range(5):
            core_ids.append(
                add_article(
                    self.conn,
                    source_id=core,
                    title=f"core late {i}",
                    n=100 + i,
                )
            )
        batch = sample_pending_round_robin(self.conn, limit=40)
        self.assertEqual(len(batch), 40)
        sources = {row["source_id"] for row in batch}
        self.assertIn(core, sources)
        self.assertIn(explore, sources)
        picked_core = [int(row["article_id"]) for row in batch if row["source_id"] == core]
        self.assertEqual(set(picked_core), set(core_ids))

    def test_interleaves_core_and_explore(self) -> None:
        core = self.core_ids[0]
        explore = self.explore_ids[0]
        for i in range(8):
            add_article(self.conn, source_id=core, title=f"c {i}", n=i)
            add_article(self.conn, source_id=explore, title=f"e {i}", n=50 + i)
        batch = sample_pending_round_robin(self.conn, limit=6)
        flags = [bool(row["is_core"]) for row in batch]
        self.assertEqual(len(batch), 6)
        self.assertIn(True, flags)
        self.assertIn(False, flags)
        # first two should be one of each (core queue then explore queue)
        self.assertNotEqual(flags[0], flags[1])

    def test_analyze_loops_until_cap(self) -> None:
        cfg = {
            "analyzer": {"batch_size": 10, "max_batches": 3},
            "deepseek": {},
        }
        for i in range(45):
            sid = self.core_ids[i % len(self.core_ids)] if i % 2 == 0 else self.explore_ids[i % len(self.explore_ids)]
            add_article(
                self.conn,
                source_id=sid,
                title=f"loop item {i}",
                n=i + 1,
            )
        result = analyze_pending(
            self.conn, client=MockDeepSeekClient(), cfg=cfg
        )
        self.assertEqual(result["batches"], 3)
        self.assertEqual(result["scored"], 30)
        leftover = self.conn.execute(
            "SELECT COUNT(*) AS n FROM articles WHERE status = 'pending'"
        ).fetchone()["n"]
        self.assertEqual(leftover, 15)


if __name__ == "__main__":
    unittest.main()
