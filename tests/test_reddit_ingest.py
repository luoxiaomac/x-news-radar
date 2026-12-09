from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import RadarTestCase

from radar.db import get_article
from radar.dedup import url_hash
from radar.fetcher import fetch_all
from radar.reddit_ingest import ingest_items, resolve_source_id

ROOT = Path(__file__).resolve().parent.parent


class RedditSourcesTests(unittest.TestCase):
    def test_four_reddit_ids_in_manifest(self) -> None:
        items = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
        ids = {row["source_id"] for row in items}
        expected = {
            "reddit_nottheonion",
            "reddit_crazyideas",
            "reddit_showerthoughts",
            "reddit_boringdystopia",
        }
        self.assertTrue(expected.issubset(ids))


class RedditIngestTests(RadarTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.known = {
            "reddit_nottheonion",
            "reddit_crazyideas",
            "reddit_showerthoughts",
            "reddit_boringdystopia",
        }

    def test_alias_mapping(self) -> None:
        self.assertEqual(
            resolve_source_id({"subreddit": "r/nottheonion"}, self.known),
            "reddit_nottheonion",
        )
        self.assertEqual(
            resolve_source_id({"subreddit": "Showerthoughts"}, self.known),
            "reddit_showerthoughts",
        )
        self.assertEqual(
            resolve_source_id({"source_id": "reddit_boringdystopia"}, self.known),
            "reddit_boringdystopia",
        )
        self.assertEqual(
            resolve_source_id({"subreddit": "r/LocalLLaMA"}, {"reddit_localllama"}),
            "reddit_localllama",
        )
        self.assertEqual(
            resolve_source_id({"subreddit": "r/OpenAI"}, {"reddit_openai"}),
            "reddit_openai",
        )

    def test_unknown_subreddit_errors(self) -> None:
        with self.assertRaises(ValueError):
            resolve_source_id({"subreddit": "r/worldnews"}, self.known)

    def test_ingest_inserts_pending(self) -> None:
        stats = ingest_items(
            self.conn,
            [
                {
                    "subreddit": "r/nottheonion",
                    "title": "Town bans leftover soup",
                    "url": "https://www.reddit.com/r/nottheonion/comments/abc/soup/",
                    "selftext": "A local ordinance surprises residents.",
                    "created_utc": 1765094400,
                }
            ],
            sync=True,
        )
        self.assertEqual(stats["inserted"], 1)
        self.assertEqual(stats["skipped"], 0)
        row = self.conn.execute(
            "SELECT * FROM articles WHERE title = ?",
            ("Town bans leftover soup",),
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["source_id"], "reddit_nottheonion")
        self.assertIn("ordinance", row["content_snapshot"])
        self.assertIsNone(row["ai_base_score"])

    def test_ingest_skips_duplicate_url(self) -> None:
        post = {
            "source_id": "reddit_crazyideas",
            "title": "Replace traffic lights with dice",
            "url": "https://www.reddit.com/r/crazyideas/comments/zzz/dice/",
        }
        first = ingest_items(self.conn, [post], sync=True)
        second = ingest_items(self.conn, [post], sync=False)
        self.assertEqual(first["inserted"], 1)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(second["skipped"], 1)
        n = self.conn.execute(
            "SELECT COUNT(*) AS n FROM articles WHERE url_hash = ?",
            (url_hash("https://www.reddit.com/r/crazyideas/comments/zzz/dice/"),),
        ).fetchone()["n"]
        self.assertEqual(n, 1)

    def test_fetcher_does_not_http_fetch_reddit(self) -> None:
        called_urls: list[str] = []

        def fake_get(url, *args, **kwargs):
            called_urls.append(url)
            raise TimeoutError("10s")

        with patch("radar.fetcher.requests.get", side_effect=fake_get):
            stats = fetch_all(self.conn)
        expected_reddit = sum(
            1
            for row in json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
            if row.get("source_type") == "reddit"
        )
        reddit_feeds = [
            "https://www.reddit.com/r/nottheonion/",
            "https://www.reddit.com/r/crazyideas/",
            "https://www.reddit.com/r/Showerthoughts/",
            "https://www.reddit.com/r/boringdystopia/",
            "https://www.reddit.com/r/LocalLLaMA/",
            "https://www.reddit.com/r/OpenAI/",
        ]
        for feed in reddit_feeds:
            self.assertNotIn(feed, called_urls)
        self.assertEqual(stats.get("skipped", 0), expected_reddit)
        # reddit sources stay enabled
        enabled = self.conn.execute(
            """
            SELECT COUNT(*) AS n FROM sources
            WHERE source_type = 'reddit' AND enabled = 1
            """
        ).fetchone()["n"]
        self.assertEqual(enabled, expected_reddit)


if __name__ == "__main__":
    unittest.main()
