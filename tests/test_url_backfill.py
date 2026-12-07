from __future__ import annotations

import unittest

from tests.support import RadarTestCase, add_article

from radar.notifier import backfill_url, format_item, render_briefing


class UrlBackfillTests(RadarTestCase):
    def test_backfill_ignores_claimed_url(self) -> None:
        real = "https://real.example.org/paper/42"
        aid = add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="A real paper",
            url=real,
            n=1,
            status="scored",
            ai_base_score=8.8,
            angle="机制可讲清",
        )
        got = backfill_url(self.conn, aid, "https://model.invalid/hallucinated")
        self.assertEqual(got, real)
        self.assertNotIn("hallucinated", got)

    def test_briefing_uses_sqlite_url_not_item_field(self) -> None:
        real = "https://real.example.org/only-this"
        aid = add_article(
            self.conn,
            source_id=self.explore_ids[0],
            title="Obscure coastal finding",
            url=real,
            n=2,
            status="scored",
            ai_base_score=7.1,
            angle="海岸与城市峡谷同构",
        )
        text = render_briefing(
            self.conn,
            [
                {
                    "article_id": aid,
                    "slot": "explore",
                    "hook": "海岸线藏着城市峡谷的同构。",
                    "cut": "海岸与城市峡谷同构",
                    "card_suffix": "",
                    "original_url": "https://invented.invalid/nope",
                }
            ],
        )
        self.assertIn(real, text)
        self.assertNotIn("invented.invalid", text)
        self.assertTrue(any(f"【#{aid}" in ln for ln in text.splitlines()))
        self.assertTrue(any(ln.startswith("🔗 ") and "real.example.org" in ln for ln in text.splitlines()))

    def test_briefing_item_format(self) -> None:
        block = format_item(
            {
                "article_id": 104,
                "slot": "exploit",
                "hook": "蜂群用电场投票。",
                "cut": "把电场当基础设施",
                "card_suffix": "",
            },
            "https://example.org/bee",
        )
        lines = block.splitlines()
        self.assertEqual(lines[0], "【#104 🎯精准】蜂群用电场投票。")
        self.assertEqual(lines[1], "💡 切口：把电场当基础设施")
        self.assertEqual(lines[2], "🔗 https://example.org/bee")


if __name__ == "__main__":
    unittest.main()
