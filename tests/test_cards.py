from __future__ import annotations

import unittest

from tests.support import RadarTestCase, add_article

from radar.cards import (
    MockCardClient,
    certainty_suffix,
    fallback_cut,
    fallback_hook,
    generate_card_fields,
    parse_card_items,
    slot_label,
    validate_card_item,
)
from radar.db import get_article
from radar.notifier import format_item, notify, pick_for_display, render_briefing
from radar.ranker import select
import random


class CardUnitTests(unittest.TestCase):
    def test_slot_labels(self) -> None:
        self.assertEqual(slot_label("exploit"), "🎯精准")
        self.assertEqual(slot_label("explore"), "🎲跨界")
        self.assertEqual(slot_label("random"), "🎁盲盒")

    def test_certainty_suffix(self) -> None:
        self.assertEqual(
            certainty_suffix(
                fact_certainty="high",
                source_type="rss",
                content_snapshot="x" * 200,
            ),
            "",
        )
        self.assertIn(
            "❓未证实",
            certainty_suffix(
                fact_certainty="low",
                source_type="rss",
                content_snapshot="x" * 200,
            ),
        )
        self.assertIn(
            "⚠️单源",
            certainty_suffix(
                fact_certainty="high",
                source_type="reddit",
                content_snapshot="x" * 200,
            ),
        )
        self.assertIn(
            "⚠️单源",
            certainty_suffix(
                fact_certainty="medium",
                source_type="rss",
                content_snapshot="短",
                thin=True,
            ),
        )

    def test_hook_clip(self) -> None:
        long_title = "甲" * 80
        hook = fallback_hook(title=long_title)
        self.assertLessEqual(len(hook), 65)
        self.assertTrue(hook.endswith("…"))

    def test_validate_and_parse(self) -> None:
        ok = validate_card_item(
            {"article_id": "9", "hook": "  反差一句。  ", "cut": " 底层逻辑。 "}
        )
        self.assertEqual(ok["article_id"], 9)
        self.assertEqual(ok["hook"], "反差一句。")
        self.assertIsNone(validate_card_item({"article_id": 1, "hook": "", "cut": "x"}))
        items = parse_card_items(
            {
                "items": [
                    {"article_id": 1, "hook": "a", "cut": "b"},
                    {"article_id": "x", "hook": "a", "cut": "b"},
                ]
            }
        )
        self.assertEqual(len(items), 1)


class CardFormatTests(RadarTestCase):
    def test_format_item_card_structure(self) -> None:
        block = format_item(
            {
                "article_id": 108,
                "slot": "explore",
                "hook": "印度政客办婚礼，百姓却当他民间英雄涌去狂欢。",
                "cut": "法治眼中的秩序崩坏，与草根眼中的庇护者英雄",
                "card_suffix": " | ⚠️单源",
            },
            "https://example.com/news/108",
        )
        lines = block.splitlines()
        self.assertEqual(
            lines[0],
            "【#108 🎲跨界】印度政客办婚礼，百姓却当他民间英雄涌去狂欢。",
        )
        self.assertEqual(
            lines[1],
            "💡 切口：法治眼中的秩序崩坏，与草根眼中的庇护者英雄 | ⚠️单源",
        )
        self.assertEqual(lines[2], "🔗 https://example.com/news/108")

    def test_briefing_uses_dividers_and_sqlite_url(self) -> None:
        aid = add_article(
            self.conn,
            source_id=self.explore_ids[0],
            title="Obscure coastal finding",
            url="https://real.example.org/coast",
            n=202,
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
                    "hook": "海岸线分形维数竟能预测鱼获。",
                    "cut": "自然形态与资源产量共享同一套分支逻辑",
                    "card_suffix": "",
                    "original_url": "https://invented.invalid/nope",
                }
            ],
        )
        self.assertIn("https://real.example.org/coast", text)
        self.assertNotIn("invented.invalid", text)
        self.assertIn("---", text)
        self.assertIn(f"【#{aid} 🎲跨界】", text)
        self.assertIn("💡 切口：", text)
        self.assertIn("🔗 https://real.example.org/coast", text)
        self.assertNotIn("角度：", text)

    def test_drop_item_without_url(self) -> None:
        text = render_briefing(
            self.conn,
            [
                {
                    "article_id": 999999,
                    "slot": "exploit",
                    "hook": "不应出现",
                    "cut": "无库记录",
                }
            ],
        )
        self.assertIn("本轮没有可推的新条目", text)
        self.assertNotIn("不应出现", text)


class DisplayCapTests(RadarTestCase):
    def test_pick_for_display_caps_and_keeps_order(self) -> None:
        items = [
            {"article_id": 1, "final_score": 3.0, "slot": "exploit"},
            {"article_id": 2, "final_score": 9.0, "slot": "explore"},
            {"article_id": 3, "final_score": 8.0, "slot": "exploit"},
            {"article_id": 4, "final_score": 7.0, "slot": "random"},
        ]
        shown = pick_for_display(items, display_max=3)
        self.assertEqual([x["article_id"] for x in shown], [2, 3, 4])

    def test_notify_marks_only_shown_items_pushed(self) -> None:
        # Build a scored pool large enough for select() then only push display subset.
        n = 0
        ids = []
        for i in range(15):
            n += 1
            ids.append(
                add_article(
                    self.conn,
                    source_id=self.core_ids[i % len(self.core_ids)],
                    title=f"core high {i}",
                    n=n,
                    status="scored",
                    ai_base_score=9.0 - i * 0.05,
                    angle=f"角度{i}",
                )
            )
        for i in range(12):
            n += 1
            ids.append(
                add_article(
                    self.conn,
                    source_id=self.explore_ids[i % len(self.explore_ids)],
                    title=f"explore high {i}",
                    n=n,
                    status="scored",
                    ai_base_score=8.5 - i * 0.05,
                    angle=f"跨界{i}",
                )
            )
        selected = select(self.conn, rng=random.Random(0))
        self.assertEqual(len(selected), 20)
        shown = pick_for_display(selected, display_max=8)
        for item in shown:
            item["hook"] = fallback_hook(title=item["title"])
            item["cut"] = fallback_cut(angle=item.get("angle"), title=item["title"])
            item["card_suffix"] = ""
        notify(self.conn, shown, mark_as_pushed=True, write_file=False)

        pushed = self.conn.execute(
            "SELECT article_id FROM articles WHERE status = 'pushed' ORDER BY article_id"
        ).fetchall()
        pushed_ids = {int(r["article_id"]) for r in pushed}
        self.assertEqual(pushed_ids, {int(x["article_id"]) for x in shown})
        self.assertEqual(len(pushed_ids), 8)

        # Remaining selected items stay in scored / unpublished pool.
        leftover = [x for x in selected if int(x["article_id"]) not in pushed_ids]
        self.assertEqual(len(leftover), 12)
        for item in leftover:
            row = get_article(self.conn, int(item["article_id"]))
            self.assertEqual(row["status"], "scored")
            self.assertEqual(row["pushed_count"], 0)

    def test_next_batch_draws_from_remaining_pool(self) -> None:
        n = 0
        for i in range(12):
            n += 1
            add_article(
                self.conn,
                source_id=self.core_ids[i % len(self.core_ids)],
                title=f"core {i}",
                n=n,
                status="scored",
                ai_base_score=9.0 - i * 0.1,
                angle="精准角度",
            )
        for i in range(10):
            n += 1
            add_article(
                self.conn,
                source_id=self.explore_ids[i % len(self.explore_ids)],
                title=f"explore {i}",
                n=n,
                status="scored",
                ai_base_score=8.0 - i * 0.1,
                angle="跨界角度",
            )
        selected = select(self.conn, rng=random.Random(1))
        first = pick_for_display(selected, display_max=8)
        for item in first:
            item["hook"] = "第一批"
            item["cut"] = "切口"
            item["card_suffix"] = ""
        notify(self.conn, first, mark_as_pushed=True, write_file=False)

        selected2 = select(self.conn, rng=random.Random(1))
        second = pick_for_display(selected2, display_max=6)
        self.assertTrue(second)
        self.assertLessEqual(len(second), 6)
        overlap = {int(x["article_id"]) for x in first} & {
            int(x["article_id"]) for x in second
        }
        self.assertEqual(overlap, set())

    def test_generate_card_fields_mock(self) -> None:
        aid = add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="Bee colonies vote with electric fields",
            url="https://fixtures.local/card/1",
            n=301,
            status="scored",
            ai_base_score=8.0,
            angle="电场当基础设施",
        )
        items = [
            {
                "article_id": aid,
                "slot": "exploit",
                "title": "Bee colonies vote with electric fields",
                "angle": "电场当基础设施",
                "summary": "蜂群用电场投票。",
                "ai_base_score": 8.0,
            }
        ]
        stats = generate_card_fields(
            self.conn, items, mock=True, client=MockCardClient()
        )
        self.assertEqual(stats["carded"], 1)
        self.assertTrue(items[0]["hook"])
        self.assertTrue(items[0]["cut"])
        self.assertLessEqual(len(items[0]["hook"]), 65)


if __name__ == "__main__":
    unittest.main()
