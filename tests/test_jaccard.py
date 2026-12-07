from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from tests.support import RadarTestCase, add_article

from radar.dedup import jaccard, soft_dedup, tokenize_title

UTC = timezone.utc


class JaccardTests(RadarTestCase):
    def test_identical_titles_are_one(self) -> None:
        tokens = tokenize_title("Bee colonies vote with electric fields")
        self.assertEqual(jaccard(tokens, tokens), 1.0)

    def test_similar_english_above_threshold(self) -> None:
        a = tokenize_title("Bee colonies vote with electric fields at night")
        b = tokenize_title("Bee colonies vote with electric fields at dusk")
        self.assertGreater(jaccard(a, b), 0.65)

    def test_unrelated_below_threshold(self) -> None:
        a = tokenize_title("Bee colonies vote with electric fields")
        b = tokenize_title("Medieval lock implements two-factor possession")
        self.assertLess(jaccard(a, b), 0.65)

    def test_cjk_bigrams(self) -> None:
        a = tokenize_title("蜜蜂用电场所导航的新证据")
        b = tokenize_title("蜜蜂用电场所导航的旧证据")
        self.assertGreater(jaccard(a, b), 0.65)
        c = tokenize_title("中世纪门锁实现双因素持有")
        self.assertLess(jaccard(a, c), 0.65)

    def test_soft_dedup_drops_within_48h(self) -> None:
        add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="Bee colonies vote with electric fields at night",
            n=1,
            status="scored",
            ai_base_score=8.0,
        )
        dup_id = add_article(
            self.conn,
            source_id=self.core_ids[1],
            title="Bee colonies vote with electric fields at dusk",
            n=2,
        )
        dropped = soft_dedup(self.conn)
        self.assertEqual(dropped, 1)
        status = self.conn.execute(
            "SELECT status, drop_reason FROM articles WHERE article_id = ?",
            (dup_id,),
        ).fetchone()
        self.assertEqual(status["status"], "dropped")
        self.assertIn("jaccard", status["drop_reason"])

    def test_soft_dedup_ignores_older_than_48h(self) -> None:
        old = (datetime.now(UTC) - timedelta(hours=72)).replace(microsecond=0).isoformat()
        add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="Bee colonies vote with electric fields at night",
            n=1,
            status="pushed",
            ai_base_score=8.0,
            first_seen_at=old,
        )
        new_id = add_article(
            self.conn,
            source_id=self.core_ids[1],
            title="Bee colonies vote with electric fields at dusk",
            n=2,
        )
        dropped = soft_dedup(self.conn)
        self.assertEqual(dropped, 0)
        status = self.conn.execute(
            "SELECT status FROM articles WHERE article_id = ?",
            (new_id,),
        ).fetchone()
        self.assertEqual(status["status"], "pending")


if __name__ == "__main__":
    unittest.main()
