from __future__ import annotations

import random
import unittest

from tests.support import RadarTestCase, add_article

from radar.ranker import allocate_slots, final_score, select


class SlotTests(RadarTestCase):
    def test_formula(self) -> None:
        # ai=10, health=10, hours=0 -> normalized denom ((0+2)/2)^1.3 = 1 -> 10
        got = final_score(10.0, 10.0, 0.0)
        self.assertAlmostEqual(got, 10.0, places=9)
        # hours=6 with defaults (offset 2, exp 1.3) -> 10 / ((6+2)/2)^1.3
        got = final_score(10.0, 10.0, 6.0)
        self.assertAlmostEqual(got, 10.0 / (4 ** 1.3), places=9)

    def test_eleven_seven_two(self) -> None:
        # 15 core >= 6.5, 12 explore >= 6.5, 5 in 6.0-6.49, 4 below 6.0
        n = 0
        for i in range(15):
            n += 1
            add_article(
                self.conn,
                source_id=self.core_ids[i % len(self.core_ids)],
                title=f"core high {i}",
                n=n,
                status="scored",
                ai_base_score=9.0 - i * 0.05,
            )
        for i in range(12):
            n += 1
            add_article(
                self.conn,
                source_id=self.explore_ids[i % len(self.explore_ids)],
                title=f"explore high {i}",
                n=n,
                status="scored",
                ai_base_score=8.5 - i * 0.05,
            )
        floor_ids = []
        for i in range(5):
            n += 1
            floor_ids.append(
                add_article(
                    self.conn,
                    source_id=self.explore_ids[i % len(self.explore_ids)],
                    title=f"floor {i}",
                    n=n,
                    status="scored",
                    ai_base_score=6.2,
                )
            )
        junk_ids = []
        for i in range(4):
            n += 1
            junk_ids.append(
                add_article(
                    self.conn,
                    source_id=self.core_ids[i % len(self.core_ids)],
                    title=f"junk {i}",
                    n=n,
                    status="scored",
                    ai_base_score=5.0,
                )
            )

        selected = select(self.conn, rng=random.Random(0))
        slots = [item["slot"] for item in selected]
        self.assertEqual(slots.count("exploit"), 11)
        self.assertEqual(slots.count("explore"), 7)
        self.assertEqual(slots.count("random"), 2)
        self.assertEqual(len(selected), 20)

        by_slot = {slot: [] for slot in ("exploit", "explore", "random")}
        for item in selected:
            by_slot[item["slot"]].append(item)
            self.assertNotIn(item["article_id"], junk_ids)

        self.assertTrue(all(x["is_core"] for x in by_slot["exploit"]))
        self.assertTrue(all(x["ai_base_score"] >= 6.5 for x in by_slot["exploit"]))
        self.assertTrue(all(not x["is_core"] for x in by_slot["explore"]))
        self.assertTrue(all(x["ai_base_score"] >= 6.5 for x in by_slot["explore"]))
        self.assertTrue(all(x["ai_base_score"] >= 6.0 for x in by_slot["random"]))

        exploit_scores = [x["final_score"] for x in by_slot["exploit"]]
        self.assertEqual(exploit_scores, sorted(exploit_scores, reverse=True))

    def test_soft_quota_does_not_backfill(self) -> None:
        for i in range(3):
            add_article(
                self.conn,
                source_id=self.core_ids[0],
                title=f"few core {i}",
                n=i + 1,
                status="scored",
                ai_base_score=8.0,
            )
        for i in range(10):
            add_article(
                self.conn,
                source_id=self.explore_ids[i % len(self.explore_ids)],
                title=f"many explore {i}",
                n=100 + i,
                status="scored",
                ai_base_score=8.0,
            )
        selected = select(self.conn, rng=random.Random(1))
        slots = [item["slot"] for item in selected]
        self.assertEqual(slots.count("exploit"), 3)
        self.assertEqual(slots.count("explore"), 7)
        self.assertEqual(slots.count("random"), 2)

    def test_allocate_slots_direct(self) -> None:
        candidates = []
        for i in range(12):
            candidates.append(
                {
                    "article_id": i + 1,
                    "is_core": True,
                    "ai_base_score": 8.0,
                    "final_score": 8.0 - i * 0.01,
                }
            )
        for i in range(8):
            candidates.append(
                {
                    "article_id": 50 + i,
                    "is_core": False,
                    "ai_base_score": 7.5,
                    "final_score": 7.5 - i * 0.01,
                }
            )
        candidates.append(
            {
                "article_id": 90,
                "is_core": False,
                "ai_base_score": 6.1,
                "final_score": 1.0,
            }
        )
        selected = allocate_slots(candidates, rng=random.Random(2))
        self.assertEqual(sum(1 for x in selected if x["slot"] == "exploit"), 11)
        self.assertEqual(sum(1 for x in selected if x["slot"] == "explore"), 7)
        self.assertEqual(sum(1 for x in selected if x["slot"] == "random"), 2)


if __name__ == "__main__":
    unittest.main()
