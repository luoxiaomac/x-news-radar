from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.support import RadarTestCase, add_article

import daily_report
import feedback as fb
import x_sync
from radar import ROOT
from radar.db import (
    apply_feedback,
    compute_engagement_score,
    feedback_stats,
    get_article,
    upsert_x_post,
)
from radar.ranker import preference_multiplier, select

UTC = timezone.utc


class MuteFeedbackAndDynamicRulesTests(RadarTestCase):
    def test_parse_mute_aliases_and_reason(self) -> None:
        self.assertEqual(
            fb.parse_command_with_reason("#108 别推 社会猎奇"),
            (108, "别推", "社会猎奇"),
        )
        self.assertEqual(
            fb.parse_command_with_reason("#108 屏蔽 纯情绪宣泄"),
            (108, "别推", "纯情绪宣泄"),
        )
        self.assertEqual(
            fb.parse_command_with_reason("108 不感兴趣"),
            (108, "别推", None),
        )
        self.assertEqual(
            fb.parse_command_with_reason("#108 MUTE 标题党"),
            (108, "别推", "标题党"),
        )
        # Backward-compatible 2-tuple helper still works.
        self.assertEqual(fb.parse_command("#108 别推 社会猎奇"), (108, "别推"))

    def test_mute_writes_reason_and_dynamic_rule_with_cap(self) -> None:
        taste = Path(self._tmp.name) / "taste.md"
        # Simulate an older taste.md WITHOUT RADAR_RULES markers to test auto-migration.
        old_taste = (ROOT / "taste.md").read_text(encoding="utf-8")
        old_taste = old_taste.replace(fb.RULE_START, "").replace(fb.RULE_END, "")
        taste.write_text(old_taste, encoding="utf-8")

        for i in range(10):
            aid = add_article(
                self.conn,
                source_id=self.explore_ids[0],
                title=f"Oddity story {i}",
                n=i + 1,
                status="pushed",
                ai_base_score=7.5,
            )
            art = apply_feedback(self.conn, aid, "muted", reason=f"猎奇原因{i}")
            self.assertEqual(art["feedback"], "muted")
            self.assertEqual(art["feedback_reason"], f"猎奇原因{i}")
            fb.apply_taste_roll(
                taste,
                "别推",
                art,
                15,
                reason=f"猎奇原因{i}",
                max_dynamic_rules=8,
            )

        rules = fb.read_dynamic_rules(taste.read_text(encoding="utf-8"))
        mute_rules = [r for r in rules if r.startswith("- [屏蔽]")]
        self.assertEqual(len(mute_rules), 8)
        self.assertIn("猎奇原因9", mute_rules[0])


class XSyncAndRankerFeedbackTests(RadarTestCase):
    def test_x_sync_upserts_and_marks_radar_article_used(self) -> None:
        aid = add_article(
            self.conn,
            source_id="simon_willison",
            title="Local LLM tooling",
            n=1,
            status="pushed",
            ai_base_score=8.2,
        )
        now = datetime.now(UTC).replace(microsecond=0).isoformat()
        posts = [
            {
                "post_id": "tw_1001",
                "url": "https://x.com/user/status/1001",
                "posted_at": now,
                "text": "拆解一个本地工具设计",
                "origin": "radar",
                "article_id": aid,
                "views": 12000,
                "likes": 150,
                "reposts": 35,
                "replies": 18,
                "bookmarks": 60,
            },
            {
                "post_id": "tw_1002",
                "url": "https://x.com/user/status/1002",
                "posted_at": now,
                "text": "独立开发踩坑复盘：为什么我砍掉了一半功能后留存翻倍",
                "origin": "organic",
                "article_id": None,
                "views": 25000,
                "likes": 320,
                "reposts": 80,
                "replies": 40,
                "bookmarks": None,
            },
        ]
        stats = x_sync.sync_posts_list(self.conn, posts)
        self.assertEqual(stats, {"upserted": 2, "radar": 1, "organic": 1, "marked_used": 1})
        self.assertEqual(get_article(self.conn, aid)["feedback"], "used")

        # Refresh engagement on tw_1001; should update score without re-counting marked_used.
        posts[0]["likes"] = 260
        stats2 = x_sync.sync_posts_list(self.conn, [posts[0]])
        self.assertEqual(stats2["upserted"], 1)
        self.assertEqual(stats2["marked_used"], 0)
        row = self.conn.execute(
            "SELECT likes, engagement_score FROM x_posts WHERE post_id = 'tw_1001'"
        ).fetchone()
        self.assertEqual(row["likes"], 260)
        self.assertGreater(row["engagement_score"], compute_engagement_score(views=12000, likes=150, reposts=35, replies=18, bookmarks=60))

    def test_ranker_boosts_x_hits_and_penalizes_muted(self) -> None:
        now = datetime.now(UTC)
        # simon_willison gets a radar X hit; quanta_magazine gets muted twice.
        hit_aid = add_article(
            self.conn,
            source_id="simon_willison",
            title="Past hit",
            n=1,
            status="pushed",
            ai_base_score=8.0,
            first_seen_at=(now - timedelta(days=2)).isoformat(),
        )
        upsert_x_post(
            self.conn,
            {
                "post_id": "tw_hit",
                "url": "https://x.com/u/status/hit",
                "posted_at": (now - timedelta(days=1)).isoformat(),
                "text": "爆款雷达解读",
                "origin": "radar",
                "article_id": hit_aid,
                "views": 30000,
                "likes": 400,
                "reposts": 90,
                "replies": 30,
                "bookmarks": 120,
            },
        )
        for i in range(3):
            mid = add_article(
                self.conn,
                source_id="quanta_magazine",
                title=f"Muted past {i}",
                n=10 + i,
                status="pushed",
                ai_base_score=8.0,
                first_seen_at=(now - timedelta(days=2)).isoformat(),
            )
            apply_feedback(self.conn, mid, "muted", reason="太抽象")

        stats = feedback_stats(self.conn, window_days=90)
        self.assertGreaterEqual(stats["by_source"]["simon_willison"]["x_hits"], 1)
        self.assertEqual(stats["by_source"]["quanta_magazine"]["muted"], 3)

        hit_mult = preference_multiplier(
            "simon_willison", "AI", stats, min_mult=0.80, max_mult=1.25
        )
        mute_mult = preference_multiplier(
            "quanta_magazine", "science", stats, min_mult=0.80, max_mult=1.25
        )
        self.assertGreater(hit_mult, 1.0)
        self.assertLessEqual(hit_mult, 1.25)
        self.assertLess(mute_mult, 1.0)
        self.assertGreaterEqual(mute_mult, 0.80)

        c_hit = add_article(
            self.conn,
            source_id="simon_willison",
            title="New AI candidate",
            n=50,
            status="scored",
            ai_base_score=8.0,
            first_seen_at=now.isoformat(),
        )
        c_mute = add_article(
            self.conn,
            source_id="quanta_magazine",
            title="New science candidate",
            n=51,
            status="scored",
            ai_base_score=8.0,
            first_seen_at=now.isoformat(),
        )
        selected = {c["article_id"]: c for c in select(self.conn, now=now)}
        self.assertGreater(selected[c_hit]["final_score"], selected[c_mute]["final_score"])


class DailyReportAndOrganicEvolutionTests(RadarTestCase):
    def test_daily_report_json_and_organic_taste_evolution_idempotent(self) -> None:
        now = datetime.now(UTC)
        taste = Path(self._tmp.name) / "taste.md"
        taste.write_text(
            (ROOT / "taste.md").read_text(encoding="utf-8"), encoding="utf-8"
        )

        # Create 5 pushed articles from one low-yield source with 2 muted -> triggers suggestion.
        for i in range(5):
            aid = add_article(
                self.conn,
                source_id="psypost",
                title=f"PsyPost {i}",
                n=100 + i,
                status="pushed",
                ai_base_score=7.0,
                first_seen_at=(now - timedelta(hours=3)).isoformat(),
            )
            self.conn.execute(
                "UPDATE articles SET pushed_at = ? WHERE article_id = ?",
                ((now - timedelta(hours=2)).isoformat(), aid),
            )
            if i < 2:
                apply_feedback(self.conn, aid, "muted", reason="样本太小")
        self.conn.commit()

        # Add a high-performing organic X post.
        upsert_x_post(
            self.conn,
            {
                "post_id": "tw_org_1",
                "url": "https://x.com/u/status/org1",
                "posted_at": (now - timedelta(hours=5)).isoformat(),
                "text": "复盘我做 Mac 输入法遇到的 3 个系统级坑，附真实 benchmark 数据",
                "origin": "organic",
                "article_id": None,
                "views": 18000,
                "likes": 220,
                "reposts": 55,
                "replies": 28,
                "bookmarks": 90,
            },
        )

        report1 = daily_report.build_daily_report(
            self.conn, days=1, mock_llm=True, taste_path=taste, now=now
        )
        self.assertEqual(report1["funnel"]["pushed"], 5)
        self.assertEqual(report1["funnel"]["muted"], 2)
        self.assertEqual(report1["x_posts_count"], 1)
        self.assertEqual(len(report1["taste_evolution"]["rules_added"]), 1)
        self.assertTrue(
            report1["taste_evolution"]["rules_added"][0].startswith("- [偏好]")
        )
        self.assertEqual(len(report1["source_suggestions"]), 1)
        self.assertEqual(report1["source_suggestions"][0]["source_id"], "psypost")

        # Second run must NOT re-evolve the already-evolved organic post.
        report2 = daily_report.build_daily_report(
            self.conn, days=1, mock_llm=True, taste_path=taste, now=now
        )
        self.assertEqual(report2["taste_evolution"]["evaluated_organic"], 0)
        self.assertEqual(report2["taste_evolution"]["rules_added"], [])

        # CLI --json outputs clean parseable JSON to stdout.
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = daily_report.main(
                [
                    "--json",
                    "--mock-llm",
                    "--db",
                    str(Path(self._tmp.name) / "radar.db"),
                    "--taste",
                    str(taste),
                ]
            )
        self.assertEqual(code, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["funnel"]["muted"], 2)


if __name__ == "__main__":
    unittest.main()
