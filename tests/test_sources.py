from __future__ import annotations

import json
import unittest
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent


class SourcesManifestTests(unittest.TestCase):
    def test_feeds_manifest_fields(self) -> None:
        items = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(items), 20)
        ids = [row["source_id"] for row in items]
        urls = [row.get("feed_url") or row.get("url") for row in items]
        self.assertEqual(len(set(ids)), len(items))
        self.assertEqual(len(set(urls)), len(items))
        for row in items:
            feed = row.get("feed_url") or row.get("url")
            parsed = urlparse(str(feed))
            if row.get("source_type") == "inbox":
                self.assertTrue(str(feed).startswith("https://"))
            elif parsed.hostname in {"127.0.0.1", "localhost"}:
                self.assertEqual(parsed.scheme, "http")
            else:
                self.assertTrue(str(feed).startswith("https://"))
            self.assertEqual(row.get("url"), row.get("feed_url") or row.get("url"))
            self.assertIn("category", row)
            self.assertIn("source_type", row)
            self.assertIn(row["source_type"], {"rss", "atom", "reddit", "inbox"})
            self.assertIn("source_tier", row)
            self.assertIn(row["source_tier"], {"S", "A", "B"})
            self.assertIn("name", row)

    def test_reddit_sources_registered(self) -> None:
        items = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
        by_id = {row["source_id"]: row for row in items}
        expected = {
            "reddit_nottheonion",
            "reddit_crazyideas",
            "reddit_showerthoughts",
            "reddit_boringdystopia",
        }
        self.assertTrue(expected.issubset(by_id))
        for sid in expected:
            self.assertEqual(by_id[sid]["source_type"], "reddit")

    def test_local_rsshub_sources_registered(self) -> None:
        items = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
        by_id = {row["source_id"]: row for row in items}
        expected = {
            "cls_telegraph": "http://127.0.0.1:1200/cls/telegraph",
            "thepaper_fast": "http://127.0.0.1:1200/thepaper/channel/25950",
            "caixin_hot": "http://127.0.0.1:1200/caixin/latest",
        }
        for sid, feed in expected.items():
            self.assertIn(sid, by_id)
            self.assertEqual(by_id[sid]["feed_url"], feed)
            self.assertEqual(by_id[sid]["source_type"], "rss")


if __name__ == "__main__":
    unittest.main()
