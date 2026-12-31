import csv
import inspect
import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from unittest import mock

import goldbach_daily as g


DAY = "2026-12-08"
TZ = "Asia/Shanghai"
START = "2026-12-07T16:00:00Z"
END = "2026-12-08T16:00:00Z"


class BackendTestCase(unittest.TestCase):
    def setUp(self):
        self.db = g.Database(":memory:")
        self.repo = "owner/repo"

    def tearDown(self):
        self.db.close()

    def thread(
        self,
        node_id="I1",
        number=1,
        source="issue",
        title="ordinary title",
        created_at="2026-12-01T00:00:00Z",
        author="alice",
        state="open",
        closed_at=None,
        body="",
        updated_at=None,
        category="General",
    ):
        node = {
            "node_id": node_id,
            "number": number,
            "title": title,
            "body": body,
            "author": author,
            "created_at": created_at,
            "updated_at": updated_at,
            "state": state,
            "closed_at": closed_at,
            "url": f"https://example.invalid/{source}/{number}",
            "native_category": category if source == "discussion" else None,
            "issue_url": f"https://api.example.invalid/issues/{number}"
            if source == "issue"
            else None,
        }
        self.db.upsert_thread(self.repo, source, node, "test-run")
        return node

    def comment(
        self,
        node_id="IC1",
        thread_id="I1",
        source="issue",
        kind=None,
        created_at=START,
        author="bob",
        body="comment",
        updated_at=None,
        parent=None,
        issue_url=None,
    ):
        if kind is None:
            kind = "issue_comment" if source == "issue" else "discussion_comment"
        node = {
            "node_id": node_id,
            "thread_node_id": thread_id,
            "parent_node_id": parent,
            "kind": kind,
            "body": body,
            "author": author,
            "created_at": created_at,
            "updated_at": updated_at,
            "url": f"https://example.invalid/comments/{node_id}",
            "issue_url": issue_url,
        }
        self.db.upsert_comment(self.repo, source, node, "test-run")
        return node

    def build(self):
        return g.ReportBuilder(self.db, self.repo, DAY, TZ).build(
            datetime(2026, 12, 8, 16, 20, tzinfo=timezone.utc)
        )


class TestTimeAndActivity(BackendTestCase):
    def test_half_open_local_day_and_edits_do_not_create_activity(self):
        self.thread("I_START", 1, created_at=START)
        self.thread("I_END", 2, created_at=END)
        self.thread("I_OLD", 3, created_at="2026-12-01T00:00:00Z")
        self.comment(
            "C_BEFORE",
            "I_OLD",
            created_at="2026-12-07T15:59:59Z",
            updated_at="2026-12-08T01:00:00Z",
        )
        self.comment("C_START", "I_OLD", created_at=START)
        self.comment("C_END", "I_OLD", created_at=END)

        report = self.build()
        self.assertEqual(report["report"]["window_start_utc"], START)
        self.assertEqual(report["report"]["window_end_utc"], END)
        self.assertEqual(report["activity"]["issues_new"], 1)
        self.assertEqual(report["activity"]["issue_comments_new"], 1)
        self.assertEqual(report["activity"]["active_threads"], 2)
        self.assertEqual(report["activity"]["active_accounts"], 2)
        self.assertEqual(len(report["trend"]), 7)
        self.assertEqual(report["trend"][-1]["comments_new"], 1)

    def test_empty_day_has_all_contract_arrays_and_zero_trend(self):
        report = self.build()
        self.assertTrue(all(value == 0 for value in report["activity"].values()))
        self.assertEqual(len(report["trend"]), 7)
        self.assertTrue(all(row["comments_new"] == 0 for row in report["trend"]))
        for key in ("tasks", "high_activity_threads", "references"):
            self.assertEqual(report[key], [])
        self.assertEqual(report["queues"]["no_non_author_response_24h"], [])
        self.assertEqual(report["queues"]["stale_open_issues"], [])
        self.assertEqual(report["ai"]["items"], [])
        self.assertEqual(report["long_thread_digest"]["items"], [])

    def test_active_accounts_are_unique_across_node_kinds(self):
        self.thread("D1", 1, source="discussion", created_at=START, author="alice")
        self.comment("DC1", "D1", "discussion", author="alice")
        self.comment(
            "DR1",
            "D1",
            "discussion",
            kind="discussion_reply",
            parent="DC1",
            author="bob",
        )
        report = self.build()
        self.assertEqual(report["activity"]["active_accounts"], 2)
        self.assertEqual(report["activity"]["discussion_top_level_comments_new"], 1)
        self.assertEqual(report["activity"]["discussion_replies_new"], 1)


class TestTaskAttribution(BackendTestCase):
    def test_unique_multiple_none_and_malformed_buckets_and_mentions(self):
        self.thread(
            "D1",
            1,
            "discussion",
            "L-goldbach-demo-proof-001",
            START,
            body="see L-goldbach-demo-literature-003",
        )
        self.thread(
            "D2",
            2,
            "discussion",
            "L-goldbach-demo-proof-001 + L-goldbach-demo-lean-002",
            START,
        )
        self.thread("D3", 3, "discussion", "no task here", START)
        self.thread(
            "D4", 4, "discussion", "L-goldbach--bad is malformed", START
        )
        self.comment(
            "DC1",
            "D1",
            "discussion",
            body="also L-goldbach-demo-lean-002",
        )
        report = self.build()
        attribution = report["task_attribution"]
        self.assertEqual(attribution["unique_title_id"], 1)
        self.assertEqual(attribution["multiple_title_ids"], 1)
        self.assertEqual(attribution["no_title_id"], 1)
        self.assertEqual(attribution["malformed_title_id"], 1)
        self.assertEqual(len(report["tasks"]), 1)
        task = report["tasks"][0]
        self.assertEqual(task["declared_task_id"], "L-goldbach-demo-proof-001")
        self.assertEqual(
            task["mentioned_task_ids"],
            [
                "L-goldbach-demo-lean-002",
                "L-goldbach-demo-literature-003",
                "L-goldbach-demo-proof-001",
            ],
        )
        high = report["high_activity_threads"][0]
        self.assertEqual(high["declared_task_id"], "L-goldbach-demo-proof-001")
        self.assertIn("mentioned_task_ids", high)

    def test_real_repository_id_shapes_and_demo_id_are_valid(self):
        valid_ids = [
            "L-goldbach-cut-3167f7255ddb1f48586bf9f5",
            "L-goldbach-selberg-lambda-abs-sum-identity",
            "L-erdos-p287",
            "L-goldbach-demo-proof-001",
        ]
        for task_id in valid_ids:
            with self.subTest(task_id=task_id):
                self.assertEqual(g.title_task_ids(task_id), ([task_id], []))
                self.assertEqual(g.title_bucket(task_id), "unique_title_id")
        for malformed in ("L-goldbach--double", "L-Goldbach-Upper", "L-trailing-"):
            with self.subTest(malformed=malformed):
                self.assertEqual(g.title_bucket(malformed), "malformed_title_id")


class TestQueues(BackendTestCase):
    def test_no_non_author_response_for_24_hours(self):
        old = "2026-12-06T00:00:00Z"
        self.thread("I1", 1, created_at=old, author="alice")
        self.comment("IC1", "I1", created_at=old, author="alice")
        self.thread("I2", 2, created_at=old, author="alice")
        self.comment("IC2", "I2", created_at=old, author="bob")
        self.thread("I3", 3, created_at="2026-12-08T12:00:00Z", author="alice")
        self.thread("D1", 4, "discussion", created_at=old, author="alice")
        self.comment(
            "DR1",
            "D1",
            "discussion",
            kind="discussion_reply",
            parent="DC_UNKNOWN",
            created_at=old,
            author="alice",
        )

        queue = self.build()["queues"]["no_non_author_response_24h"]
        self.assertEqual({(x["source"], x["number"]) for x in queue}, {("issue", 1), ("discussion", 4)})

    def test_stale_issue_uses_created_content_not_updated_timestamp(self):
        self.thread(
            "I1",
            1,
            created_at="2026-08-01T00:00:00Z",
            updated_at=END,
        )
        self.comment(
            "IC1",
            "I1",
            created_at="2026-10-01T00:00:00Z",
            updated_at=END,
        )
        queues = self.build()["queues"]
        self.assertEqual(queues["open_issue_age"]["total"], 1)
        self.assertEqual(queues["open_issue_age"]["over_90_days"], 1)
        self.assertEqual(len(queues["stale_open_issues"]), 1)
        stale = queues["stale_open_issues"][0]
        self.assertEqual(stale["last_content_at"], "2026-10-01T00:00:00Z")
        self.assertGreaterEqual(stale["days_inactive"], 30)

    def test_queue_as_of_uses_latest_complete_collection_not_daily_end(self):
        self.thread("I_OLD", 1, created_at="2026-08-01T00:00:00Z", author="alice")
        self.thread("I_24H", 2, created_at="2026-12-07T18:00:00Z", author="alice")
        # This response is outside the activity day but visible to the queue.
        self.comment(
            "IC_AFTER_END",
            "I_OLD",
            created_at="2026-12-08T17:00:00Z",
            author="bob",
        )
        self.db.start_run(self.repo, "complete-run", "2026-12-08T17:30:00Z")
        self.db.finish_run("complete-run", "2026-12-08T18:00:00Z", [])
        # A later incomplete run must not replace the last complete as_of.
        self.db.start_run(self.repo, "incomplete-run", "2026-12-08T18:30:00Z")
        self.db.finish_run("incomplete-run", "2026-12-08T19:00:00Z", ["partial"])

        report = g.ReportBuilder(self.db, self.repo, DAY, TZ).build(
            datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)
        )
        queues = report["queues"]
        self.assertEqual(queues["as_of"], "2026-12-08T18:00:00Z")
        self.assertEqual(
            [item["number"] for item in queues["no_non_author_response_24h"]], [2]
        )
        self.assertEqual(queues["no_non_author_response_24h"][0]["age_hours"], 24.0)
        self.assertEqual(queues["open_issue_age"]["total"], 2)
        self.assertEqual(queues["stale_open_issues"], [])

    def test_closed_issue_is_not_current_open_queue(self):
        self.thread(
            "I1",
            1,
            created_at="2026-08-01T00:00:00Z",
            state="closed",
            closed_at="2026-12-01T00:00:00Z",
        )
        queues = self.build()["queues"]
        self.assertEqual(queues["open_issue_age"]["total"], 0)
        self.assertEqual(queues["stale_open_issues"], [])
        self.assertEqual(queues["no_non_author_response_24h"], [])


class FakeREST:
    def __init__(self, issues, comments):
        self.issues = issues
        self.comments = comments

    def rest_json(self, path, params):
        if path.endswith("/issues/comments"):
            return self.comments
        return self.issues


class TestCollection(BackendTestCase):
    def test_report_after_interruption_and_retry_within_one_second(self):
        client = mock.Mock(spec=g.GitHubClient)
        client.rest_json.return_value = []
        client.graphql.side_effect = FakeGraphQL().graphql
        collector = g.Collector(self.db, client)
        later = "2026-12-08T16:00:00.000001Z"
        with mock.patch.object(g, "utc_now", return_value=g.parse_rfc3339(END)) as clock:
            collector.collect(self.repo)
            clock.return_value = g.parse_rfc3339(later)
            with mock.patch.object(client, "rest_json", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    collector.collect(self.repo)

            report = g.create_report(self.db, self.repo, DAY, TZ)
            self.assertEqual(report["report"]["status"], "provisional")
            self.assertEqual(report["quality"]["source_coverage"], {"issues": 0.0, "discussions": 0.0})
            self.assertEqual(report["queues"]["as_of"], END)

            # The retry has the same start time as the interrupted collection.
            collector.collect(self.repo)
            report = g.create_report(self.db, self.repo, DAY, TZ)
            self.assertEqual(report["report"]["status"], "complete")
            self.assertEqual(report["queues"]["as_of"], later)

    def test_interrupted_run_does_not_inherit_previous_coverage(self):
        self.db.start_run(self.repo, "first", START)
        for source in ("issues", "discussions"):
            self.db.set_source_state(self.repo, source, "first", 1.0, True, None, START, END)
        self.db.finish_run("first", END, [])
        self.assertEqual(self.build()["report"]["status"], "complete")

        self.db.start_run(self.repo, "next", END)
        finished = "2026-12-08T16:10:00Z"
        self.db.set_source_state(self.repo, "issues", "next", 1.0, True, None, END, finished)
        report = self.build()
        self.assertEqual(report["report"]["status"], "provisional")
        self.assertFalse(report["quality"]["pagination_complete"])
        self.assertEqual(report["quality"]["source_coverage"], {"issues": 1.0, "discussions": 0.0})
        self.assertEqual(report["queues"]["as_of"], END)

        self.db.set_source_state(self.repo, "discussions", "next", 1.0, True, None, END, finished)
        self.assertEqual(self.build()["report"]["status"], "provisional")
        self.db.finish_run("next", finished, [])
        self.assertEqual(self.build()["report"]["status"], "complete")

    def test_rest_excludes_prs_and_pr_comments_by_issue_url(self):
        issue_url = "https://api.github.com/repos/owner/repo/issues/1"
        pr_url = "https://api.github.com/repos/owner/repo/issues/2"
        issues = [
            {
                "node_id": "I1",
                "number": 1,
                "title": "issue",
                "body": "",
                "user": {"login": "alice"},
                "created_at": START,
                "updated_at": START,
                "state": "open",
                "closed_at": None,
                "html_url": "https://github.com/owner/repo/issues/1",
                "url": issue_url,
            },
            {
                "node_id": "PR1",
                "number": 2,
                "title": "pull request",
                "body": "",
                "user": {"login": "bob"},
                "created_at": START,
                "updated_at": START,
                "state": "open",
                "closed_at": None,
                "html_url": "https://github.com/owner/repo/pull/2",
                "url": pr_url,
                "pull_request": {"url": "https://api.github.com/pulls/2"},
            },
        ]
        comments = [
            {
                "node_id": "IC1",
                "issue_url": issue_url,
                "body": "issue comment",
                "user": {"login": "bob"},
                "created_at": START,
                "updated_at": START,
                "html_url": "https://example.invalid/IC1",
            },
            {
                "node_id": "PRC1",
                "issue_url": pr_url,
                "body": "PR comment",
                "user": {"login": "bob"},
                "created_at": START,
                "updated_at": START,
                "html_url": "https://example.invalid/PRC1",
            },
        ]
        g.Collector(self.db, FakeREST(issues, comments)).collect_issues(self.repo, "run")
        threads = self.db.conn.execute("SELECT node_id FROM threads").fetchall()
        comments = self.db.conn.execute("SELECT node_id FROM comments").fetchall()
        self.assertEqual([row[0] for row in threads], ["I1"])
        self.assertEqual([row[0] for row in comments], ["IC1"])

    def test_graphql_discussions_comments_and_each_replies_have_independent_cursors(self):
        client = FakeGraphQL()
        collector = g.Collector(self.db, client)
        collector.collect_discussions(self.repo, "run")
        self.assertEqual(client.cursors["discussions"], [None, "D_PAGE"])
        self.assertEqual(client.cursors["comments"], [None, "C_PAGE"])
        self.assertEqual(client.cursors["replies:C1"], [None, "R_PAGE"])
        self.assertEqual(client.cursors["replies:C2"], [None])
        self.assertEqual(
            self.db.conn.execute("SELECT COUNT(*) FROM threads WHERE source='discussion'").fetchone()[0],
            1,
        )
        self.assertEqual(
            self.db.conn.execute("SELECT COUNT(*) FROM comments WHERE kind='discussion_comment'").fetchone()[0],
            2,
        )
        self.assertEqual(
            self.db.conn.execute("SELECT COUNT(*) FROM comments WHERE kind='discussion_reply'").fetchone()[0],
            3,
        )


class FakeGraphQL:
    def __init__(self):
        self.cursors = {
            "discussions": [],
            "comments": [],
            "replies:C1": [],
            "replies:C2": [],
        }

    @staticmethod
    def info(next_page=False, cursor=None):
        return {"hasNextPage": next_page, "endCursor": cursor}

    @staticmethod
    def comment(node_id):
        return {
            "id": node_id,
            "body": node_id,
            "author": {"login": "bob"},
            "createdAt": START,
            "updatedAt": START,
            "url": f"https://example.invalid/{node_id}",
        }

    def graphql(self, query, variables):
        cursor = variables.get("cursor")
        if query == g.DISCUSSIONS_QUERY:
            self.cursors["discussions"].append(cursor)
            if cursor is None:
                node = {
                    "id": "D1",
                    "number": 1,
                    "title": "discussion",
                    "body": "body",
                    "author": {"login": "alice"},
                    "createdAt": START,
                    "updatedAt": START,
                    "closed": False,
                    "closedAt": None,
                    "url": "https://example.invalid/D1",
                    "category": {"name": "General"},
                }
                connection = {"nodes": [node], "pageInfo": self.info(True, "D_PAGE")}
            else:
                connection = {"nodes": [], "pageInfo": self.info()}
            return {"repository": {"discussions": connection}}
        if query == g.DISCUSSION_COMMENTS_QUERY:
            self.cursors["comments"].append(cursor)
            nodes = [self.comment("C1")] if cursor is None else [self.comment("C2")]
            return {
                "node": {
                    "comments": {
                        "nodes": nodes,
                        "pageInfo": self.info(cursor is None, "C_PAGE" if cursor is None else None),
                    }
                }
            }
        if query == g.DISCUSSION_REPLIES_QUERY:
            parent = variables["id"]
            self.cursors[f"replies:{parent}"].append(cursor)
            if parent == "C1":
                nodes = [self.comment("R1")] if cursor is None else [self.comment("R2")]
                info = self.info(cursor is None, "R_PAGE" if cursor is None else None)
            else:
                nodes = [self.comment("R3")]
                info = self.info()
            return {"node": {"replies": {"nodes": nodes, "pageInfo": info}}}
        raise AssertionError("unexpected GraphQL query")


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = json.dumps(payload).encode("utf-8")
        self.status = status
        self.headers = {}

    def read(self):
        return self.payload

    def close(self):
        pass


class TestNetworkRetries(unittest.TestCase):
    def test_429_honors_retry_after_and_then_succeeds(self):
        calls = []
        sleeps = []

        def opener(request, timeout):
            calls.append(request.full_url)
            if len(calls) == 1:
                headers = Message()
                headers["Retry-After"] = "0"
                raise urllib.error.HTTPError(
                    request.full_url,
                    429,
                    "rate limited",
                    headers,
                    io.BytesIO(b'{"message":"rate limit"}'),
                )
            return FakeResponse({"ok": True})

        http = g.HttpClient(max_retries=1, opener=opener, sleeper=sleeps.append)
        self.assertEqual(http.request("GET", "https://example.invalid", {}), {"ok": True})
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [0.0])

    def test_graphql_non_rate_errors_are_explicit(self):
        class FakeHTTP:
            max_retries = 0

            def request(self, *args):
                return {"errors": [{"message": "bad field", "type": "VALIDATION"}]}

        client = g.GitHubClient(token="not-a-real-token", http=FakeHTTP())
        with self.assertRaisesRegex(g.CollectionError, "GraphQL errors: bad field"):
            client.graphql("query", {})


class FakeDeepSeek:
    def __init__(self):
        self.calls = 0
        self.texts = []
        self.prompts = []

    def complete(self, text, source_node_ids, max_tokens, prompt=None):
        self.calls += 1
        self.texts.append(text)
        self.prompts.append(prompt)
        return {
            "payload": {
                "auxiliary_topic": "辅助主题",
                "summary_zh": "仅用于辅助阅读的短摘要。",
                "risk_flags": [],
                "source_node_ids": list(source_node_ids[:1]),
            },
            "total_tokens": 10,
        }


def candidate(node_id, number, body="ordinary text"):
    return {
        "thread_node_id": node_id,
        "source": "discussion",
        "number": number,
        "url": f"https://example.invalid/{number}",
        "title": f"thread {number}",
        "content": [
            {
                "node_id": f"C{number}",
                "kind": "discussion_comment",
                "created_at": START,
                "body": body,
            }
        ],
    }


def nodes_candidate(bodies):
    item = candidate("D_MANY", 88)
    item["content"] = [
        {
            "node_id": f"C88_{index}",
            "kind": "discussion_comment",
            "created_at": START,
            "body": body,
        }
        for index, body in enumerate(bodies)
    ]
    return item


class ChunkFakeDeepSeek(FakeDeepSeek):
    def __init__(self, chunk_summary="chunk summary", fail_on_merge=False):
        super().__init__()
        self.chunk_summary = chunk_summary
        self.fail_on_merge = fail_on_merge

    @property
    def merge_calls(self):
        return sum(prompt == g.AI_MERGE_PROMPT for prompt in self.prompts)

    def complete(self, text, source_node_ids, max_tokens, prompt=None):
        self.calls += 1
        self.texts.append(text)
        self.prompts.append(prompt)
        if self.fail_on_merge and prompt == g.AI_MERGE_PROMPT:
            raise g.AIError("merge failed")
        return {
            "payload": {
                "auxiliary_topic": "merged topic" if prompt else "chunk topic",
                "summary_zh": "merged summary" if prompt else self.chunk_summary,
                "risk_flags": [],
                "source_node_ids": list(source_node_ids),
            },
            "total_tokens": 7,
        }


class TestAI(BackendTestCase):
    def test_daily_ai_budget_defaults_are_one_hundred_times_larger(self):
        processor = g.AIProcessor(self.db, self.repo, DAY)
        self.assertEqual(processor.token_budget, 2_000_000)
        self.assertEqual(processor.call_budget, 5_000)
        self.assertEqual(processor.max_output_tokens, 600)
        self.assertEqual(g.AI_INPUT_LIMIT, 600_000)
        self.assertEqual(processor.input_limit, 600_000)

        parameters = inspect.signature(g.create_report).parameters
        self.assertEqual(parameters["ai_token_budget"].default, 2_000_000)
        self.assertEqual(parameters["ai_call_budget"].default, 5_000)

        args = g.build_parser().parse_args(["daily", "--date", DAY])
        self.assertEqual(args.ai_token_budget, 2_000_000)
        self.assertEqual(args.ai_call_budget, 5_000)

    def test_prompt_v2_requires_markdown_latex_and_json_escaping(self):
        self.assertEqual(g.DEFAULT_PROMPT_VERSION, "v2")
        self.assertEqual(g.AIProcessor(self.db, self.repo, DAY).prompt_version, "v2")
        for prompt in (g.AI_REVIEW_PROMPT, g.AI_MERGE_PROMPT):
            for marker in (
                "Markdown",
                "LaTeX",
                "$...$",
                "$$...$$",
                "（行内）",
                "（独立）",
                "裸TeX",
                "JSON字符串中的反斜杠",
                "必须正确转义",
                "不要HTML",
                "不要为格式而格式",
                "source_node_ids",
                "不超过300字",
                "不判断数学成果",
            ):
                self.assertIn(marker, prompt)

    def test_current_390935_character_case_stays_in_one_model_call(self):
        item = candidate("D_CURRENT", 7367, "x" * 390_935)
        self.assertEqual(len(g.ai_candidate_chunks(item)), 1)
        fake = FakeDeepSeek()
        result = g.AIProcessor(
            self.db, self.repo, DAY, client=fake, token_budget=2_000_000
        ).process([item])
        self.assertEqual(result["reviewed"], 1)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(fake.prompts, [None])
        self.assertIn("x" * 390_935, fake.texts[0])
        self.assertLessEqual(len(fake.texts[0]), g.AI_INPUT_LIMIT)

    def test_sensitive_withheld_budget_pending_cache_and_coverage(self):
        fake = FakeDeepSeek()
        processor = g.AIProcessor(
            self.db,
            self.repo,
            DAY,
            client=fake,
            token_budget=100_000,
            call_budget=1,
            max_output_tokens=10,
        )
        candidates = [
            candidate("D1", 1),
            candidate("D2", 2, "api_key = sk-abcdefghijklmnopqrs"),
            candidate("D3", 3),
        ]
        first = processor.process(candidates)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(first["reviewed"], 1)
        self.assertEqual(first["pending"], 1)
        self.assertEqual(first["withheld_sensitive"], 1)
        self.assertEqual(first["eligible"], 2)
        self.assertEqual(first["coverage"], 0.5)
        self.assertEqual(first["reviewed"] + first["pending"] + first["failed"], first["eligible"])

        second = g.AIProcessor(
            self.db,
            self.repo,
            DAY,
            client=fake,
            token_budget=100_000,
            call_budget=10,
            max_output_tokens=10,
        ).process(candidates)
        self.assertEqual(fake.calls, 2, "reviewed exact-hash cache must avoid another call")
        self.assertEqual(second["reviewed"], 2)
        self.assertEqual(second["pending"], 0)
        self.assertEqual(second["withheld_sensitive"], 1)
        self.assertEqual(second["coverage"], 1.0)
        restored = g.AIProcessor(self.db, self.repo, DAY).restore(candidates)
        self.assertEqual(restored["status"], "cached")
        self.assertEqual(restored["reviewed"], 2)
        self.assertEqual(len(restored["items"]), 2)

    def test_over_limit_input_is_fully_reviewed_merged_and_cached(self):
        item = nodes_candidate(["x" * 400, "y" * 400, "z" * 400])
        expected_chunks = len(g.ai_candidate_chunks(item, 400))
        self.assertGreater(expected_chunks, 1)
        fake = ChunkFakeDeepSeek()
        result = g.AIProcessor(
            self.db,
            self.repo,
            DAY,
            client=fake,
            token_budget=100_000,
            call_budget=100,
            input_limit=400,
        ).process([item])
        self.assertEqual(result["reviewed"], 1)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["pending"], 0)
        self.assertGreaterEqual(fake.merge_calls, 1)
        self.assertEqual(fake.calls, expected_chunks + fake.merge_calls)
        self.assertEqual(
            set(result["items"][0]["source_node_ids"]),
            {"D_MANY", "C88_0", "C88_1", "C88_2"},
        )
        for text, prompt in zip(fake.texts, fake.prompts):
            self.assertLessEqual(len(text), 400)
            if prompt == g.AI_MERGE_PROMPT:
                self.assertNotIn("x" * 400, text)
        usage = self.db.conn.execute("SELECT calls,tokens FROM ai_usage").fetchone()
        self.assertEqual(usage["calls"], fake.calls)
        self.assertEqual(usage["tokens"], fake.calls * 7)

        cached_fake = ChunkFakeDeepSeek()
        cached = g.AIProcessor(
            self.db,
            self.repo,
            DAY,
            client=cached_fake,
            token_budget=100_000,
            input_limit=400,
        ).process([item])
        self.assertEqual(cached_fake.calls, 0)
        self.assertEqual(cached["reviewed"], 1)
        self.assertEqual(cached["items"], result["items"])

    def test_chunking_preserves_node_paragraph_and_character_coverage(self):
        item = nodes_candidate(
            ["short node", "first paragraph\n\nsecond paragraph\n\n" + "z" * 400, "tail"]
        )
        chunks = g.ai_candidate_chunks(item, 320)
        self.assertGreater(len(chunks), 1)
        original_ids = {item["thread_node_id"], *[n["node_id"] for n in item["content"]]}
        for node in item["content"]:
            reconstructed = "".join(
                segment["body"]
                for chunk in chunks
                for segment in chunk["segments"]
                if segment["node_id"] == node["node_id"]
            )
            self.assertEqual(reconstructed, node["body"])
        self.assertEqual(
            sum(
                segment["node_id"] == "C88_0"
                for chunk in chunks
                for segment in chunk["segments"]
            ),
            1,
            "a complete small node must not be split",
        )
        self.assertIn(
            "first paragraph\n\n",
            [segment["body"] for chunk in chunks for segment in chunk["segments"]],
        )
        for chunk in chunks:
            self.assertLessEqual(len(chunk["text"]), 320)
            self.assertIn("Title:", chunk["text"])
            self.assertIn("Thread node_id:", chunk["text"])
            self.assertIn("Chunk:", chunk["text"])
            self.assertIn("node_id=", chunk["text"])
            self.assertTrue(set(chunk["source_node_ids"]) <= original_ids)

        hard_split = candidate("D_HARD", 89, "q" * 900)
        hard_chunks = g.ai_candidate_chunks(hard_split, 300)
        self.assertGreater(len(hard_chunks), 2)
        self.assertEqual(
            "".join(
                segment["body"] for chunk in hard_chunks for segment in chunk["segments"]
            ),
            "q" * 900,
        )

    def test_merge_input_recurses_when_one_level_is_too_large(self):
        item = nodes_candidate(["a" * 1800, "b" * 1800, "c" * 1800, "d" * 1800])
        self.assertEqual(len(g.ai_candidate_chunks(item, 2_000)), 4)
        fake = ChunkFakeDeepSeek(chunk_summary="s" * 700)
        result = g.AIProcessor(
            self.db,
            self.repo,
            DAY,
            client=fake,
            token_budget=100_000,
            call_budget=100,
            input_limit=2_000,
        ).process([item])
        self.assertEqual(result["reviewed"], 1)
        self.assertEqual(fake.merge_calls, 3)
        self.assertEqual(fake.calls, 7)
        self.assertEqual(result["items"][0]["summary_zh"], "merged summary")

    def test_chunk_budget_exhaustion_marks_thread_pending_after_real_usage(self):
        fake = ChunkFakeDeepSeek()
        item = candidate("D_BUDGET", 90, "x" * 1_000)
        result = g.AIProcessor(
            self.db,
            self.repo,
            DAY,
            client=fake,
            token_budget=100_000,
            call_budget=1,
            input_limit=300,
        ).process([item])
        self.assertEqual(fake.calls, 1)
        self.assertEqual(result["pending"], 1)
        self.assertEqual(result["reviewed"], 0)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["items"], [])
        usage = self.db.conn.execute("SELECT calls,tokens FROM ai_usage").fetchone()
        self.assertEqual((usage["calls"], usage["tokens"]), (1, 7))
        row = self.db.conn.execute("SELECT status,error FROM ai_results").fetchone()
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["error"], "daily AI budget exhausted")

    def test_merge_failure_does_not_publish_successful_chunks_as_reviewed(self):
        fake = ChunkFakeDeepSeek(fail_on_merge=True)
        item = candidate("D_FAILED", 91, "x" * 1_000)
        result = g.AIProcessor(
            self.db,
            self.repo,
            DAY,
            client=fake,
            token_budget=100_000,
            call_budget=100,
            input_limit=300,
        ).process([item])
        self.assertGreater(fake.merge_calls, 0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["reviewed"], 0)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["items"], [])
        row = self.db.conn.execute("SELECT status,error FROM ai_results").fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["error"], "merge failed")

    def test_ai_hash_covers_edits_beyond_the_input_limit(self):
        prefix = "x" * (g.AI_INPUT_LIMIT + 100)
        before = candidate("D_HUGE", 99, prefix + "before")
        after = candidate("D_HUGE", 99, prefix + "after!")
        self.assertNotEqual(g.ai_content_hash(before), g.ai_content_hash(after))
        self.assertEqual(len(g.ai_candidate_text(before)), len(g.ai_candidate_text(after)))
        self.assertIn("[Content truncated]", g.ai_candidate_text(before, max_chars=100))

    def test_invalid_ai_shape_is_failed_not_reviewed(self):
        class BadAI(FakeDeepSeek):
            def complete(self, text, source_node_ids, max_tokens):
                result = super().complete(text, source_node_ids, max_tokens)
                result["payload"]["mathematical_result"] = "invented"
                return result

        result = g.AIProcessor(
            self.db, self.repo, DAY, client=BadAI(), token_budget=100_000
        ).process([candidate("D1", 1)])
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["reviewed"], 0)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["items"], [])
        usage = self.db.conn.execute("SELECT calls,tokens FROM ai_usage").fetchone()
        self.assertEqual(usage["calls"], 1)
        self.assertGreater(usage["tokens"], 0)


class TestRenderingAndIdempotence(BackendTestCase):
    def test_default_demo_builds_production_fixture_and_conserves_counts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            template = root / "template.html"
            template.write_text(
                '<script id="report-data" type="application/json">__REPORT_DATA_JSON__</script>',
                encoding="utf-8",
            )
            output = root / "out"
            command = ["demo", "--template", str(template), "--output", str(output)]
            with mock.patch.object(g, "DeepSeekClient", side_effect=AssertionError("no AI")), mock.patch.object(
                g, "GitHubClient", side_effect=AssertionError("no network")
            ):
                self.assertEqual(g.main(command), 0)
                sample_path = output / "report.sample.json"
                html_path = output / "daily-report.html"
                first_json = sample_path.read_bytes()
                first_html = html_path.read_bytes()
                report = json.loads(first_json)

                self.assertEqual(report["report"]["status"], "complete")
                self.assertEqual(report["report"]["title"], "Goldbach 社区活动日报")
                self.assertEqual(report["ai"]["status"], "cached")
                self.assertEqual(report["quality"]["source_coverage"], {"issues": 1.0, "discussions": 1.0})
                self.assertTrue(report["quality"]["pagination_complete"])
                self.assertEqual(report["quality"]["notes"], [])
                self.assertEqual(len(report["quality"]["source_content_hash"]), 64)
                self.assertEqual(report["queues"]["as_of"], g.FIXTURE_FINISHED)
                self.assertEqual(report["long_thread_digest"], {"items": []})
                self.assertEqual(len(report["trend"]), 7)
                self.assertTrue(report["references"])
                self.assertTrue(all("mentioned_task_ids" in task for task in report["tasks"]))

                encoded = json.dumps(report, ensure_ascii=False).lower()
                self.assertNotIn("demo", encoded)
                self.assertNotIn("example.invalid", encoded)
                self.assertNotIn("示例", report["report"]["title"])
                for item in report["ai"]["items"]:
                    self.assertNotIn("demo", json.dumps(item, ensure_ascii=False).lower())
                    self.assertNotIn("示例", item["summary_zh"])

                attribution = report["task_attribution"]
                self.assertEqual(
                    sum(
                        attribution[key]
                        for key in (
                            "unique_title_id",
                            "multiple_title_ids",
                            "no_title_id",
                            "malformed_title_id",
                        )
                    ),
                    report["activity"]["active_threads"],
                )
                age = report["queues"]["open_issue_age"]
                self.assertEqual(
                    sum(age[key] for key in ("0_7_days", "8_30_days", "31_90_days", "over_90_days")),
                    age["total"],
                )
                ai = report["ai"]
                self.assertEqual(ai["eligible"], ai["reviewed"] + ai["pending"] + ai["failed"])
                self.assertEqual(ai["coverage"], round(ai["reviewed"] / ai["eligible"], 4))
                self.assertEqual(len(ai["items"]), ai["reviewed"])
                self.assertEqual(
                    report["trend"][-1]["comments_new"],
                    report["activity"]["issue_comments_new"]
                    + report["activity"]["discussion_top_level_comments_new"],
                )

                markdown = (output / "daily-report.md").read_text(encoding="utf-8")
                self.assertNotIn("活动量不代表研究进展", markdown)
                self.assertTrue(markdown.endswith("\n"))
                self.assertFalse(markdown.endswith("\n\n"))
                self.assertEqual(len(markdown) - len(markdown.rstrip("\n")), 1)
                self.assertEqual(len((output / "daily.csv").read_text(encoding="utf-8").splitlines()), 8)
                self.assertNotIn(g.PLACEHOLDER, html_path.read_text(encoding="utf-8"))

                self.assertEqual(g.main(command), 0)
                self.assertEqual(sample_path.read_bytes(), first_json)
                self.assertEqual(html_path.read_bytes(), first_html)

    def test_offline_fixture_uses_persist_report_and_is_idempotent(self):
        g.populate_offline_fixture(self.db)
        with mock.patch.object(g, "DeepSeekClient", side_effect=AssertionError("no AI")), mock.patch.object(
            g, "persist_report", wraps=g.persist_report
        ) as persist:
            first = g.create_offline_fixture_report(self.db)
            second = g.create_offline_fixture_report(self.db)
        self.assertEqual(first, second)
        self.assertEqual(persist.call_count, 2)
        self.assertEqual(first["report"]["report_version"], 1)
        summaries = {item["number"]: item["summary_zh"] for item in first["ai"]["items"]}
        rich = summaries[900101]
        for marker in ("**归约要点**", "- 比较两条路线", "`endpoint`", r"$\frac{a}{b}$"):
            self.assertIn(marker, rich)
        self.assertIn("$$\n" + r"\sum_{i=1}^{n} i = \frac{n(n+1)}{2}" + "\n$$", rich)
        self.assertIn(r"\(a+b=c\)", summaries[900001])
        ai = first["ai"]
        self.assertEqual(ai["prompt_version"], "v2")
        self.assertEqual(
            (ai["eligible"], ai["reviewed"], ai["pending"], ai["failed"], ai["withheld_sensitive"]),
            (5, 2, 2, 1, 1),
        )
        self.assertEqual(first["activity"]["active_threads"], 6)
        self.assertEqual(
            self.db.conn.execute("SELECT COUNT(*) FROM report_revisions").fetchone()[0], 1
        )
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM ai_results").fetchone()[0], 6)
        self.assertEqual(
            self.db.conn.execute("SELECT COUNT(*) FROM collection_runs WHERE status='complete'").fetchone()[0],
            1,
        )
        self.assertEqual(
            self.db.conn.execute(
                "SELECT COUNT(*) FROM source_state WHERE pagination_complete=1 AND coverage=1.0"
            ).fetchone()[0],
            2,
        )

    def test_script_injection_is_escaped_and_placeholder_is_unique(self):
        report = {"value": "</script><script>alert('&')</script>\u2028\u2029"}
        with tempfile.TemporaryDirectory() as temporary:
            template = Path(temporary) / "template.html"
            template.write_text(
                '<script id="report-data" type="application/json">__REPORT_DATA_JSON__</script>',
                encoding="utf-8",
            )
            html = g.render_report_html(report, template)
            self.assertNotIn("</script><script>", html)
            self.assertNotIn("alert('&')", html)
            self.assertIn("\\u003c/script\\u003e", html)
            self.assertIn("\\u0026", html)
            self.assertIn("\\u2028", html)
            self.assertIn("\\u2029", html)
            template.write_text("__REPORT_DATA_JSON____REPORT_DATA_JSON__", encoding="utf-8")
            with self.assertRaisesRegex(g.AnalyticsError, "exactly one"):
                g.render_report_html(report, template)

    def test_atomic_output_demo_and_empty_report_files(self):
        self.thread("I1", 1, created_at=START)
        self.thread("I_PREVIOUS", 2, created_at="2026-12-07T00:00:00Z")
        report = g.create_report(
            self.db,
            self.repo,
            DAY,
            TZ,
            generated_at=datetime(2026, 12, 8, 16, 20, tzinfo=timezone.utc),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            template = root / "template.html"
            template.write_text(
                "<html><script id=\"report-data\" type=\"application/json\">__REPORT_DATA_JSON__</script></html>",
                encoding="utf-8",
            )
            with mock.patch.object(g.os, "replace", wraps=os.replace) as replace:
                paths = g.write_report_files(report, template, root / "out")
            self.assertEqual(replace.call_count, 4)
            self.assertTrue(all(path.exists() for path in paths))
            csv_text = (root / "out" / "daily.csv").read_text(encoding="utf-8")
            self.assertEqual(len(csv_text.splitlines()), 8)
            rows = {row["date"]: row for row in csv.DictReader(io.StringIO(csv_text))}
            self.assertEqual(rows["2026-12-07"]["issues_new"], "1")
            self.assertEqual(rows[DAY]["issues_new"], "1")
            self.assertFalse(list((root / "out").glob("*.tmp")))

            legacy = root / "legacy.json"
            legacy.write_text(
                json.dumps({"report": {"title": "Legacy render"}, "value": "</script>"}),
                encoding="utf-8",
            )
            legacy_output = root / "legacy-out"
            legacy_output.mkdir()
            contract = legacy_output / "report.sample.json"
            contract.write_text("do not overwrite", encoding="utf-8")
            with mock.patch.object(
                g, "populate_offline_fixture", side_effect=AssertionError("fixture must not run")
            ):
                self.assertEqual(
                    g.main(
                        [
                            "demo",
                            "--sample",
                            str(legacy),
                            "--template",
                            str(template),
                            "--output",
                            str(legacy_output),
                        ]
                    ),
                    0,
                )
            legacy_html = (legacy_output / "daily-report.html").read_text(encoding="utf-8")
            self.assertIn("Legacy render", legacy_html)
            self.assertIn("\\u003c/script\\u003e", legacy_html)
            self.assertEqual(contract.read_text(encoding="utf-8"), "do not overwrite")
            self.assertIn("\\u003c", g.safe_report_json({"x": "</script>"}))

    def test_late_body_revision_bumps_version_without_new_activity(self):
        self.thread("I1", 1, created_at="2026-12-01T00:00:00Z", body="before")
        first = g.create_report(
            self.db,
            self.repo,
            DAY,
            TZ,
            generated_at=datetime(2026, 12, 8, 16, 20, tzinfo=timezone.utc),
        )
        self.thread(
            "I1",
            1,
            created_at="2026-12-01T00:00:00Z",
            body="after",
            updated_at="2026-12-08T15:00:00Z",
        )
        second = g.create_report(
            self.db,
            self.repo,
            DAY,
            TZ,
            generated_at=datetime(2026, 12, 8, 16, 21, tzinfo=timezone.utc),
        )
        self.assertEqual(first["activity"], second["activity"])
        self.assertNotEqual(
            first["quality"]["source_content_hash"], second["quality"]["source_content_hash"]
        )
        self.assertEqual(second["report"]["report_version"], 2)
        self.assertEqual(second["report"]["supersedes"], 1)

    def test_node_upsert_and_report_revision_are_idempotent(self):
        self.thread("I1", 1, created_at=START)
        self.thread("I1", 1, created_at=START)
        self.comment("IC1", "I1")
        self.comment("IC1", "I1")
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM threads").fetchone()[0], 1)
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM comments").fetchone()[0], 1)

        first = g.create_report(
            self.db,
            self.repo,
            DAY,
            TZ,
            generated_at=datetime(2026, 12, 8, 16, 20, tzinfo=timezone.utc),
        )
        second = g.create_report(
            self.db,
            self.repo,
            DAY,
            TZ,
            generated_at=datetime(2026, 12, 8, 17, 20, tzinfo=timezone.utc),
        )
        self.assertEqual(first, second)
        self.assertEqual(first["queues"]["as_of"], "2026-12-08T16:20:00Z")
        self.assertEqual(second["report"]["report_version"], 1)
        self.assertEqual(
            self.db.conn.execute("SELECT COUNT(*) FROM report_revisions").fetchone()[0], 1
        )

        changed = json.loads(json.dumps(second))
        changed["activity"]["issues_new"] += 1
        revised = g.persist_report(self.db, changed)
        self.assertEqual(revised["report"]["report_version"], 2)
        self.assertEqual(revised["report"]["supersedes"], 1)


if __name__ == "__main__":
    unittest.main()
