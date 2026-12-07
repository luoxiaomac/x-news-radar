from __future__ import annotations

import json
import unittest

from tests.support import RadarTestCase, add_article

from radar.analyzer import (
    analyze_pending,
    extract_json_object,
    parse_items,
    validate_item,
)


class FakeClient:
    def __init__(self, payload: str):
        self.payload = payload

    def complete(self, system: str, user: str) -> str:
        del system, user
        return self.payload


class JsonFaultToleranceTests(RadarTestCase):
    def _pending(self, n: int = 2) -> list[int]:
        ids = []
        for i in range(n):
            ids.append(
                add_article(
                    self.conn,
                    source_id=self.core_ids[i % len(self.core_ids)],
                    title=f"Pending article {i}",
                    n=i + 1,
                )
            )
        return ids

    def test_extract_markdown_fence(self) -> None:
        payload = extract_json_object("```json\n{\"items\": []}\n```")
        self.assertEqual(payload, {"items": []})

    def test_extract_invalid_returns_none(self) -> None:
        self.assertIsNone(extract_json_object("not json at all"))
        self.assertIsNone(extract_json_object(""))
        self.assertIsNone(extract_json_object("[1,2,3]"))

    def test_missing_fields_rejected(self) -> None:
        self.assertIsNone(validate_item({"article_id": 1, "ai_base_score": 8}))
        self.assertIsNone(
            validate_item(
                {
                    "article_id": 1,
                    "ai_base_score": 8,
                    "dim_counterintuitive": 8,
                    "dim_mechanism": 8,
                    "dim_isomorphism": 8,
                    "dim_obscurity": 8,
                    "dim_story": 8,
                    "fact_certainty": "maybe",
                    "angle": "x",
                }
            )
        )

    def test_model_invented_url_is_ignored(self) -> None:
        item = validate_item(
            {
                "article_id": 9,
                "ai_base_score": 8.1,
                "dim_counterintuitive": 8,
                "dim_mechanism": 8,
                "dim_isomorphism": 8,
                "dim_obscurity": 8,
                "dim_story": 8,
                "fact_certainty": "high",
                "angle": "机制先于情绪",
                "original_url": "https://evil.example/fake",
                "url": "https://evil.example/also-fake",
            }
        )
        self.assertIsNotNone(item)
        self.assertNotIn("original_url", item)
        self.assertNotIn("url", item)

    def test_partial_batch_valid_items_scored(self) -> None:
        ids = self._pending(2)
        good = {
            "article_id": ids[0],
            "ai_base_score": 8.2,
            "dim_counterintuitive": 8,
            "dim_mechanism": 8,
            "dim_isomorphism": 7,
            "dim_obscurity": 7,
            "dim_story": 8,
            "fact_certainty": "high",
            "angle": "只保留机制",
            "semantic_duplicate": False,
        }
        raw = json.dumps({"items": [good, {"article_id": ids[1], "ai_base_score": 9}]})
        result = analyze_pending(self.conn, client=FakeClient(raw))
        self.assertEqual(result["scored"], 1)
        self.assertEqual(result["unchanged"], 1)
        rows = {
            row["article_id"]: row["status"]
            for row in self.conn.execute("SELECT article_id, status FROM articles")
        }
        self.assertEqual(rows[ids[0]], "scored")
        self.assertEqual(rows[ids[1]], "pending")

    def test_invalid_json_keeps_all_pending(self) -> None:
        ids = self._pending(2)
        result = analyze_pending(self.conn, client=FakeClient("<<<broken"))
        self.assertEqual(result["scored"], 0)
        self.assertEqual(result["unchanged"], 2)
        pending = list(
            self.conn.execute(
                "SELECT status FROM articles WHERE article_id IN (?,?)",
                tuple(ids),
            )
        )
        self.assertTrue(all(row["status"] == "pending" for row in pending))

    def test_completer_exception_fail_closed(self) -> None:
        class Boom:
            def complete(self, system: str, user: str) -> str:
                raise RuntimeError("network down")

        ids = self._pending(1)
        result = analyze_pending(self.conn, client=Boom())
        self.assertEqual(result["scored"], 0)
        status = self.conn.execute(
            "SELECT status FROM articles WHERE article_id = ?", (ids[0],)
        ).fetchone()
        self.assertEqual(status["status"], "pending")

    def test_parse_items_skips_garbage(self) -> None:
        parsed = parse_items(
            {
                "items": [
                    None,
                    "x",
                    {
                        "article_id": 3,
                        "ai_base_score": 7.7,
                        "dim_counterintuitive": 7,
                        "dim_mechanism": 7,
                        "dim_isomorphism": 7,
                        "dim_obscurity": 7,
                        "dim_story": 7,
                        "fact_certainty": "中",
                        "angle": "跨界同构",
                    },
                ]
            }
        )
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["fact_certainty"], "medium")


if __name__ == "__main__":
    unittest.main()
