from __future__ import annotations

import io
import json
import random
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from tests.support import PROJECT_ROOT, RadarTestCase, add_article

from radar import load_config
from radar.db import apply_feedback, feedback_stats, mark_fetch_failure, sync_sources
from radar.notifier import pick_for_display
from radar.ranker import effective_age_hours, preference_multiplier, select
import run as radar_run

UTC = timezone.utc


class SyncSourcesCircuitBreakerTests(RadarTestCase):
    def test_sync_sources_preserves_disabled_state(self) -> None:
        sid = self.core_ids[0]
        for _ in range(5):
            mark_fetch_failure(self.conn, sid, max_failures=5)
        before = self.conn.execute(
            "SELECT enabled, consecutive_failures FROM sources WHERE source_id = ?",
            (sid,),
        ).fetchone()
        self.assertEqual(before["enabled"], 0)
        self.assertEqual(before["consecutive_failures"], 5)

        # Re-syncing identical sources.json must NOT re-enable a circuit-broken source.
        sync_sources(self.conn, PROJECT_ROOT / "sources.json")
        after = self.conn.execute(
            "SELECT enabled, consecutive_failures FROM sources WHERE source_id = ?",
            (sid,),
        ).fetchone()
        self.assertEqual(after["enabled"], 0)
        self.assertEqual(after["consecutive_failures"], 5)

    def test_sync_sources_reenables_when_feed_url_changes(self) -> None:
        sid = self.core_ids[0]
        for _ in range(5):
            mark_fetch_failure(self.conn, sid, max_failures=5)

        items = json.loads((PROJECT_ROOT / "sources.json").read_text(encoding="utf-8"))
        for item in items:
            if item["source_id"] == sid:
                item["url"] = "https://updated.example.com/feed.xml"
                item["feed_url"] = "https://updated.example.com/feed.xml"
                break
        with tempfile.TemporaryDirectory() as tmp:
            custom_path = Path(tmp) / "sources.json"
            custom_path.write_text(json.dumps(items), encoding="utf-8")
            sync_sources(self.conn, custom_path)

        row = self.conn.execute(
            "SELECT enabled, consecutive_failures, feed_url FROM sources WHERE source_id = ?",
            (sid,),
        ).fetchone()
        self.assertEqual(row["enabled"], 1)
        self.assertEqual(row["consecutive_failures"], 0)
        self.assertEqual(row["feed_url"], "https://updated.example.com/feed.xml")


class GoogleNewsWindowTests(unittest.TestCase):
    def test_breaking_sources_use_12h_window(self) -> None:
        items = json.loads((PROJECT_ROOT / "sources.json").read_text(encoding="utf-8"))
        by_id = {item["source_id"]: item for item in items}
        for sid in ("reuters_breaking_1h", "ap_breaking_1h", "bloomberg_markets_1h"):
            self.assertIn("when:12h", by_id[sid]["feed_url"], sid)
            self.assertNotIn("when:1h", by_id[sid]["feed_url"], sid)


class SlotBalancedDisplayTests(unittest.TestCase):
    def test_display_eight_keeps_exploit_explore_and_random(self) -> None:
        items = []
        # 11 high-scoring exploit items that would otherwise take all 8 display slots.
        for i in range(11):
            items.append({"article_id": i + 1, "slot": "exploit", "final_score": 9.5 - i * 0.05})
        for i in range(7):
            items.append({"article_id": 100 + i, "slot": "explore", "final_score": 8.0 - i * 0.05})
        for i in range(2):
            items.append({"article_id": 200 + i, "slot": "random", "final_score": 6.2 - i * 0.05})

        shown = pick_for_display(items, display_max=8)
        self.assertEqual(len(shown), 8)
        slots = [x["slot"] for x in shown]
        self.assertEqual(slots.count("exploit"), 4)
        self.assertEqual(slots.count("explore"), 3)
        self.assertEqual(slots.count("random"), 1)
        scores = [x["final_score"] for x in shown]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_display_six_keeps_slot_diversity(self) -> None:
        items = []
        for i in range(11):
            items.append({"article_id": i + 1, "slot": "exploit", "final_score": 9.5 - i * 0.05})
        for i in range(7):
            items.append({"article_id": 100 + i, "slot": "explore", "final_score": 8.0 - i * 0.05})
        for i in range(2):
            items.append({"article_id": 200 + i, "slot": "random", "final_score": 6.2 - i * 0.05})

        shown = pick_for_display(items, display_max=6)
        slots = [x["slot"] for x in shown]
        self.assertEqual(slots.count("exploit"), 3)
        self.assertEqual(slots.count("explore"), 2)
        self.assertEqual(slots.count("random"), 1)

    def test_display_backfills_when_slot_short(self) -> None:
        items = [
            {"article_id": i + 1, "slot": "exploit", "final_score": 9.0 - i * 0.1}
            for i in range(10)
        ]
        shown = pick_for_display(items, display_max=8)
        self.assertEqual(len(shown), 8)


class PublishedAtAndTTLTests(RadarTestCase):
    def test_effective_age_uses_published_at_when_older(self) -> None:
        now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
        seen = (now - timedelta(hours=1)).isoformat()
        pub = (now - timedelta(hours=48)).isoformat()
        self.assertAlmostEqual(effective_age_hours(pub, seen, now=now), 48.0, places=5)
        # Missing or future published_at falls back to first_seen_at.
        self.assertAlmostEqual(effective_age_hours(None, seen, now=now), 1.0, places=5)
        future_pub = (now + timedelta(hours=5)).isoformat()
        self.assertAlmostEqual(effective_age_hours(future_pub, seen, now=now), 1.0, places=5)

    def test_ttl_filters_stale_news_and_evergreen(self) -> None:
        now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
        fresh_news = add_article(
            self.conn,
            source_id="reuters_breaking_1h",
            title="fresh news",
            n=1,
            status="scored",
            ai_base_score=8.5,
            first_seen_at=(now - timedelta(hours=2)).isoformat(),
        )
        stale_news = add_article(
            self.conn,
            source_id="reuters_breaking_1h",
            title="stale news",
            n=2,
            status="scored",
            ai_base_score=9.5,
            first_seen_at=(now - timedelta(hours=1)).isoformat(),
        )
        # Backdate published_at to 10 days ago (> 7 day news TTL).
        self.conn.execute(
            "UPDATE articles SET published_at = ? WHERE article_id = ?",
            ((now - timedelta(days=10)).isoformat(), stale_news),
        )
        stale_evergreen = add_article(
            self.conn,
            source_id="quanta_magazine",
            title="ancient evergreen",
            n=3,
            status="scored",
            ai_base_score=9.5,
            first_seen_at=(now - timedelta(hours=1)).isoformat(),
        )
        self.conn.execute(
            "UPDATE articles SET published_at = ? WHERE article_id = ?",
            ((now - timedelta(days=45)).isoformat(), stale_evergreen),
        )
        self.conn.commit()

        selected = select(self.conn, now=now)
        ids = {c["article_id"] for c in selected}
        self.assertIn(fresh_news, ids)
        self.assertNotIn(stale_news, ids)
        self.assertNotIn(stale_evergreen, ids)


class PreferenceMultiplierTests(RadarTestCase):
    def test_feedback_boosts_liked_and_penalizes_garbage(self) -> None:
        now = datetime.now(UTC)
        liked_src = "simon_willison"
        disliked_src = "quanta_magazine"

        for i in range(4):
            aid = add_article(
                self.conn,
                source_id=liked_src,
                title=f"liked past {i}",
                n=10 + i,
                status="pushed",
                ai_base_score=8.0,
                first_seen_at=(now - timedelta(days=2)).isoformat(),
            )
            apply_feedback(self.conn, aid, "used")
        for i in range(4):
            aid = add_article(
                self.conn,
                source_id=disliked_src,
                title=f"garbage past {i}",
                n=20 + i,
                status="pushed",
                ai_base_score=8.0,
                first_seen_at=(now - timedelta(days=2)).isoformat(),
            )
            apply_feedback(self.conn, aid, "garbage")

        stats = feedback_stats(self.conn, window_days=90)
        liked_mult = preference_multiplier(liked_src, "AI", stats, max_boost=0.15)
        disliked_mult = preference_multiplier(disliked_src, "science", stats, max_boost=0.15)
        neutral_mult = preference_multiplier("atlas_obscura", "oddities", stats, max_boost=0.15)

        self.assertGreater(liked_mult, 1.0)
        self.assertLessEqual(liked_mult, 1.15)
        self.assertLess(disliked_mult, 1.0)
        self.assertGreaterEqual(disliked_mult, 0.85)
        self.assertAlmostEqual(neutral_mult, 1.0, places=9)

        # Verify ranking reflects the preference multiplier on equal base scores.
        cand_liked = add_article(
            self.conn,
            source_id=liked_src,
            title="new liked candidate",
            n=100,
            status="scored",
            ai_base_score=8.0,
            first_seen_at=now.isoformat(),
        )
        cand_disliked = add_article(
            self.conn,
            source_id=disliked_src,
            title="new disliked candidate",
            n=101,
            status="scored",
            ai_base_score=8.0,
            first_seen_at=now.isoformat(),
        )
        selected = {c["article_id"]: c for c in select(self.conn, now=now)}
        self.assertGreater(
            selected[cand_liked]["final_score"],
            selected[cand_disliked]["final_score"],
        )


class JsonOutputPipelineTests(unittest.TestCase):
    def test_run_json_outputs_structured_cards_and_form_blurbs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "radar.db")
            buf = io.StringIO()
            with (
                patch("radar.summarizer.enrich_article_body", return_value=None),
                redirect_stdout(buf),
            ):
                radar_run.run(
                    mock_llm=True,
                    seed_fixtures=True,
                    skip_fetch=True,
                    db_path=db_path,
                    json_output=True,
                )
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["form_prompt"], "勾几条你感兴趣、想让我挖的")
            self.assertEqual(payload["count"], 8)
            self.assertEqual(len(payload["items"]), 8)
            slots = [item["slot"] for item in payload["items"]]
            self.assertIn("exploit", slots)
            self.assertIn("explore", slots)
            self.assertIn("random", slots)
            for item in payload["items"]:
                self.assertTrue(item["hook"])
                self.assertTrue(item["cut"])
                self.assertTrue(item["form_blurb"])
                self.assertTrue(item["form_label"])
                self.assertTrue(item["form_value"].startswith(f"#{item['article_id']} "))
                self.assertTrue(item["original_url"].startswith("https://fixtures.local/"))


if __name__ == "__main__":
    unittest.main()
