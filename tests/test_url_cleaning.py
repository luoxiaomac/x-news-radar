from __future__ import annotations

import unittest

from tests.support import RadarTestCase, add_article

from radar.dedup import clean_url, url_hash
from radar.db import url_hash_exists


class UrlCleaningTests(RadarTestCase):
    def test_strips_tracking_params(self) -> None:
        dirty = (
            "https://Example.COM/a/b?utm_source=x&utm_medium=rss&utm_campaign=c"
            "&ref=tw&source=feed&fbclid=abc&gclid=xyz&keep=1#frag"
        )
        cleaned = clean_url(dirty)
        self.assertEqual(cleaned, "https://example.com/a/b?keep=1")
        self.assertNotIn("utm_", cleaned)
        self.assertNotIn("fbclid", cleaned)
        self.assertNotIn("gclid", cleaned)
        self.assertNotIn("ref=", cleaned)
        self.assertNotIn("source=", cleaned)
        self.assertNotIn("#frag", cleaned)

    def test_hash_stable_after_tracking_strip(self) -> None:
        a = "https://site.test/p?id=9&utm_source=a&fbclid=1"
        b = "https://SITE.test/p?gclid=zz&id=9&ref=x&source=y"
        self.assertEqual(url_hash(a), url_hash(b))
        self.assertNotEqual(
            url_hash("https://site.test/p?id=9"),
            url_hash("https://site.test/p?id=10"),
        )

    def test_hard_dedup_skips_existing_hash(self) -> None:
        url = "https://site.test/item/1"
        add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="one",
            url=url + "?utm_source=rss",
            n=1,
        )
        self.assertTrue(url_hash_exists(self.conn, url_hash(url + "?fbclid=qq")))
        from radar.db import insert_article

        aid = insert_article(
            self.conn,
            source_id=self.core_ids[0],
            original_url=url,
            url_hash=url_hash(url + "?gclid=1"),
            title="dup",
            content_snapshot="dup",
            published_at=None,
        )
        self.assertIsNone(aid)


if __name__ == "__main__":
    unittest.main()
