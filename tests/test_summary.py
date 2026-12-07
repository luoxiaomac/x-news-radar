from __future__ import annotations

import unittest
from unittest.mock import patch

from tests.support import RadarTestCase, add_article

from radar.db import connect, get_article, update_summary
from radar.notifier import format_item, render_briefing
from radar.summarizer import (
    MockSummaryClient,
    enrich_and_summarize,
    fallback_summary,
    parse_summary_items,
    validate_summary_item,
)


class SummaryValidationTests(unittest.TestCase):
    def test_validate_summary_item(self) -> None:
        ok = validate_summary_item(
            {"article_id": "12", "summary": "  甲团队发布研究。结论可核验。  "}
        )
        self.assertEqual(ok["article_id"], 12)
        self.assertEqual(ok["summary"], "甲团队发布研究。结论可核验。")

    def test_reject_missing_summary(self) -> None:
        self.assertIsNone(validate_summary_item({"article_id": 1}))
        self.assertIsNone(validate_summary_item({"article_id": 1, "summary": "  "}))

    def test_parse_items(self) -> None:
        items = parse_summary_items(
            {
                "items": [
                    {"article_id": 1, "summary": "一句话。"},
                    {"article_id": "x", "summary": "坏的"},
                    {"summary": "无 id"},
                ]
            }
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["article_id"], 1)

    def test_fallback_thin(self) -> None:
        text = fallback_summary(title="Hello", content_snapshot="短", thin=True)
        self.assertIn("依据有限", text)
        self.assertIn("Hello", text)


class SummaryPipelineTests(RadarTestCase):
    def test_schema_has_summary_column(self) -> None:
        cols = {
            row[1]
            for row in self.conn.execute("PRAGMA table_info(articles)").fetchall()
        }
        self.assertIn("summary", cols)

    def test_migrate_existing_db_adds_summary(self) -> None:
        """Re-open via connect() must add summary to a legacy-shaped table."""
        # Simulate legacy DB without summary by creating a fresh path then
        # dropping/rebuilding isn't needed: connect() always migrates.
        path = self._tmp.name + "/legacy.db"
        import sqlite3

        raw = sqlite3.connect(path)
        raw.executescript(
            """
            CREATE TABLE sources (
                source_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                feed_url TEXT NOT NULL,
                category TEXT NOT NULL,
                is_core INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                health_score REAL NOT NULL DEFAULT 10.0
            );
            CREATE TABLE articles (
                article_id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id TEXT NOT NULL,
                original_url TEXT NOT NULL,
                url_hash TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                content_snapshot TEXT,
                published_at TEXT,
                first_seen_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                angle TEXT
            );
            """
        )
        raw.commit()
        raw.close()
        conn = connect(path)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(articles)").fetchall()}
        self.assertIn("summary", cols)
        conn.close()

    def test_enrich_and_summarize_mock_writes_summary(self) -> None:
        aid = add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="Bee colonies vote with electric fields",
            url="https://fixtures.local/summary/1",
            n=101,
            status="scored",
            ai_base_score=8.0,
            angle="电场当基础设施",
        )
        # Short snapshot -> would try enrich; stub enrich to return longer body.
        self.conn.execute(
            "UPDATE articles SET content_snapshot = ? WHERE article_id = ?",
            ("短摘要", aid),
        )
        self.conn.commit()
        items = [
            {
                "article_id": aid,
                "slot": "exploit",
                "ai_base_score": 8.0,
                "title": "Bee colonies vote with electric fields",
                "angle": "电场当基础设施",
            }
        ]
        long_body = "A" * 900 + " Researchers measured hive electric fields during swarm votes."
        with patch(
            "radar.summarizer.enrich_article_body",
            return_value=long_body,
        ):
            stats = enrich_and_summarize(
                self.conn, items, mock=True, client=MockSummaryClient()
            )
        self.assertEqual(stats["enriched"], 1)
        self.assertEqual(stats["summarized"], 1)
        self.assertIn("summary", items[0])
        self.assertIn("模拟摘要", items[0]["summary"])
        row = get_article(self.conn, aid)
        self.assertEqual(row["summary"], items[0]["summary"])
        self.assertGreaterEqual(len(row["content_snapshot"]), 800)

    def test_briefing_card_uses_sqlite_url(self) -> None:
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
        update_summary(self.conn, aid, "研究团队测量海岸线分形维数。结果与鱼获相关。")
        text = render_briefing(
            self.conn,
            [
                {
                    "article_id": aid,
                    "slot": "explore",
                    "hook": "海岸线分形维数竟能预测鱼获。",
                    "cut": "海岸与城市峡谷同构",
                    "card_suffix": "",
                    "original_url": "https://invented.invalid/nope",
                }
            ],
        )
        self.assertIn("https://real.example.org/coast", text)
        self.assertNotIn("invented.invalid", text)
        self.assertIn("💡 切口：海岸与城市峡谷同构", text)
        self.assertIn(f"【#{aid} 🎲跨界】", text)
        self.assertNotIn("角度：", text)

    def test_format_item_structure(self) -> None:
        block = format_item(
            {
                "article_id": 104,
                "slot": "exploit",
                "hook": "蜂群用电场投票，群体决策看得见。",
                "cut": "把电场当基础设施",
                "card_suffix": "",
            },
            "https://example.org/bee",
        )
        lines = block.splitlines()
        self.assertEqual(lines[0], "【#104 🎯精准】蜂群用电场投票，群体决策看得见。")
        self.assertEqual(lines[1], "💡 切口：把电场当基础设施")
        self.assertEqual(lines[2], "🔗 https://example.org/bee")


if __name__ == "__main__":
    unittest.main()
