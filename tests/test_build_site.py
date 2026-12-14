"""Offline tests for site/build_site.py (stdlib only, no network)."""

from __future__ import annotations

import contextlib
import csv
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_site", ROOT / "site" / "build_site.py")
assert SPEC and SPEC.loader
build_site = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_site)


def sample_payload(day: str = "2026-12-13") -> dict:
    return {
        "report": {
            "status": "complete",
            "date": day,
            "generated_at": f"{day}T20:17:00Z",
            "report_version": 1,
        },
        "activity": {
            "issues_new": 1,
            "issue_comments_new": 2,
            "discussions_new": 3,
            "discussion_top_level_comments_new": 4,
            "discussion_replies_new": 5,
            "active_threads": 6,
            "active_accounts": 7,
        },
        "tasks": [
            {
                "declared_task_id": "L-demo-task",
                "new_threads": 1,
                "new_top_level_comments": 3,
                "new_replies": 2,
                "thread_urls": ["https://github.com/owner/repo/discussions/10"],
            }
        ],
        "high_activity_threads": [
            {
                "source": "discussion",
                "number": 10,
                "title": "Demo thread",
                "url": "https://github.com/owner/repo/discussions/10",
                "declared_task_id": "L-demo-task",
                "new_top_level_comments": 3,
                "new_replies": 2,
                "commenting_accounts": 4,
            }
        ],
        "ai": {
            "status": "partial",
            "model": "demo-model",
            "prompt_version": "v2",
            "eligible": 2,
            "reviewed": 1,
            "pending": 0,
            "failed": 1,
            "withheld_sensitive": 0,
            "coverage": 0.5,
            "items": [
                {
                    "source": "discussion",
                    "number": 10,
                    "url": "https://github.com/owner/repo/discussions/10",
                    "auxiliary_topic": "Demo topic",
                    "summary_zh": "**Summary** with $x^2$.",
                    "risk_flags": ["demo risk"],
                }
            ],
        },
        "queues": {
            "no_non_author_response_24h": [],
            "open_issue_age": {
                "total": 5,
                "0_7_days": 2,
                "8_30_days": 3,
                "31_90_days": 0,
                "over_90_days": 0,
            },
            "stale_open_issues": [],
        },
        "quality": {
            "pagination_complete": True,
            "source_coverage": {"issues": 1.0, "discussions": 1.0},
        },
    }


class BuildSiteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="build-site-test-"))
        self.reports = self.tmp / "reports"
        self.reports.mkdir()
        self.out = self.tmp / "out"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_build(self, data_days: int = 90) -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            return build_site.build(self.reports, self.out, data_days)

    def write_day(self, day: str, payload: dict | None = None) -> None:
        (self.reports / f"{day}.html").write_text("<!DOCTYPE html><html></html>", encoding="utf-8")
        (self.reports / f"{day}.md").write_text(f"# {day}\n", encoding="utf-8")
        if payload is not None:
            (self.reports / f"{day}.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )

    def test_escapes_untrusted_content_and_links(self) -> None:
        payload = sample_payload()
        payload["report"]["status"] = 'complete</span><script>alert(1)</script>'
        payload["tasks"][0]["declared_task_id"] = "X<script>alert(2)</script>"
        payload["tasks"][0]["thread_urls"] = ["javascript:alert(3)", "https://evil.example/x"]
        payload["high_activity_threads"][0]["title"] = "<img src=x onerror=alert(4)>"
        payload["high_activity_threads"][0]["url"] = "javascript:alert(5)"
        payload["ai"]["items"][0]["auxiliary_topic"] = "T<b>x</b>"
        payload["ai"]["items"][0]["summary_zh"] = "**hi** $x^2$ <script>alert(6)</script>"
        payload["ai"]["items"][0]["risk_flags"] = ["<b>r</b>"]
        self.write_day("2026-12-13", payload)

        self.assertEqual(self.run_build(), 0)
        index = (self.out / "index.html").read_text(encoding="utf-8")

        self.assertNotIn("<script", index)
        self.assertNotIn('href="javascript:', index)
        self.assertNotIn('href="https://evil.example', index)
        self.assertIn("&lt;img src=x onerror=alert(4)&gt;", index)
        self.assertIn("&lt;b&gt;r&lt;/b&gt;", index)
        self.assertIn('href="https://github.com/owner/repo/discussions/10"', index)
        self.assertTrue((self.out / "reports" / "2026-12-13.html").is_file())
        self.assertIn("reports/2026-12-13.html", index)

    def test_empty_reports_directory(self) -> None:
        self.assertEqual(self.run_build(), 0)
        index = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("暂无日报", index)
        self.assertTrue(index.startswith("<!DOCTYPE html>"))
        latest = (self.out / "latest.html").read_text(encoding="utf-8")
        self.assertIn("url=index.html", latest)

    def test_data_days_prunes_sidecars_but_keeps_html(self) -> None:
        self.write_day("2026-12-12", sample_payload("2026-12-12"))
        self.write_day("2026-12-13", sample_payload("2026-12-13"))

        self.assertEqual(self.run_build(data_days=1), 0)
        names = {p.name for p in (self.out / "reports").iterdir()}
        self.assertIn("2026-12-12.html", names)
        self.assertNotIn("2026-12-12.json", names)
        self.assertNotIn("2026-12-12.md", names)
        self.assertIn("2026-12-13.html", names)
        self.assertIn("2026-12-13.json", names)
        self.assertIn("2026-12-13.md", names)

        index = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("reports/2026-12-12.html", index)
        self.assertNotIn("reports/2026-12-12.json", index)
        self.assertIn("reports/2026-12-13.json", index)

    def test_csv_only_day_falls_back_to_daily_csv(self) -> None:
        with (self.reports / "daily.csv").open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "date",
                    "issues_new",
                    "issue_comments_new",
                    "discussions_new",
                    "discussion_top_level_comments_new",
                    "discussion_replies_new",
                    "comments_new",
                    "replies_new",
                    "active_threads",
                    "active_accounts",
                ]
            )
            writer.writerow(["2026-12-09", "10", "2", "35", "154", "67", "0", "0", "96", "58"])
        self.write_day("2026-12-09", payload=None)

        self.assertEqual(self.run_build(), 0)
        index = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("2026-12-09", index)
        self.assertIn("recorded", index)
        self.assertIn("reports/2026-12-09.html", index)
        self.assertNotIn("reports/2026-12-09.json", index)

    def test_times_are_rendered_in_beijing_time(self) -> None:
        payload = sample_payload("2026-12-13")
        payload["report"]["generated_at"] = "2026-12-13T20:17:00Z"
        self.write_day("2026-12-13", payload)

        self.assertEqual(self.run_build(), 0)
        index = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("2026-12-14 04:17", index)


if __name__ == "__main__":
    unittest.main()
