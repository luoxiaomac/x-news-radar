from __future__ import annotations

import unittest
from pathlib import Path

from tests.support import RadarTestCase, add_article

from radar import ROOT
from feedback import apply_taste_roll, parse_command


class FeedbackTests(RadarTestCase):
    def test_parse_commands(self) -> None:
        self.assertEqual(parse_command("#104 用了"), (104, "用了"))
        self.assertEqual(parse_command("12 好"), (12, "好"))
        self.assertEqual(parse_command("#3 垃圾"), (3, "垃圾"))
        self.assertEqual(parse_command("#9 展开"), (9, "展开"))
        self.assertEqual(parse_command("#108 写"), (108, "用了"))
        self.assertEqual(parse_command("#108 滚"), (108, "垃圾"))

    def test_expand_does_not_roll_taste(self) -> None:
        taste = Path(self._tmp.name) / "taste.md"
        taste.write_text(
            (ROOT / "taste.md").read_text(encoding="utf-8"), encoding="utf-8"
        )
        before = taste.read_text(encoding="utf-8")
        aid = add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="Expand me",
            n=1,
            status="pushed",
            ai_base_score=8.0,
        )
        article = self.conn.execute(
            "SELECT * FROM articles WHERE article_id = ?", (aid,)
        ).fetchone()
        apply_taste_roll(taste, "展开", article, 15)
        self.assertEqual(taste.read_text(encoding="utf-8"), before)

    def test_positive_rolls_and_caps_at_15(self) -> None:
        taste = Path(self._tmp.name) / "taste.md"
        taste.write_text(
            (ROOT / "taste.md").read_text(encoding="utf-8"), encoding="utf-8"
        )
        for i in range(20):
            aid = add_article(
                self.conn,
                source_id=self.core_ids[i % len(self.core_ids)],
                title=f"Sample {i}",
                n=i + 1,
                status="pushed",
                ai_base_score=8.0,
                angle="角度",
            )
            article = self.conn.execute(
                "SELECT * FROM articles WHERE article_id = ?", (aid,)
            ).fetchone()
            apply_taste_roll(taste, "好", article, 15)
        text = taste.read_text(encoding="utf-8")
        lines = [
            line
            for line in text.splitlines()
            if line.startswith("- [")
            and "RADAR" not in line
        ]
        # count only between markers
        from feedback import read_examples

        examples = read_examples(text)
        self.assertEqual(len(examples), 15)
        self.assertTrue(examples[0].startswith("- [正][好]"))
        self.assertIn("Sample 19", examples[0])


if __name__ == "__main__":
    unittest.main()
