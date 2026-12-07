from __future__ import annotations

import unittest
from unittest.mock import patch

from tests.support import RadarTestCase

from radar.db import mark_fetch_failure
from radar.fetcher import fetch_all


class FetcherDisableTests(RadarTestCase):
    def test_five_failures_disable_source(self) -> None:
        source_id = self.core_ids[0]
        for _ in range(4):
            mark_fetch_failure(self.conn, source_id, max_failures=5)
            row = self.conn.execute(
                "SELECT enabled, consecutive_failures FROM sources WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            self.assertEqual(row["enabled"], 1)
        mark_fetch_failure(self.conn, source_id, max_failures=5)
        row = self.conn.execute(
            "SELECT enabled, consecutive_failures, health_score FROM sources WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        self.assertEqual(row["enabled"], 0)
        self.assertEqual(row["consecutive_failures"], 5)
        self.assertEqual(row["health_score"], 0.0)

    def test_fetch_all_isolates_timeouts(self) -> None:
        n_enabled = self.conn.execute(
            "SELECT COUNT(*) AS n FROM sources WHERE enabled = 1"
        ).fetchone()["n"]
        n_fetchable = self.conn.execute(
            """
            SELECT COUNT(*) AS n FROM sources
            WHERE enabled = 1 AND IFNULL(source_type, '') != 'reddit'
            """
        ).fetchone()["n"]
        with patch("radar.fetcher.requests.get", side_effect=TimeoutError("10s")):
            stats = fetch_all(self.conn)
        self.assertEqual(stats["ok"], 0)
        self.assertEqual(stats["failures"], n_fetchable)
        enabled = self.conn.execute(
            "SELECT COUNT(*) AS n FROM sources WHERE enabled = 1"
        ).fetchone()["n"]
        self.assertEqual(enabled, n_enabled)  # one failure each, not yet 5


if __name__ == "__main__":
    unittest.main()
