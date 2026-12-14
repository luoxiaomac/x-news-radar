from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.support import RadarTestCase, add_article

from radar.db import sync_sources
from radar.dedup import soft_dedup
from radar.fetcher import import_x_inbox
from radar.notifier import format_item, pick_for_display, pick_breaking_pins
from radar.ranker import decay_params, resolve_freshness, select

UTC = timezone.utc
ROOT = Path(__file__).resolve().parent.parent


def _seen(now: datetime, hours: float) -> str:
    return (now - timedelta(hours=hours)).replace(microsecond=0).isoformat()


class TrackManifestTests(unittest.TestCase):
    def test_every_source_has_aligned_track_and_freshness(self) -> None:
        items = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
        for row in items:
            self.assertIn(row.get("track"), {"breaking", "evergreen"}, row["source_id"])
            self.assertIn(row.get("freshness"), {"news", "evergreen"}, row["source_id"])
            if row["track"] == "breaking":
                self.assertEqual(row["freshness"], "news", row["source_id"])
            else:
                self.assertEqual(row["freshness"], "evergreen", row["source_id"])
        by_id = {row["source_id"]: row for row in items}
        self.assertEqual(by_id["reuters_breaking_1h"]["track"], "breaking")
        self.assertIn("when:1h", by_id["reuters_breaking_1h"]["url"])
        self.assertIn("when:1h", by_id["bloomberg_markets_1h"]["url"])
        self.assertNotIn("bloomberg_1h", by_id)
        for sid in (
            "whitehouse_briefs",
            "36kr_newsflashes",
            "linux_do_latest",
            "entomology_today",
            "medievalists",
            "x_breaking_inbox",
        ):
            self.assertIn(sid, by_id)


class TrackSyncTests(RadarTestCase):
    def test_sync_writes_track_and_reenables_json_sources(self) -> None:
        self.conn.execute(
            "UPDATE sources SET enabled = 0, consecutive_failures = 0 "
            "WHERE source_id = 'entomology_today'"
        )
        self.conn.commit()
        sync_sources(self.conn)
        row = self.conn.execute(
            "SELECT enabled, track, freshness FROM sources WHERE source_id = 'entomology_today'"
        ).fetchone()
        self.assertEqual(row["enabled"], 1)
        self.assertEqual(row["track"], "evergreen")
        self.assertEqual(row["freshness"], "evergreen")
        inbox = self.conn.execute(
            "SELECT enabled, source_type, track FROM sources WHERE source_id = 'x_breaking_inbox'"
        ).fetchone()
        self.assertEqual(inbox["source_type"], "inbox")
        self.assertEqual(inbox["enabled"], 0)
        self.assertEqual(inbox["track"], "breaking")


class XInboxImportTests(RadarTestCase):
    def test_import_inserts_breaking_and_clears_file(self) -> None:
        inbox = Path(self._tmp.name) / "x_inbox.json"
        inbox.write_text(
            json.dumps(
                [
                    {
                        "title": "Cabinet secretary resigns after vote",
                        "url": "https://x.com/example/status/111",
                        "published_at": "2026-12-10T01:00:00+00:00",
                        "summary": "Who did what",
                    },
                    {
                        "title": "Cabinet secretary resigns after vote",
                        "url": "https://x.com/example/status/111?utm_source=x",
                    },
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        stats = import_x_inbox(self.conn, inbox_path=inbox)
        self.assertEqual(stats["inserted"], 1)
        self.assertEqual(stats["cleared"], 1)
        self.assertEqual(json.loads(inbox.read_text(encoding="utf-8")), [])
        row = self.conn.execute(
            "SELECT title, track, source_id, status FROM articles ORDER BY article_id DESC LIMIT 1"
        ).fetchone()
        self.assertEqual(row["track"], "breaking")
        self.assertEqual(row["source_id"], "x_breaking_inbox")
        self.assertEqual(row["status"], "pending")
        # second import of empty/cleared file is a no-op
        stats2 = import_x_inbox(self.conn, inbox_path=inbox)
        self.assertEqual(stats2["inserted"], 0)


class TrackDedupWindowTests(RadarTestCase):
    def test_breaking_soft_dedup_uses_12h_not_48h(self) -> None:
        old = _seen(datetime.now(UTC), 24)
        add_article(
            self.conn,
            source_id="reuters_breaking_1h",
            title="Bee colonies vote with electric fields at night",
            n=1,
            status="scored",
            ai_base_score=8.0,
            first_seen_at=old,
        )
        self.conn.execute(
            "UPDATE articles SET track = 'breaking' WHERE title LIKE 'Bee colonies%night'"
        )
        self.conn.commit()
        new_id = add_article(
            self.conn,
            source_id="ap_breaking_1h",
            title="Bee colonies vote with electric fields at dusk",
            n=2,
        )
        self.conn.execute(
            "UPDATE articles SET track = 'breaking' WHERE article_id = ?", (new_id,)
        )
        self.conn.commit()
        dropped = soft_dedup(self.conn)
        self.assertEqual(dropped, 0)
        status = self.conn.execute(
            "SELECT status FROM articles WHERE article_id = ?", (new_id,)
        ).fetchone()
        self.assertEqual(status["status"], "pending")

    def test_evergreen_soft_dedup_still_48h(self) -> None:
        add_article(
            self.conn,
            source_id="quanta_magazine",
            title="Bee colonies vote with electric fields at night",
            n=11,
            status="scored",
            ai_base_score=8.0,
        )
        self.conn.execute(
            "UPDATE articles SET track = 'evergreen' WHERE title LIKE 'Bee colonies%night'"
        )
        dup_id = add_article(
            self.conn,
            source_id="psypost",
            title="Bee colonies vote with electric fields at dusk",
            n=12,
        )
        self.conn.execute(
            "UPDATE articles SET track = 'evergreen' WHERE article_id = ?", (dup_id,)
        )
        self.conn.commit()
        dropped = soft_dedup(self.conn)
        self.assertEqual(dropped, 1)


class BreakingPinTests(RadarTestCase):
    def test_pins_top_seats_without_padding(self) -> None:
        now = datetime.now(UTC)
        items = []
        # two heavy breaking within 4h
        for i, score in enumerate((9.2, 8.8, 7.0)):
            aid = add_article(
                self.conn,
                source_id="reuters_breaking_1h",
                title=f"breaking heavy {i}",
                n=100 + i,
                status="scored",
                ai_base_score=score,
                first_seen_at=_seen(now, 1),
            )
            items.append(
                {
                    "article_id": aid,
                    "slot": "exploit",
                    "final_score": score,
                    "ai_base_score": score,
                    "hours_since_seen": 1.0,
                    "track": "breaking",
                    "freshness": "breaking",
                    "title": f"breaking heavy {i}",
                    "angle": "谁做了什么",
                }
            )
        # evergreen fillers
        for i in range(8):
            aid = add_article(
                self.conn,
                source_id="quanta_magazine",
                title=f"evergreen {i}",
                n=200 + i,
                status="scored",
                ai_base_score=8.0,
            )
            items.append(
                {
                    "article_id": aid,
                    "slot": "explore" if i % 2 else "exploit",
                    "final_score": 7.5 - i * 0.01,
                    "ai_base_score": 8.0,
                    "hours_since_seen": 10.0,
                    "track": "evergreen",
                    "freshness": "evergreen",
                    "title": f"evergreen {i}",
                    "angle": "机制",
                }
            )
        pins = pick_breaking_pins(items, pin_max=2, max_age_hours=4, min_score=8.0)
        self.assertEqual(len(pins), 2)
        self.assertTrue(all(p.get("breaking_pin") for p in pins))
        # score 7.0 breaking should not pin
        self.assertTrue(all(float(p["ai_base_score"]) >= 8.0 for p in pins))

        shown = pick_for_display(items, display_max=8, breaking_pin_max=2)
        self.assertLessEqual(len(shown), 8)
        self.assertTrue(shown[0].get("breaking_pin"))
        self.assertTrue(shown[1].get("breaking_pin"))
        card = format_item(shown[0], "https://example.com/a")
        self.assertIn("⚡快讯", card)

        # no eligible pins -> no fake seats
        evergreen_only = [c for c in items if c["track"] == "evergreen"]
        shown2 = pick_for_display(evergreen_only, display_max=8, breaking_pin_max=2)
        self.assertFalse(any(c.get("breaking_pin") for c in shown2))

    def test_breaking_decay_steeper_than_legacy_news(self) -> None:
        from radar import load_config

        ranker = load_config()["ranker"]
        self.assertEqual(decay_params(ranker, "news"), (24.0, 1.6))
        self.assertEqual(decay_params(ranker, "breaking"), (4.0, 2.2))
        self.assertEqual(
            resolve_freshness(ranker, "news", track="breaking"), "breaking"
        )


if __name__ == "__main__":
    unittest.main()
