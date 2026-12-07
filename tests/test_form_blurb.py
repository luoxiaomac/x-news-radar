from __future__ import annotations

import json
import unittest

from tests.support import RadarTestCase, add_article

from radar.form_blurb import (
    FORM_BLURB_SYSTEM,
    MockFormBlurbClient,
    clip_form_blurb,
    fallback_form_blurb,
    form_option_label,
    form_option_value,
    generate_form_blurbs,
    parse_form_blurb_items,
    strip_meta_prefix,
    validate_form_blurb_item,
)
from radar.db import update_summary


class FormBlurbPromptTests(unittest.TestCase):
    def test_prompt_keeps_distinctive_facts_and_forbids_meta(self) -> None:
        text = FORM_BLURB_SYSTEM
        self.assertIn("区别性事实", text)
        self.assertIn("文章以…为例", text)
        self.assertIn("不是写作切口", text)
        self.assertIn("70", text)
        self.assertIn("不要使用 angle", text)
        self.assertIn("#864", text)

    def test_clip_and_strip_prefixes(self) -> None:
        self.assertEqual(clip_form_blurb("#848 电极一刺激，病人既听不懂也说不出。"), "电极一刺激，病人既听不懂也说不出。")
        self.assertEqual(clip_form_blurb("1. 先写谁再写动作"), "先写谁再写动作")
        long = "甲" * 80
        clipped = clip_form_blurb(long, 70)
        self.assertLessEqual(len(clipped), 70)
        self.assertTrue(clipped.endswith("…"))

    def test_strip_meta_prefix(self) -> None:
        raw = "文章以2026年9月加州拉文市电池储能设施起火、约500户疏散为例，说明电网级锂电池储能风险。"
        cleaned = strip_meta_prefix(raw)
        self.assertFalse(cleaned.startswith("文章以"))
        self.assertIn("电网级锂电池", cleaned)

    def test_fallback_uses_first_summary_sentence(self) -> None:
        summary = (
            "研究团队对患者植入电极。电刺激该区域会使受试者既听不懂也说不出。"
        )
        blurb = fallback_form_blurb(title="语言区", summary=summary)
        self.assertTrue(blurb.startswith("研究团队"))
        self.assertNotIn("电刺激", blurb)  # only first sentence

    def test_fallback_strips_article_yi_meta(self) -> None:
        summary = (
            "文章以加州储能站起火、约500户疏散为例，说明电网级锂电池热失控风险。"
        )
        blurb = fallback_form_blurb(title="储能", summary=summary)
        self.assertFalse(blurb.startswith("文章以"))
        self.assertIn("锂电池", blurb)

    def test_validate_and_parse(self) -> None:
        ok = validate_form_blurb_item(
            {
                "article_id": "848",
                "form_blurb": "  电极一刺激，病人既听不懂也说不出。  ",
            }
        )
        self.assertEqual(ok["article_id"], 848)
        self.assertEqual(ok["form_blurb"], "电极一刺激，病人既听不懂也说不出。")
        # legacy key
        legacy = validate_form_blurb_item(
            {"article_id": 1, "content_sentence": "靠墙深蹲平均降收缩压约10毫米汞柱。"}
        )
        self.assertEqual(legacy["form_blurb"], "靠墙深蹲平均降收缩压约10毫米汞柱。")
        self.assertIsNone(validate_form_blurb_item({"article_id": 1, "form_blurb": " "}))
        items = parse_form_blurb_items(
            {
                "items": [
                    {"article_id": 1, "form_blurb": "一句。"},
                    {"article_id": "x", "form_blurb": "坏"},
                ]
            }
        )
        self.assertEqual(len(items), 1)

    def test_form_option_display_rules(self) -> None:
        label = form_option_label("降收缩压冠军是靠墙深蹲")
        self.assertEqual(label, "降收缩压冠军是靠墙深蹲")
        self.assertNotIn("#", label)
        value = form_option_value(743, "降收缩压冠军是靠墙深蹲")
        self.assertTrue(value.startswith("#743 "))


class FormBlurbPipelineTests(RadarTestCase):
    def test_generate_form_blurbs_mock(self) -> None:
        aid = add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="靠墙深蹲降收缩压约10毫米汞柱，高于有氧",
            status="scored",
            ai_base_score=7.5,
            n=101,
        )
        update_summary(
            self.conn,
            aid,
            "等长运动平均降低收缩压约8.24毫米汞柱，其中靠墙深蹲单项平均降幅约10毫米汞柱，高于有氧运动。",
        )
        items = [
            {
                "article_id": aid,
                "title": "靠墙深蹲降收缩压约10毫米汞柱，高于有氧",
                "summary": "等长运动平均降低收缩压约8.24毫米汞柱，其中靠墙深蹲单项平均降幅约10毫米汞柱，高于有氧运动。",
                "angle": "不应出现在说明里的切口",
            }
        ]
        stats = generate_form_blurbs(self.conn, items, mock=True)
        self.assertEqual(stats["blurbed"], 1)
        self.assertIn("form_blurb", items[0])
        self.assertNotIn("不应出现", items[0]["form_blurb"])
        self.assertNotIn("#", items[0]["form_blurb"])
        # XML builder must not feed angle into the prompt payload path used by mock
        client = MockFormBlurbClient()
        raw = client.complete(
            FORM_BLURB_SYSTEM,
            '<article article_id="%d"><title>t</title><summary>摘要一句。</summary></article>'
            % aid,
        )
        payload = json.loads(raw)
        self.assertEqual(payload["items"][0]["article_id"], aid)

    def test_xml_omits_angle(self) -> None:
        from radar.form_blurb import _build_form_blurb_xml
        from radar.db import get_article

        aid = add_article(
            self.conn,
            source_id=self.core_ids[0],
            title="电极刺激后病人既听不懂也说不出",
            status="scored",
            ai_base_score=8.0,
            angle="写作切口不应进入表单说明",
            n=102,
        )
        update_summary(
            self.conn,
            aid,
            "电刺激韦尼克区子区域会使受试者无法理解语言或说出语无伦次的话。",
        )
        row = get_article(self.conn, aid)
        xml = _build_form_blurb_xml(
            [row],
            {
                aid: {
                    "summary": row["summary"],
                    "angle": "写作切口不应进入表单说明",
                }
            },
        )
        self.assertNotIn("写作切口不应进入表单说明", xml)
        self.assertNotIn("<angle>", xml)
        self.assertIn("<summary>", xml)
        self.assertIn("电刺激韦尼克区", xml)


if __name__ == "__main__":
    unittest.main()
