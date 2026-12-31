#!/usr/bin/env python3
"""Goldbach community daily analytics (Python 3.11+, standard library only).

GitHub is read-only.  Collection deliberately performs a full reconciliation:
Discussion.updatedAt is not assumed to prove that nested replies were covered.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEMA_VERSION = "1.0"
DEFAULT_REPO = "CGandGameEngineLearner/goldbach-proofs"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_PROMPT_VERSION = "v2"
GITHUB_API = "https://api.github.com"
DEEPSEEK_API = "https://api.deepseek.com/chat/completions"
PLACEHOLDER = "__REPORT_DATA_JSON__"
UTC = timezone.utc


class AnalyticsError(RuntimeError):
    """Base class for actionable, user-facing failures."""


class CollectionError(AnalyticsError):
    """A source could not be collected completely."""


class AIError(AnalyticsError):
    """An AI request or its response failed validation."""


class AIBudgetExhausted(AIError):
    """The next chunk or merge request would exceed a daily budget."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def parse_rfc3339(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("RFC 3339 timestamp must be a string")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp lacks an offset: {value!r}")
    return parsed.astimezone(UTC)


def rfc3339(value: datetime | str) -> str:
    parsed = parse_rfc3339(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        raise ValueError("internal timestamps must be timezone-aware")
    parsed = parsed.astimezone(UTC)
    if parsed.microsecond:
        return parsed.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return parsed.isoformat(timespec="seconds").replace("+00:00", "Z")


def load_timezone(name: str):
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        # Some minimal Windows Python installations have no IANA database.  A
        # fixed-offset fallback is correct for modern Asia/Shanghai reports;
        # other zones fail explicitly rather than silently using the host zone.
        if name in {"Asia/Shanghai", "PRC"}:
            return timezone(timedelta(hours=8), name="Asia/Shanghai")
        if name.upper() in {"UTC", "ETC/UTC", "Z"}:
            return UTC
        raise AnalyticsError(
            f"timezone {name!r} is unavailable: install an OS IANA timezone database"
        )


def day_window(day: str, timezone_name: str) -> tuple[datetime, datetime]:
    local_day = date_type.fromisoformat(day)
    tz = load_timezone(timezone_name)
    start = datetime.combine(local_day, datetime.min.time(), tzinfo=tz).astimezone(UTC)
    end = datetime.combine(
        local_day + timedelta(days=1), datetime.min.time(), tzinfo=tz
    ).astimezone(UTC)
    return start, end


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    """Write UTF-8 without exposing a partially written destination."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def safe_report_json(report: Mapping[str, Any]) -> str:
    """JSON safe for an inline application/json script element."""
    encoded = json.dumps(
        report, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return (
        encoded.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_report_html(
    report: Mapping[str, Any], template_path: str | os.PathLike[str]
) -> str:
    template = Path(template_path).read_text(encoding="utf-8")
    count = template.count(PLACEHOLDER)
    if count != 1:
        raise AnalyticsError(
            f"template must contain exactly one {PLACEHOLDER}; found {count}"
        )
    return template.replace(PLACEHOLDER, safe_report_json(report))


# Declared IDs use lowercase alphanumeric segments after L-.  They may end in
# words, a hexadecimal digest, or forms such as p287; no numeric suffix or
# catalogue existence is assumed.  Association remains an unverified claim.
VALID_TASK_RE = re.compile(
    r"(?<![A-Za-z0-9-])(L-[a-z0-9]+(?:-[a-z0-9]+)*)(?![A-Za-z0-9-])"
)
TASK_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9-])L-[A-Za-z0-9-]*")
VALID_TASK_FULL_RE = re.compile(r"L-[a-z0-9]+(?:-[a-z0-9]+)*")
URL_RE = re.compile(r"https?://[^\s<>\"'{}\[\]]+")
SECRET_RES = [
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"(?i)\bauthorization\s*:\s*bearer\s+[A-Za-z0-9._~+/-]{12,}"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|secret|password|access[_-]?token)\s*[:=]\s*[\"']?[^\s\"']{12,}"
    ),
]


def title_task_ids(title: str) -> tuple[list[str], list[str]]:
    valid = sorted(set(VALID_TASK_RE.findall(title or "")))
    malformed = sorted(
        {
            match.group(0)
            for match in TASK_CANDIDATE_RE.finditer(title or "")
            if not VALID_TASK_FULL_RE.fullmatch(match.group(0))
        }
    )
    return valid, malformed


def title_bucket(title: str) -> str:
    valid, malformed = title_task_ids(title)
    if malformed:
        return "malformed_title_id"
    if len(valid) == 1:
        return "unique_title_id"
    if len(valid) > 1:
        return "multiple_title_ids"
    return "no_title_id"


def mentioned_task_ids(*texts: str) -> list[str]:
    found: set[str] = set()
    for text in texts:
        found.update(VALID_TASK_RE.findall(text or ""))
    return sorted(found)


def looks_sensitive(text: str) -> bool:
    return any(pattern.search(text) for pattern in SECRET_RES)


class Database:
    def __init__(self, path: str | os.PathLike[str]):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self._create_schema()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def _create_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS threads (
                repo TEXT NOT NULL,
                source TEXT NOT NULL CHECK(source IN ('issue','discussion')),
                node_id TEXT NOT NULL,
                number INTEGER NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL DEFAULT '',
                author TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT,
                state TEXT NOT NULL DEFAULT 'open',
                closed_at TEXT,
                url TEXT NOT NULL,
                native_category TEXT,
                issue_url TEXT,
                last_seen_run TEXT NOT NULL,
                PRIMARY KEY(repo, source, node_id),
                UNIQUE(repo, source, number)
            );
            CREATE TABLE IF NOT EXISTS comments (
                repo TEXT NOT NULL,
                source TEXT NOT NULL CHECK(source IN ('issue','discussion')),
                node_id TEXT NOT NULL,
                thread_node_id TEXT NOT NULL,
                parent_node_id TEXT,
                kind TEXT NOT NULL CHECK(kind IN
                    ('issue_comment','discussion_comment','discussion_reply')),
                body TEXT NOT NULL DEFAULT '',
                author TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT,
                url TEXT NOT NULL,
                issue_url TEXT,
                last_seen_run TEXT NOT NULL,
                PRIMARY KEY(repo, source, node_id)
            );
            CREATE INDEX IF NOT EXISTS comments_thread_idx
                ON comments(repo, thread_node_id, created_at);
            CREATE INDEX IF NOT EXISTS threads_issue_url_idx
                ON threads(repo, issue_url);
            CREATE TABLE IF NOT EXISTS checkpoints (
                repo TEXT NOT NULL,
                connection TEXT NOT NULL,
                cursor TEXT,
                run_id TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(repo, connection)
            );
            CREATE TABLE IF NOT EXISTS collection_runs (
                id TEXT PRIMARY KEY,
                repo TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL,
                errors_json TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS source_state (
                repo TEXT NOT NULL,
                source TEXT NOT NULL,
                run_id TEXT NOT NULL,
                coverage REAL NOT NULL,
                pagination_complete INTEGER NOT NULL,
                error TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                PRIMARY KEY(repo, source)
            );
            CREATE TABLE IF NOT EXISTS report_revisions (
                repo TEXT NOT NULL,
                day TEXT NOT NULL,
                version INTEGER NOT NULL,
                content_hash TEXT NOT NULL,
                report_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(repo, day, version)
            );
            CREATE TABLE IF NOT EXISTS ai_results (
                repo TEXT NOT NULL,
                day TEXT NOT NULL,
                thread_node_id TEXT NOT NULL,
                model TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT,
                error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(repo, day, thread_node_id, model,
                             prompt_version, content_hash)
            );
            CREATE TABLE IF NOT EXISTS ai_usage (
                repo TEXT NOT NULL,
                day TEXT NOT NULL,
                model TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                calls INTEGER NOT NULL DEFAULT 0,
                tokens INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(repo, day, model, prompt_version)
            );
            """
        )
        self.conn.commit()

    def upsert_thread(self, repo: str, source: str, node: Mapping[str, Any], run: str) -> None:
        self.conn.execute(
            """
            INSERT INTO threads(repo,source,node_id,number,title,body,author,
                created_at,updated_at,state,closed_at,url,native_category,issue_url,last_seen_run)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(repo,source,node_id) DO UPDATE SET
                number=excluded.number,title=excluded.title,body=excluded.body,
                author=excluded.author,created_at=excluded.created_at,
                updated_at=excluded.updated_at,state=excluded.state,
                closed_at=excluded.closed_at,url=excluded.url,
                native_category=excluded.native_category,issue_url=excluded.issue_url,
                last_seen_run=excluded.last_seen_run
            """,
            (
                repo,
                source,
                node["node_id"],
                int(node["number"]),
                node.get("title") or "",
                node.get("body") or "",
                node.get("author"),
                rfc3339(node["created_at"]),
                rfc3339(node["updated_at"]) if node.get("updated_at") else None,
                node.get("state") or "open",
                rfc3339(node["closed_at"]) if node.get("closed_at") else None,
                node.get("url") or "",
                node.get("native_category"),
                node.get("issue_url"),
                run,
            ),
        )
        self.conn.commit()

    def upsert_comment(self, repo: str, source: str, node: Mapping[str, Any], run: str) -> None:
        self.conn.execute(
            """
            INSERT INTO comments(repo,source,node_id,thread_node_id,parent_node_id,
                kind,body,author,created_at,updated_at,url,issue_url,last_seen_run)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(repo,source,node_id) DO UPDATE SET
                thread_node_id=excluded.thread_node_id,parent_node_id=excluded.parent_node_id,
                kind=excluded.kind,body=excluded.body,author=excluded.author,
                created_at=excluded.created_at,updated_at=excluded.updated_at,
                url=excluded.url,issue_url=excluded.issue_url,last_seen_run=excluded.last_seen_run
            """,
            (
                repo,
                source,
                node["node_id"],
                node["thread_node_id"],
                node.get("parent_node_id"),
                node["kind"],
                node.get("body") or "",
                node.get("author"),
                rfc3339(node["created_at"]),
                rfc3339(node["updated_at"]) if node.get("updated_at") else None,
                node.get("url") or "",
                node.get("issue_url"),
                run,
            ),
        )
        self.conn.commit()

    def checkpoint(self, repo: str, connection: str) -> tuple[str | None, str] | None:
        row = self.conn.execute(
            "SELECT cursor,run_id FROM checkpoints WHERE repo=? AND connection=?",
            (repo, connection),
        ).fetchone()
        return (row["cursor"], row["run_id"]) if row else None

    def save_checkpoint(
        self, repo: str, connection: str, cursor: str | None, run: str
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO checkpoints(repo,connection,cursor,run_id,updated_at)
            VALUES(?,?,?,?,?)
            ON CONFLICT(repo,connection) DO UPDATE SET
                cursor=excluded.cursor,run_id=excluded.run_id,updated_at=excluded.updated_at
            """,
            (repo, connection, cursor, run, rfc3339(utc_now())),
        )
        self.conn.commit()

    def clear_checkpoint(self, repo: str, connection: str) -> None:
        self.conn.execute(
            "DELETE FROM checkpoints WHERE repo=? AND connection=?", (repo, connection)
        )
        self.conn.commit()

    def checkpoint_run(self, repo: str, prefixes: Sequence[str]) -> str | None:
        clauses = " OR ".join("connection LIKE ?" for _ in prefixes)
        if not clauses:
            return None
        row = self.conn.execute(
            f"SELECT run_id FROM checkpoints WHERE repo=? AND ({clauses}) LIMIT 1",
            (repo, *[f"{prefix}%" for prefix in prefixes]),
        ).fetchone()
        return row["run_id"] if row else None

    def start_run(self, repo: str, run: str, started: str) -> None:
        self.conn.execute(
            "INSERT INTO collection_runs(id,repo,started_at,status) VALUES(?,?,?,?)",
            (run, repo, started, "running"),
        )
        self.conn.commit()

    def finish_run(self, run: str, finished: str, errors: Sequence[str]) -> None:
        self.conn.execute(
            "UPDATE collection_runs SET finished_at=?,status=?,errors_json=? WHERE id=?",
            (finished, "complete" if not errors else "incomplete", json.dumps(errors), run),
        )
        self.conn.commit()

    def set_source_state(
        self,
        repo: str,
        source: str,
        run: str,
        coverage: float,
        pagination_complete: bool,
        error: str | None,
        started: str,
        finished: str,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO source_state(repo,source,run_id,coverage,pagination_complete,
                error,started_at,finished_at) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(repo,source) DO UPDATE SET run_id=excluded.run_id,
                coverage=excluded.coverage,pagination_complete=excluded.pagination_complete,
                error=excluded.error,started_at=excluded.started_at,finished_at=excluded.finished_at
            """,
            (repo, source, run, coverage, int(pagination_complete), error, started, finished),
        )
        self.conn.commit()

    def latest_run(self, repo: str) -> sqlite3.Row | None:
        # UTC timestamps omit zero microseconds. Strip the trailing Z so whole
        # seconds sort before their fractions, then break ties by insertion order.
        return self.conn.execute(
            """SELECT * FROM collection_runs WHERE repo=?
               ORDER BY rtrim(started_at, 'Z') DESC, rowid DESC LIMIT 1""",
            (repo,),
        ).fetchone()

    def latest_complete_run(self, repo: str) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT * FROM collection_runs
               WHERE repo=? AND status='complete' AND finished_at IS NOT NULL
               ORDER BY rtrim(finished_at, 'Z') DESC, rtrim(started_at, 'Z') DESC,
                        rowid DESC LIMIT 1""",
            (repo,),
        ).fetchone()

    def resolve_repo(self) -> str:
        rows = self.conn.execute("SELECT DISTINCT repo FROM threads ORDER BY repo").fetchall()
        if len(rows) == 1:
            return rows[0]["repo"]
        if not rows:
            raise AnalyticsError("database has no repository data; run backfill or daily first")
        raise AnalyticsError("database contains multiple repositories; pass --repo")


@dataclass
class CollectionResult:
    run_id: str
    started_at: str
    finished_at: str
    errors: list[str]

    @property
    def complete(self) -> bool:
        return not self.errors


class HttpClient:
    """Small retrying HTTP transport; every request remains read-only in practice."""

    def __init__(
        self,
        timeout: float = 30.0,
        max_retries: int = 4,
        opener: Callable[..., Any] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.timeout = timeout
        self.max_retries = max_retries
        self.opener = opener or urllib.request.urlopen
        self.sleeper = sleeper

    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any] | None = None,
    ) -> Any:
        body = (
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
            if payload is not None
            else None
        )
        last_error = ""
        for attempt in range(self.max_retries + 1):
            request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
            try:
                response = self.opener(request, timeout=self.timeout)
                try:
                    raw = response.read()
                    status = int(getattr(response, "status", 200))
                    response_headers = getattr(response, "headers", {})
                finally:
                    close = getattr(response, "close", None)
                    if close:
                        close()
                if status < 200 or status >= 300:
                    raise CollectionError(f"HTTP {status} from {url}: {raw[:500]!r}")
                return json.loads(raw.decode("utf-8")) if raw else None
            except urllib.error.HTTPError as exc:
                raw = exc.read() if hasattr(exc, "read") else b""
                detail = raw.decode("utf-8", "replace")[:500]
                last_error = f"HTTP {exc.code} from {url}: {detail}"
                retryable = exc.code == 429 or exc.code >= 500
                if exc.code == 403:
                    remaining = exc.headers.get("X-RateLimit-Remaining")
                    retryable = (
                        remaining == "0"
                        or "rate limit" in detail.lower()
                        or "retry-after" in {k.lower() for k in exc.headers.keys()}
                    )
                if not retryable:
                    raise CollectionError(last_error) from exc
                if attempt >= self.max_retries:
                    break
                self.sleeper(self._retry_delay(exc.headers, attempt))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"network error from {url}: {exc}"
                if attempt >= self.max_retries:
                    break
                self.sleeper(min(30.0, 2.0**attempt))
        raise CollectionError(
            f"{last_error}; exhausted {self.max_retries + 1} attempts (rate limit/network)"
        )

    @staticmethod
    def _retry_delay(headers: Mapping[str, str], attempt: int) -> float:
        retry_after = headers.get("Retry-After") if headers else None
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                try:
                    return max(0.0, (parsedate_to_datetime(retry_after) - utc_now()).total_seconds())
                except (TypeError, ValueError):
                    pass
        reset = headers.get("X-RateLimit-Reset") if headers else None
        if reset:
            try:
                return max(0.0, float(reset) - time.time())
            except ValueError:
                pass
        return min(30.0, 2.0**attempt)


class GitHubClient:
    # Offline tests use protocol fakes, not production GitHub.  Current live
    # schema/rate-limit behaviour and pagination during concurrent repository
    # changes still require a separately authorised small read-only smoke test;
    # offset/cursor pagination is not a point-in-time repository snapshot.
    def __init__(self, token: str | None = None, http: HttpClient | None = None):
        self.token = token if token is not None else os.environ.get("GITHUB_TOKEN")
        self.http = http or HttpClient()

    def rest_json(self, path: str, params: Mapping[str, Any]) -> Any:
        url = f"{GITHUB_API}{path}?{urllib.parse.urlencode(params)}"
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "goldbach-community-analytics/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return self.http.request("GET", url, headers)

    def graphql(self, query: str, variables: Mapping[str, Any]) -> Any:
        if not self.token:
            raise CollectionError("GitHub GraphQL requires GITHUB_TOKEN")
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "User-Agent": "goldbach-community-analytics/1.0",
            "Content-Type": "application/json",
        }
        for attempt in range(self.http.max_retries + 1):
            result = self.http.request(
                "POST", f"{GITHUB_API}/graphql", headers, {"query": query, "variables": variables}
            )
            errors = result.get("errors") if isinstance(result, dict) else None
            if not errors:
                if not isinstance(result, dict) or not isinstance(result.get("data"), dict):
                    raise CollectionError("GraphQL response has no data object")
                return result["data"]
            messages = [str(item.get("message", item)) for item in errors]
            rate_limited = any("rate limit" in message.lower() for message in messages) or any(
                str(item.get("type", "")).upper() in {"RATE_LIMIT", "RATE_LIMITED"}
                for item in errors
            )
            if not rate_limited or attempt >= self.http.max_retries:
                raise CollectionError("GraphQL errors: " + "; ".join(messages))
            self.http.sleeper(min(30.0, 2.0**attempt))
        raise CollectionError("GraphQL rate limit retries exhausted")


DISCUSSIONS_QUERY = """
query($owner:String!,$name:String!,$cursor:String) {
  repository(owner:$owner,name:$name) {
    discussions(first:100,after:$cursor,orderBy:{field:CREATED_AT,direction:ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes { id number title body author { login } createdAt updatedAt
              closed closedAt url category { name } }
    }
  }
}
"""
DISCUSSION_COMMENTS_QUERY = """
query($id:ID!,$cursor:String) {
  node(id:$id) { ... on Discussion {
    comments(first:100,after:$cursor) {
      pageInfo { hasNextPage endCursor }
      nodes { id body author { login } createdAt updatedAt url }
    }
  } }
}
"""
DISCUSSION_REPLIES_QUERY = """
query($id:ID!,$cursor:String) {
  node(id:$id) { ... on DiscussionComment {
    replies(first:100,after:$cursor) {
      pageInfo { hasNextPage endCursor }
      nodes { id body author { login } createdAt updatedAt url }
    }
  } }
}
"""


def _page(connection: Any, label: str) -> tuple[list[Mapping[str, Any]], Mapping[str, Any]]:
    if not isinstance(connection, dict) or not isinstance(connection.get("pageInfo"), dict):
        raise CollectionError(f"GraphQL {label} connection is missing or malformed")
    nodes = connection.get("nodes") or []
    if not isinstance(nodes, list):
        raise CollectionError(f"GraphQL {label} nodes is not a list")
    return [node for node in nodes if node], connection["pageInfo"]


class Collector:
    def __init__(self, db: Database, client: GitHubClient):
        self.db = db
        self.client = client

    def collect(self, repo: str) -> CollectionResult:
        started = rfc3339(utc_now())
        run = uuid.uuid4().hex
        self.db.start_run(repo, run, started)
        errors: list[str] = []
        for source, method, prefixes in (
            ("issues", self.collect_issues, ("rest:issues", "rest:issue_comments")),
            (
                "discussions",
                self.collect_discussions,
                ("graphql:discussions", "graphql:discussion_comments", "graphql:discussion_replies"),
            ),
        ):
            source_run = self.db.checkpoint_run(repo, prefixes) or run
            try:
                method(repo, source_run)
                self.db.set_source_state(
                    repo, source, run, 1.0, True, None, started, rfc3339(utc_now())
                )
            except (CollectionError, KeyError, TypeError, ValueError) as exc:
                message = f"{source}: {exc}"
                errors.append(message)
                self.db.set_source_state(
                    repo, source, run, 0.0, False, message, started, rfc3339(utc_now())
                )
        finished = rfc3339(utc_now())
        self.db.finish_run(run, finished, errors)
        return CollectionResult(run, started, finished, errors)

    def collect_issues(self, repo: str, run: str) -> None:
        connection = "rest:issues"
        saved = self.db.checkpoint(repo, connection)
        page = int(saved[0]) if saved and saved[0] else 1
        while True:
            payload = self.client.rest_json(
                f"/repos/{repo}/issues", {"state": "all", "per_page": 100, "page": page}
            )
            if not isinstance(payload, list):
                raise CollectionError("REST Issues response is not a list")
            for item in payload:
                if "pull_request" in item:
                    continue
                self.db.upsert_thread(repo, "issue", self._issue(item), run)
            next_page = str(page + 1)
            self.db.save_checkpoint(repo, connection, next_page, run)
            if len(payload) < 100:
                break
            page += 1
        self.db.clear_checkpoint(repo, connection)

        connection = "rest:issue_comments"
        saved = self.db.checkpoint(repo, connection)
        page = int(saved[0]) if saved and saved[0] else 1
        while True:
            payload = self.client.rest_json(
                f"/repos/{repo}/issues/comments", {"per_page": 100, "page": page}
            )
            if not isinstance(payload, list):
                raise CollectionError("REST Issue comments response is not a list")
            for item in payload:
                issue_url = item.get("issue_url") or ""
                parent = self.db.conn.execute(
                    "SELECT node_id FROM threads WHERE repo=? AND source='issue' AND issue_url=?",
                    (repo, issue_url),
                ).fetchone()
                # This second filter is essential: /issues/comments also returns PR comments.
                if not parent:
                    continue
                self.db.upsert_comment(
                    repo,
                    "issue",
                    {
                        "node_id": item["node_id"],
                        "thread_node_id": parent["node_id"],
                        "parent_node_id": None,
                        "kind": "issue_comment",
                        "body": item.get("body"),
                        "author": (item.get("user") or {}).get("login"),
                        "created_at": item["created_at"],
                        "updated_at": item.get("updated_at"),
                        "url": item.get("html_url") or "",
                        "issue_url": issue_url,
                    },
                    run,
                )
            next_page = str(page + 1)
            self.db.save_checkpoint(repo, connection, next_page, run)
            if len(payload) < 100:
                break
            page += 1
        self.db.clear_checkpoint(repo, connection)
        # A completed full pass reconciles deletions as well as edits.  Partial
        # passes never purge and leave resumable page checkpoints instead.
        self.db.conn.execute(
            "DELETE FROM comments WHERE repo=? AND source='issue' AND last_seen_run<>?", (repo, run)
        )
        self.db.conn.execute(
            "DELETE FROM threads WHERE repo=? AND source='issue' AND last_seen_run<>?", (repo, run)
        )
        self.db.conn.commit()

    @staticmethod
    def _issue(item: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "node_id": item["node_id"],
            "number": item["number"],
            "title": item.get("title"),
            "body": item.get("body"),
            "author": (item.get("user") or {}).get("login"),
            "created_at": item["created_at"],
            "updated_at": item.get("updated_at"),
            "state": item.get("state") or "open",
            "closed_at": item.get("closed_at"),
            "url": item.get("html_url") or "",
            "native_category": None,
            "issue_url": item.get("url") or "",
        }

    def collect_discussions(self, repo: str, run: str) -> None:
        try:
            owner, name = repo.split("/", 1)
        except ValueError as exc:
            raise CollectionError("repository must have owner/name form") from exc
        connection = "graphql:discussions"
        saved = self.db.checkpoint(repo, connection)
        cursor = saved[0] if saved else None
        while True:
            data = self.client.graphql(
                DISCUSSIONS_QUERY, {"owner": owner, "name": name, "cursor": cursor}
            )
            repository = data.get("repository")
            if not repository:
                raise CollectionError("GraphQL repository/discussions not found")
            nodes, info = _page(repository.get("discussions"), "discussions")
            for item in nodes:
                self.db.upsert_thread(
                    repo,
                    "discussion",
                    {
                        "node_id": item["id"],
                        "number": item["number"],
                        "title": item.get("title"),
                        "body": item.get("body"),
                        "author": (item.get("author") or {}).get("login"),
                        "created_at": item["createdAt"],
                        "updated_at": item.get("updatedAt"),
                        "state": "closed" if item.get("closed") else "open",
                        "closed_at": item.get("closedAt"),
                        "url": item.get("url") or "",
                        "native_category": (item.get("category") or {}).get("name"),
                    },
                    run,
                )
            cursor = info.get("endCursor")
            self.db.save_checkpoint(repo, connection, cursor, run)
            if not info.get("hasNextPage"):
                break
            if not cursor:
                raise CollectionError("GraphQL discussions hasNextPage without endCursor")
        self.db.clear_checkpoint(repo, connection)

        discussions = self.db.conn.execute(
            "SELECT * FROM threads WHERE repo=? AND source='discussion' ORDER BY number", (repo,)
        ).fetchall()
        for thread in discussions:
            self._discussion_comments(repo, thread["node_id"], run)
        self.db.conn.execute(
            "DELETE FROM comments WHERE repo=? AND source='discussion' AND last_seen_run<>?",
            (repo, run),
        )
        self.db.conn.execute(
            "DELETE FROM threads WHERE repo=? AND source='discussion' AND last_seen_run<>?",
            (repo, run),
        )
        self.db.conn.commit()

    def _discussion_comments(self, repo: str, thread_id: str, run: str) -> None:
        connection = f"graphql:discussion_comments:{thread_id}"
        saved = self.db.checkpoint(repo, connection)
        cursor = saved[0] if saved else None
        while True:
            data = self.client.graphql(
                DISCUSSION_COMMENTS_QUERY, {"id": thread_id, "cursor": cursor}
            )
            node = data.get("node")
            if node is None:
                break
            nodes, info = _page(node.get("comments"), f"comments for {thread_id}")
            for item in nodes:
                self.db.upsert_comment(
                    repo,
                    "discussion",
                    self._discussion_comment(item, thread_id, None, "discussion_comment"),
                    run,
                )
            cursor = info.get("endCursor")
            self.db.save_checkpoint(repo, connection, cursor, run)
            if not info.get("hasNextPage"):
                break
            if not cursor:
                raise CollectionError("GraphQL comments hasNextPage without endCursor")
        self.db.clear_checkpoint(repo, connection)

        parents = self.db.conn.execute(
            """SELECT node_id FROM comments WHERE repo=? AND thread_node_id=?
               AND kind='discussion_comment' ORDER BY node_id""",
            (repo, thread_id),
        ).fetchall()
        for parent in parents:
            self._discussion_replies(repo, thread_id, parent["node_id"], run)

    def _discussion_replies(self, repo: str, thread_id: str, parent_id: str, run: str) -> None:
        connection = f"graphql:discussion_replies:{parent_id}"
        saved = self.db.checkpoint(repo, connection)
        cursor = saved[0] if saved else None
        while True:
            data = self.client.graphql(
                DISCUSSION_REPLIES_QUERY, {"id": parent_id, "cursor": cursor}
            )
            node = data.get("node")
            if node is None:
                break
            nodes, info = _page(node.get("replies"), f"replies for {parent_id}")
            for item in nodes:
                self.db.upsert_comment(
                    repo,
                    "discussion",
                    self._discussion_comment(item, thread_id, parent_id, "discussion_reply"),
                    run,
                )
            cursor = info.get("endCursor")
            self.db.save_checkpoint(repo, connection, cursor, run)
            if not info.get("hasNextPage"):
                break
            if not cursor:
                raise CollectionError("GraphQL replies hasNextPage without endCursor")
        self.db.clear_checkpoint(repo, connection)

    @staticmethod
    def _discussion_comment(
        item: Mapping[str, Any], thread_id: str, parent_id: str | None, kind: str
    ) -> dict[str, Any]:
        return {
            "node_id": item["id"],
            "thread_node_id": thread_id,
            "parent_node_id": parent_id,
            "kind": kind,
            "body": item.get("body"),
            "author": (item.get("author") or {}).get("login"),
            "created_at": item["createdAt"],
            "updated_at": item.get("updatedAt"),
            "url": item.get("url") or "",
        }


def _author(node: Mapping[str, Any]) -> str | None:
    value = node.get("author")
    return value if isinstance(value, str) and value else None


def _is_open_at(thread: Mapping[str, Any], as_of: datetime) -> bool:
    created = parse_rfc3339(thread["created_at"])
    if created >= as_of:
        return False
    closed_at = thread.get("closed_at")
    if closed_at:
        return parse_rfc3339(closed_at) >= as_of
    return thread.get("state") == "open"


def _markdown_text(value: Any) -> str:
    text = str(value if value is not None else "")
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("|", "\\|")
        .replace("\r", " ")
        .replace("\n", " ")
    )


class ReportBuilder:
    def __init__(self, db: Database, repo: str, day: str, timezone_name: str):
        self.db = db
        self.repo = repo
        self.day = day
        self.timezone_name = timezone_name
        self.start, self.end = day_window(day, timezone_name)
        self.ai_candidates: list[dict[str, Any]] = []

    def build(self, generated_at: datetime | None = None) -> dict[str, Any]:
        generated = generated_at or utc_now()
        threads = [
            dict(row)
            for row in self.db.conn.execute(
                "SELECT * FROM threads WHERE repo=? ORDER BY source,number", (self.repo,)
            )
        ]
        comments = [
            dict(row)
            for row in self.db.conn.execute(
                "SELECT * FROM comments WHERE repo=? ORDER BY created_at,node_id", (self.repo,)
            )
        ]
        by_thread: dict[str, list[dict[str, Any]]] = {self._key(t): [] for t in threads}
        for comment in comments:
            key = f"{comment['source']}:{comment['thread_node_id']}"
            by_thread.setdefault(key, []).append(comment)

        dates = [
            (date_type.fromisoformat(self.day) - timedelta(days=offset)).isoformat()
            for offset in range(6, -1, -1)
        ]
        daily = [self._metrics(day, threads, by_thread) for day in dates]
        current = daily[-1]
        stats = current["stats"]
        active_threads = [t for t in threads if stats[self._key(t)]["active"]]
        task_attribution, tasks = self._tasks(active_threads, stats, by_thread)
        latest = self.db.latest_run(self.repo)
        latest_complete = self.db.latest_complete_run(self.repo)
        queue_as_of = (
            parse_rfc3339(latest_complete["finished_at"])
            if latest_complete
            else generated
        )
        queues = self._queues(threads, by_thread, queue_as_of)
        high_activity = self._high_activity(threads, stats, by_thread)
        self.ai_candidates = self._ai_candidates(active_threads, stats, by_thread)

        # Sources commit independently. An interrupted run can leave the other
        # source's successful pagination record from a previous collection.
        states = {
            row["source"]: dict(row)
            for row in self.db.conn.execute(
                "SELECT * FROM source_state WHERE repo=? AND run_id=?",
                (self.repo, latest["id"] if latest else None),
            )
        }
        coverage = {
            source: float(states.get(source, {}).get("coverage", 0.0))
            for source in ("issues", "discussions")
        }
        pagination_complete = all(
            bool(states.get(source, {}).get("pagination_complete", 0))
            for source in ("issues", "discussions")
        )
        complete = latest is not None and latest["status"] == "complete" and pagination_complete
        notes = []
        for source, state in states.items():
            if state.get("error"):
                notes.append(f"{source} 最近采集不完整：{state['error']}")
        if not latest:
            notes.append("数据库没有采集运行记录；当前报告仅反映已有本地节点。")
        elif latest["status"] != "complete" and not notes:
            notes.append("最近采集运行未完整完成；报告可能不完整。")
        elif not pagination_complete and not notes:
            notes.append("至少一个数据源的分页状态不完整。")

        # A stable source fingerprint makes late body edits/deletions explicit
        # report revisions even when activity counts stay unchanged.  Collection
        # run markers are excluded, preserving idempotence across unchanged pulls.
        source_nodes = sorted(
            [*threads, *comments], key=lambda node: (node["source"], node["node_id"], "kind" in node)
        )
        source_content_hash = hashlib.sha256()
        for node in source_nodes:
            stable = {key: value for key, value in node.items() if key != "last_seen_run"}
            source_content_hash.update(
                json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            )

        report = {
            "schema_version": SCHEMA_VERSION,
            "report": {
                "title": "Goldbach 社区活动日报",
                "date": self.day,
                "timezone": self.timezone_name,
                "window_start_utc": rfc3339(self.start),
                "window_end_utc": rfc3339(self.end),
                "generated_at": rfc3339(generated),
                "collection_started_at": latest["started_at"] if latest else rfc3339(generated),
                "collection_finished_at": (latest["finished_at"] or rfc3339(generated))
                if latest
                else rfc3339(generated),
                "report_version": 1,
                "supersedes": None,
                "status": "complete" if complete else "provisional",
                "repo": self.repo,
            },
            "activity": current["activity"],
            "trend": [item["trend"] for item in daily],
            "task_attribution": {
                "unique_title_id": 0,
                "multiple_title_ids": 0,
                "no_title_id": 0,
                "malformed_title_id": 0,
                **task_attribution,
                "attribution_basis": "current_title",
                "note": "仅表示当前标题中的声明关联，未与任务目录核验；统计单位为当日活跃线程。",
            },
            "tasks": tasks,
            "queues": queues,
            "high_activity_threads": high_activity,
            "ai": self.empty_ai(),
            "long_thread_digest": {"items": []},
            "references": self._references(self.ai_candidates),
            "quality": {
                "source_coverage": coverage,
                "pagination_complete": pagination_complete,
                "source_content_hash": source_content_hash.hexdigest(),
                "notes": notes,
            },
        }
        return report

    @staticmethod
    def empty_ai(model: str = DEFAULT_MODEL, prompt_version: str = DEFAULT_PROMPT_VERSION) -> dict[str, Any]:
        return {
            "status": "disabled",
            "model": model,
            "prompt_version": prompt_version,
            "eligible": 0,
            "reviewed": 0,
            "pending": 0,
            "failed": 0,
            "withheld_sensitive": 0,
            "coverage": 0.0,
            "items": [],
        }

    @staticmethod
    def _key(thread: Mapping[str, Any]) -> str:
        return f"{thread['source']}:{thread['node_id']}"

    def _metrics(
        self,
        day: str,
        threads: list[dict[str, Any]],
        by_thread: Mapping[str, list[dict[str, Any]]],
    ) -> dict[str, Any]:
        start, end = day_window(day, self.timezone_name)
        activity = {
            "issues_new": 0,
            "issue_comments_new": 0,
            "discussions_new": 0,
            "discussion_top_level_comments_new": 0,
            "discussion_replies_new": 0,
            "active_threads": 0,
            "active_accounts": 0,
        }
        accounts: set[str] = set()
        stats: dict[str, dict[str, Any]] = {}
        for thread in threads:
            key = self._key(thread)
            new_thread = start <= parse_rfc3339(thread["created_at"]) < end
            row = {
                "active": new_thread,
                "new_thread": int(new_thread),
                "new_top_level_comments": 0,
                "new_replies": 0,
                "commenting_accounts": set(),
                "new_content": [],
            }
            if new_thread:
                activity["issues_new" if thread["source"] == "issue" else "discussions_new"] += 1
                if _author(thread):
                    accounts.add(_author(thread))
                row["new_content"].append(thread)
            for comment in by_thread.get(key, []):
                if not start <= parse_rfc3339(comment["created_at"]) < end:
                    continue
                row["active"] = True
                row["new_content"].append(comment)
                if comment["kind"] == "discussion_reply":
                    row["new_replies"] += 1
                    activity["discussion_replies_new"] += 1
                else:
                    row["new_top_level_comments"] += 1
                    if comment["kind"] == "issue_comment":
                        activity["issue_comments_new"] += 1
                    else:
                        activity["discussion_top_level_comments_new"] += 1
                if _author(comment):
                    accounts.add(_author(comment))
                    row["commenting_accounts"].add(_author(comment))
            if row["active"]:
                activity["active_threads"] += 1
            stats[key] = row
        activity["active_accounts"] = len(accounts)
        trend = {
            "date": day,
            "issues_new": activity["issues_new"],
            "issue_comments_new": activity["issue_comments_new"],
            "discussions_new": activity["discussions_new"],
            "discussion_top_level_comments_new": activity["discussion_top_level_comments_new"],
            "discussion_replies_new": activity["discussion_replies_new"],
            "comments_new": activity["issue_comments_new"]
            + activity["discussion_top_level_comments_new"],
            "replies_new": activity["discussion_replies_new"],
            "active_threads": activity["active_threads"],
            "active_accounts": activity["active_accounts"],
        }
        return {"activity": activity, "stats": stats, "trend": trend}

    def _mentions(self, thread: Mapping[str, Any], comments: Iterable[Mapping[str, Any]]) -> list[str]:
        return mentioned_task_ids(
            thread.get("title") or "",
            thread.get("body") or "",
            *[comment.get("body") or "" for comment in comments],
        )

    def _tasks(
        self,
        active_threads: list[dict[str, Any]],
        stats: Mapping[str, dict[str, Any]],
        by_thread: Mapping[str, list[dict[str, Any]]],
    ) -> tuple[dict[str, int], list[dict[str, Any]]]:
        buckets = {
            "unique_title_id": 0,
            "multiple_title_ids": 0,
            "no_title_id": 0,
            "malformed_title_id": 0,
        }
        grouped: dict[str, dict[str, Any]] = {}
        for thread in active_threads:
            bucket = title_bucket(thread["title"])
            buckets[bucket] += 1
            valid, malformed = title_task_ids(thread["title"])
            if bucket != "unique_title_id" or len(valid) != 1 or malformed:
                continue
            task_id = valid[0]
            group = grouped.setdefault(
                task_id,
                {
                    "declared_task_id": task_id,
                    "new_threads": 0,
                    "new_top_level_comments": 0,
                    "new_replies": 0,
                    "_accounts": set(),
                    "_urls": set(),
                    "_mentioned": set(),
                    "attribution_basis": "current_title",
                },
            )
            stat = stats[self._key(thread)]
            group["new_threads"] += stat["new_thread"]
            group["new_top_level_comments"] += stat["new_top_level_comments"]
            group["new_replies"] += stat["new_replies"]
            group["_accounts"].update(stat["commenting_accounts"])
            group["_urls"].add(thread["url"])
            group["_mentioned"].update(self._mentions(thread, by_thread.get(self._key(thread), [])))
        tasks = []
        for group in grouped.values():
            tasks.append(
                {
                    "declared_task_id": group["declared_task_id"],
                    "mentioned_task_ids": sorted(group["_mentioned"]),
                    "new_threads": group["new_threads"],
                    "new_top_level_comments": group["new_top_level_comments"],
                    "new_replies": group["new_replies"],
                    "commenting_accounts": len(group["_accounts"]),
                    "thread_urls": sorted(group["_urls"]),
                    "attribution_basis": group["attribution_basis"],
                }
            )
        tasks.sort(
            key=lambda item: (
                -(item["new_threads"] + item["new_top_level_comments"] + item["new_replies"]),
                item["declared_task_id"],
            )
        )
        return buckets, tasks

    def _queues(
        self,
        threads: list[dict[str, Any]],
        by_thread: Mapping[str, list[dict[str, Any]]],
        as_of: datetime,
    ) -> dict[str, Any]:
        no_response = []
        stale = []
        ages = {"total": 0, "0_7_days": 0, "8_30_days": 0, "31_90_days": 0, "over_90_days": 0}
        for thread in threads:
            comments = [
                item
                for item in by_thread.get(self._key(thread), [])
                if parse_rfc3339(item["created_at"]) < as_of
            ]
            created = parse_rfc3339(thread["created_at"])
            valid, malformed = title_task_ids(thread["title"])
            declared = valid[0] if len(valid) == 1 and not malformed else None
            mentions = self._mentions(thread, comments)
            if _is_open_at(thread, as_of):
                author = _author(thread)
                non_author_response = any(
                    _author(comment) and _author(comment).casefold() != (author or "").casefold()
                    for comment in comments
                )
                age_hours = (as_of - created).total_seconds() / 3600
                if age_hours >= 24 and not non_author_response:
                    no_response.append(
                        {
                            "source": thread["source"],
                            "number": thread["number"],
                            "title": thread["title"],
                            "url": thread["url"],
                            "created_at": rfc3339(created),
                            "age_hours": round(age_hours, 1),
                            "declared_task_id": declared,
                            "mentioned_task_ids": mentions,
                        }
                    )
            if thread["source"] != "issue" or not _is_open_at(thread, as_of):
                continue
            age_days = max(0, int((as_of - created).total_seconds() // 86400))
            ages["total"] += 1
            if age_days <= 7:
                ages["0_7_days"] += 1
            elif age_days <= 30:
                ages["8_30_days"] += 1
            elif age_days <= 90:
                ages["31_90_days"] += 1
            else:
                ages["over_90_days"] += 1
            content_times = [created] + [parse_rfc3339(c["created_at"]) for c in comments]
            last_content = max(content_times)
            days_inactive = max(0, int((as_of - last_content).total_seconds() // 86400))
            if days_inactive >= 30:
                stale.append(
                    {
                        "number": thread["number"],
                        "title": thread["title"],
                        "url": thread["url"],
                        "created_at": rfc3339(created),
                        "last_content_at": rfc3339(last_content),
                        "days_inactive": days_inactive,
                        "declared_task_id": declared,
                        "mentioned_task_ids": mentions,
                    }
                )
        no_response.sort(key=lambda item: (-item["age_hours"], item["source"], item["number"]))
        stale.sort(key=lambda item: (-item["days_inactive"], item["number"]))
        return {
            "as_of": rfc3339(as_of),
            "no_non_author_response_24h": no_response,
            "open_issue_age": ages,
            "stale_open_issues": stale,
        }

    def _high_activity(
        self,
        threads: list[dict[str, Any]],
        stats: Mapping[str, dict[str, Any]],
        by_thread: Mapping[str, list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        items = []
        for thread in threads:
            if thread["source"] != "discussion":
                continue
            stat = stats[self._key(thread)]
            if not stat["new_top_level_comments"] and not stat["new_replies"]:
                continue
            valid, malformed = title_task_ids(thread["title"])
            items.append(
                {
                    "source": "discussion",
                    "number": thread["number"],
                    "title": thread["title"],
                    "url": thread["url"],
                    "declared_task_id": valid[0] if len(valid) == 1 and not malformed else None,
                    "mentioned_task_ids": self._mentions(thread, by_thread.get(self._key(thread), [])),
                    "native_category": thread.get("native_category"),
                    "new_top_level_comments": stat["new_top_level_comments"],
                    "new_replies": stat["new_replies"],
                    "commenting_accounts": len(stat["commenting_accounts"]),
                }
            )
        items.sort(
            key=lambda item: (
                -(item["new_top_level_comments"] + item["new_replies"]),
                item["number"],
            )
        )
        return items[:10]

    def _ai_candidates(
        self,
        active_threads: list[dict[str, Any]],
        stats: Mapping[str, dict[str, Any]],
        by_thread: Mapping[str, list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        candidates = []
        for thread in active_threads:
            stat = stats[self._key(thread)]
            content = sorted(stat["new_content"], key=lambda item: (item["created_at"], item["node_id"]))
            candidates.append(
                {
                    "thread_node_id": thread["node_id"],
                    "source": thread["source"],
                    "number": thread["number"],
                    "url": thread["url"],
                    "title": thread["title"],
                    "content": content,
                }
            )
        candidates.sort(key=lambda item: (item["source"], item["number"]))
        return candidates

    @staticmethod
    def _references(candidates: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        references = []
        seen = set()
        for candidate in candidates:
            for node in candidate["content"]:
                for match in URL_RE.finditer(node.get("body") or ""):
                    url = match.group(0).rstrip(".,;:!?)]}")
                    if "/pull/" in url:
                        kind = "pr"
                    elif any(part in url.lower() for part in ("doi.org/", "arxiv.org/", "paper", "publication")):
                        kind = "publication"
                    else:
                        kind = "other"
                    key = (url, kind, node["node_id"])
                    if key not in seen:
                        seen.add(key)
                        references.append(
                            {"url": url, "kind": kind, "source_node_id": node["node_id"]}
                        )
        return references[:200]


AI_INPUT_LIMIT = 600_000
AI_CHUNK_DIGITS = 12
AI_MARKDOWN_RULES = (
    "summary_zh必须使用简洁Markdown；数学内容必须使用LaTeX，并以$...$（行内）"
    "或$$...$$（独立）正确包裹，不输出未包裹的裸TeX；JSON字符串中的反斜杠"
    "必须正确转义；不要HTML。列表、粗体、行内代码仅按内容需要使用，不要为格式而格式。"
)
AI_REVIEW_PROMPT = (
    "你是社区内容的辅助阅读器，不判断数学成果、缺陷、主任务或任务状态。"
    "只输出一个JSON对象，键严格为 auxiliary_topic, summary_zh, risk_flags, "
    "source_node_ids。summary_zh是不超过300字的短摘要；risk_flags是风险候选"
    "字符串数组；source_node_ids只能复制输入给出的节点ID。不要输出其他键。"
    + AI_MARKDOWN_RULES
)
AI_MERGE_PROMPT = (
    "你只在分块摘要之间做合并，不读取或推测原始正文，不判断数学成果、缺陷、"
    "主任务或任务状态。只输出一个JSON对象，键严格为 auxiliary_topic, summary_zh, "
    "risk_flags, source_node_ids。summary_zh是不超过300字的短摘要；risk_flags是"
    "风险候选字符串数组；source_node_ids必须完整包含输入允许的全部节点ID，"
    "不得添加其他ID或输出其他键。合并只能依据输入的各块摘要。"
    + AI_MARKDOWN_RULES
)


def ai_candidate_text(
    candidate: Mapping[str, Any], max_chars: int | None = None
) -> str:
    """Build complete model input; truncation is only an explicit test helper."""
    parts = [f"Title: {candidate['title']}"]
    for node in candidate["content"]:
        label = "Thread" if "kind" not in node else node["kind"]
        parts.append(f"\n[{label} node_id={node['node_id']}]\n{node.get('body') or ''}")
    text = "\n".join(parts)
    if max_chars is None:
        return text
    return text[:max_chars] + ("\n[Content truncated]" if len(text) > max_chars else "")


def ai_content_hash(candidate: Mapping[str, Any]) -> str:
    text = ai_candidate_text(candidate)
    node_ids = [candidate["thread_node_id"], *[n["node_id"] for n in candidate["content"]]]
    return hashlib.sha256(
        json.dumps({"text": text, "source_node_ids": node_ids}, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _ai_chunk_prefix(candidate: Mapping[str, Any], index: int, total: int) -> str:
    return (
        f"Title: {candidate['title']}\n"
        f"Thread node_id: {candidate['thread_node_id']}\n"
        f"Chunk: {index:0{AI_CHUNK_DIGITS}d}/{total:0{AI_CHUNK_DIGITS}d}\n"
    )


def _ai_node_header(node: Mapping[str, Any], segment: int) -> str:
    label = "Thread" if "kind" not in node else node["kind"]
    return f"\n[{label} node_id={node['node_id']} segment={segment:0{AI_CHUNK_DIGITS}d}]\n"


def _paragraphs_lossless(body: str) -> list[str]:
    """Split after blank-line separators while retaining every original character."""
    parts = re.split(r"(\n[ \t\r]*\n)", body)
    paragraphs = []
    for index in range(0, len(parts), 2):
        paragraph = parts[index]
        if index + 1 < len(parts):
            paragraph += parts[index + 1]
        if paragraph:
            paragraphs.append(paragraph)
    return paragraphs


def ai_candidate_chunks(
    candidate: Mapping[str, Any], input_limit: int = AI_INPUT_LIMIT
) -> list[dict[str, Any]]:
    """Return deterministic, lossless chunks no larger than input_limit.

    Whole nodes are preferred.  An oversized node is split at preserved blank-
    line boundaries, then by exact character counts only when one paragraph is
    still too large.  Segment metadata allows tests to reconstruct every body.
    """
    if input_limit <= 0:
        raise AIError("input_limit must be positive")
    prefix_size = len(_ai_chunk_prefix(candidate, 1, 1))
    capacity = input_limit - prefix_size
    if capacity <= 0:
        raise AIError("input_limit is too small for the title/chunk header")

    atoms: list[dict[str, Any]] = []
    for node in candidate["content"]:
        body = node.get("body") or ""
        whole_header = _ai_node_header(node, 1)
        if len(whole_header) + len(body) <= capacity:
            atoms.append({"node_id": node["node_id"], "body": body, "header": whole_header})
            continue
        if not body:
            raise AIError("input_limit is too small for an empty node header")
        segment = 0
        for paragraph in _paragraphs_lossless(body):
            remaining = paragraph
            while remaining:
                segment += 1
                header = _ai_node_header(node, segment)
                room = capacity - len(header)
                if room <= 0:
                    raise AIError("input_limit is too small for a node header")
                piece = remaining[:room]
                atoms.append({"node_id": node["node_id"], "body": piece, "header": header})
                remaining = remaining[len(piece):]

    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    used = 0
    for atom in atoms:
        size = len(atom["header"]) + len(atom["body"])
        if size > capacity:
            raise AIError("internal chunk atom exceeds input_limit")
        if current and used + size > capacity:
            groups.append(current)
            current = []
            used = 0
        current.append(atom)
        used += size
    if current or not groups:
        groups.append(current)
    if len(groups) >= 10**AI_CHUNK_DIGITS:
        raise AIError("too many input chunks")

    chunks = []
    total = len(groups)
    for index, group in enumerate(groups, 1):
        text = _ai_chunk_prefix(candidate, index, total) + "".join(
            atom["header"] + atom["body"] for atom in group
        )
        if len(text) > input_limit:
            raise AIError("internal chunk exceeds input_limit")
        source_ids = {candidate["thread_node_id"], *[atom["node_id"] for atom in group]}
        chunks.append(
            {
                "index": index,
                "text": text,
                "source_node_ids": sorted(source_ids),
                "segments": [
                    {"node_id": atom["node_id"], "body": atom["body"]} for atom in group
                ],
            }
        )
    return chunks


class DeepSeekClient:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, http: HttpClient | None = None):
        self.api_key = api_key
        self.model = model
        self.http = http or HttpClient(timeout=60.0)

    def complete(
        self,
        text: str,
        source_node_ids: Sequence[str],
        max_tokens: int = 600,
        prompt: str | None = None,
    ) -> dict[str, Any]:
        system = prompt or AI_REVIEW_PROMPT
        user = f"允许引用的source node IDs: {json.dumps(list(source_node_ids))}\n\n{text}"
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "stream": False,
        }
        result = self.http.request(
            "POST",
            os.environ.get("DEEPSEEK_BASE_URL", DEEPSEEK_API),
            {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "goldbach-community-analytics/1.0",
            },
            payload,
        )
        try:
            content = result["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise AIError("DeepSeek response lacks a valid JSON message") from exc
        usage = result.get("usage") or {}
        return {"payload": parsed, "total_tokens": int(usage.get("total_tokens") or 0)}


def validate_ai_payload(
    payload: Any, allowed_node_ids: set[str], require_all_sources: bool = False
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise AIError("AI output is not an object")
    expected = {"auxiliary_topic", "summary_zh", "risk_flags", "source_node_ids"}
    if set(payload) != expected:
        raise AIError(f"AI output keys must be exactly {sorted(expected)}")
    topic = payload["auxiliary_topic"]
    summary = payload["summary_zh"]
    risks = payload["risk_flags"]
    nodes = payload["source_node_ids"]
    if not isinstance(topic, str) or not topic.strip() or len(topic) > 100:
        raise AIError("AI auxiliary_topic must be a nonempty short string")
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 1000:
        raise AIError("AI summary_zh must be a nonempty string of at most 1000 characters")
    if not isinstance(risks, list) or not all(isinstance(x, str) and len(x) <= 200 for x in risks):
        raise AIError("AI risk_flags must be a string array")
    if not isinstance(nodes, list) or not all(isinstance(x, str) for x in nodes):
        raise AIError("AI source_node_ids must be a string array")
    if not set(nodes) <= allowed_node_ids:
        raise AIError("AI cited a source node ID outside the input")
    if require_all_sources and set(nodes) != allowed_node_ids:
        raise AIError("AI merge omitted one or more chunk source node IDs")
    return {
        "auxiliary_topic": topic.strip(),
        "summary_zh": summary.strip(),
        "risk_flags": risks[:20],
        "source_node_ids": sorted(set(nodes)),
    }


class AIProcessor:
    def __init__(
        self,
        db: Database,
        repo: str,
        day: str,
        model: str = DEFAULT_MODEL,
        prompt_version: str = DEFAULT_PROMPT_VERSION,
        client: DeepSeekClient | None = None,
        token_budget: int = 2_000_000,
        call_budget: int = 5_000,
        max_output_tokens: int = 600,
        input_limit: int = AI_INPUT_LIMIT,
    ):
        self.db = db
        self.repo = repo
        self.day = day
        self.model = model
        self.prompt_version = prompt_version
        self.client = client
        self.token_budget = token_budget
        self.call_budget = call_budget
        self.max_output_tokens = max_output_tokens
        self.input_limit = input_limit

    def _usage(self) -> tuple[int, int]:
        row = self.db.conn.execute(
            "SELECT calls,tokens FROM ai_usage WHERE repo=? AND day=? AND model=? AND prompt_version=?",
            (self.repo, self.day, self.model, self.prompt_version),
        ).fetchone()
        return (int(row["calls"]), int(row["tokens"])) if row else (0, 0)

    def _add_usage(self, calls: int, tokens: int) -> None:
        self.db.conn.execute(
            """
            INSERT INTO ai_usage(repo,day,model,prompt_version,calls,tokens) VALUES(?,?,?,?,?,?)
            ON CONFLICT(repo,day,model,prompt_version) DO UPDATE SET
                calls=ai_usage.calls+excluded.calls,tokens=ai_usage.tokens+excluded.tokens
            """,
            (self.repo, self.day, self.model, self.prompt_version, calls, tokens),
        )
        self.db.conn.commit()

    def _cached(self, candidate: Mapping[str, Any], content_hash: str) -> sqlite3.Row | None:
        return self.db.conn.execute(
            """SELECT * FROM ai_results WHERE repo=? AND day=? AND thread_node_id=?
               AND model=? AND prompt_version=? AND content_hash=?""",
            (
                self.repo,
                self.day,
                candidate["thread_node_id"],
                self.model,
                self.prompt_version,
                content_hash,
            ),
        ).fetchone()

    def _save(
        self,
        candidate: Mapping[str, Any],
        content_hash: str,
        status: str,
        payload: Mapping[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        self.db.conn.execute(
            """
            INSERT INTO ai_results(repo,day,thread_node_id,model,prompt_version,content_hash,
                status,payload_json,error,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(repo,day,thread_node_id,model,prompt_version,content_hash) DO UPDATE SET
                status=excluded.status,payload_json=excluded.payload_json,
                error=excluded.error,updated_at=excluded.updated_at
            """,
            (
                self.repo,
                self.day,
                candidate["thread_node_id"],
                self.model,
                self.prompt_version,
                content_hash,
                status,
                json.dumps(payload, ensure_ascii=False) if payload is not None else None,
                error,
                rfc3339(utc_now()),
            ),
        )
        self.db.conn.commit()

    def restore(self, candidates: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Read exact-hash cache only; this path never performs network I/O."""
        result = ReportBuilder.empty_ai(self.model, self.prompt_version)
        seen = False
        for candidate in candidates:
            row = self._cached(candidate, ai_content_hash(candidate))
            if not row:
                continue
            seen = True
            status = row["status"]
            if status == "withheld_sensitive":
                result["withheld_sensitive"] += 1
            elif status in {"reviewed", "pending", "failed"}:
                result[status] += 1
                if status == "reviewed" and row["payload_json"]:
                    result["items"].append(json.loads(row["payload_json"]))
        result["eligible"] = result["reviewed"] + result["pending"] + result["failed"]
        result["coverage"] = round(result["reviewed"] / result["eligible"], 4) if result["eligible"] else 0.0
        result["status"] = "cached" if seen else "disabled"
        return result

    @staticmethod
    def _merge_request_text(reviews: Sequence[Mapping[str, Any]]) -> str:
        summaries = [
            {"chunks": review["chunks"], **review["payload"]} for review in reviews
        ]
        return json.dumps(
            {"chunk_summaries": summaries}, ensure_ascii=False, separators=(",", ":")
        )

    def _merge_reviews(
        self,
        reviews: Sequence[Mapping[str, Any]],
        call_model: Callable[..., dict[str, Any]],
    ) -> dict[str, Any]:
        """Hierarchically merge validated summaries without re-reading source text."""
        current = list(reviews)
        while len(current) > 1:
            batches: list[list[Mapping[str, Any]]] = []
            batch: list[Mapping[str, Any]] = []
            for review in current:
                if len(self._merge_request_text([review])) > self.input_limit:
                    raise AIError("one merge summary exceeds input_limit")
                proposed = [*batch, review]
                if batch and len(self._merge_request_text(proposed)) > self.input_limit:
                    batches.append(batch)
                    batch = [review]
                else:
                    batch = proposed
            if batch:
                batches.append(batch)
            if all(len(item) == 1 for item in batches):
                raise AIError("merge summaries cannot be grouped within input_limit")

            merged = []
            for batch in batches:
                if len(batch) == 1:
                    merged.append(batch[0])
                    continue
                allowed = {
                    node_id
                    for review in batch
                    for node_id in review["payload"]["source_node_ids"]
                }
                clean = call_model(
                    self._merge_request_text(batch),
                    sorted(allowed),
                    prompt=AI_MERGE_PROMPT,
                    require_all_sources=True,
                )
                merged.append(
                    {
                        "chunks": sorted(
                            chunk for review in batch for chunk in review["chunks"]
                        ),
                        "payload": clean,
                    }
                )
            current = merged
        return current[0]["payload"]

    def _review_candidate(
        self, candidate: Mapping[str, Any], call_model: Callable[..., dict[str, Any]]
    ) -> dict[str, Any]:
        chunks = ai_candidate_chunks(candidate, self.input_limit)
        reviews = []
        for chunk in chunks:
            clean = call_model(chunk["text"], chunk["source_node_ids"])
            reviews.append({"chunks": [chunk["index"]], "payload": clean})
        if len(reviews) == 1:
            return reviews[0]["payload"]
        return self._merge_reviews(reviews, call_model)

    def process(self, candidates: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if self.client is None:
            return self.restore(candidates)
        result = ReportBuilder.empty_ai(self.model, self.prompt_version)
        result["status"] = "complete"
        calls, tokens = self._usage()

        def call_model(
            request_text: str,
            source_node_ids: Sequence[str],
            prompt: str | None = None,
            require_all_sources: bool = False,
        ) -> dict[str, Any]:
            nonlocal calls, tokens
            estimate = max(1, math.ceil(len(request_text) / 4)) + self.max_output_tokens
            if calls + 1 > self.call_budget or tokens + estimate > self.token_budget:
                raise AIBudgetExhausted("daily AI budget exhausted")
            # Every physical chunk/merge operation consumes one logical call;
            # transport retries and token accounting remain per operation.
            calls += 1
            self._add_usage(1, 0)
            if prompt is None:
                response = self.client.complete(
                    request_text, sorted(source_node_ids), self.max_output_tokens
                )
            else:
                response = self.client.complete(
                    request_text,
                    sorted(source_node_ids),
                    self.max_output_tokens,
                    prompt=prompt,
                )
            actual_tokens = max(0, int(response.get("total_tokens") or estimate))
            tokens += actual_tokens
            self._add_usage(0, actual_tokens)
            return validate_ai_payload(
                response.get("payload"),
                set(source_node_ids),
                require_all_sources=require_all_sources,
            )

        for candidate in candidates:
            text = ai_candidate_text(candidate)
            digest = ai_content_hash(candidate)
            cached = self._cached(candidate, digest)
            if cached and cached["status"] in {"reviewed", "failed", "withheld_sensitive"}:
                status = cached["status"]
                if status == "withheld_sensitive":
                    result["withheld_sensitive"] += 1
                else:
                    result[status] += 1
                    if status == "reviewed" and cached["payload_json"]:
                        result["items"].append(json.loads(cached["payload_json"]))
                continue
            if looks_sensitive(text):
                self._save(candidate, digest, "withheld_sensitive", error="suspected secret; not sent")
                result["withheld_sensitive"] += 1
                continue
            try:
                clean = self._review_candidate(candidate, call_model)
                item = {
                    "source": candidate["source"],
                    "number": candidate["number"],
                    "url": candidate["url"],
                    **clean,
                }
                self._save(candidate, digest, "reviewed", payload=item)
                result["reviewed"] += 1
                result["items"].append(item)
            except AIBudgetExhausted as exc:
                self._save(candidate, digest, "pending", error=str(exc))
                result["pending"] += 1
            except (AIError, CollectionError, KeyError, TypeError, ValueError) as exc:
                self._save(candidate, digest, "failed", error=str(exc)[:1000])
                result["failed"] += 1
        result["eligible"] = result["reviewed"] + result["pending"] + result["failed"]
        result["coverage"] = round(result["reviewed"] / result["eligible"], 4) if result["eligible"] else 0.0
        if result["pending"] or result["failed"]:
            result["status"] = "partial"
        return result


def _semantic_report_hash(report: Mapping[str, Any]) -> str:
    copied = json.loads(json.dumps(report, ensure_ascii=False))
    for key in ("generated_at", "collection_started_at", "collection_finished_at", "report_version", "supersedes"):
        copied["report"].pop(key, None)
    # A report-only invocation must not create a revision merely because its
    # clock advanced.  Queue membership, age buckets and source hashes remain
    # significant; purely elapsed display values do not.
    queues = copied.get("queues", {})
    queues.pop("as_of", None)
    for item in queues.get("no_non_author_response_24h", []):
        item.pop("age_hours", None)
    for item in queues.get("stale_open_issues", []):
        item.pop("days_inactive", None)
    encoded = json.dumps(copied, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def persist_report(db: Database, report: dict[str, Any]) -> dict[str, Any]:
    repo, day = report["report"]["repo"], report["report"]["date"]
    digest = _semantic_report_hash(report)
    latest = db.conn.execute(
        "SELECT * FROM report_revisions WHERE repo=? AND day=? ORDER BY version DESC LIMIT 1",
        (repo, day),
    ).fetchone()
    if latest and latest["content_hash"] == digest:
        return json.loads(latest["report_json"])
    version = int(latest["version"]) + 1 if latest else 1
    report["report"]["report_version"] = version
    report["report"]["supersedes"] = int(latest["version"]) if latest else None
    db.conn.execute(
        "INSERT INTO report_revisions(repo,day,version,content_hash,report_json,created_at) VALUES(?,?,?,?,?,?)",
        (
            repo,
            day,
            version,
            digest,
            json.dumps(report, ensure_ascii=False, allow_nan=False),
            rfc3339(utc_now()),
        ),
    )
    db.conn.commit()
    return report


def report_markdown(report: Mapping[str, Any]) -> str:
    meta, activity = report["report"], report["activity"]
    lines = [
        f"# {_markdown_text(meta['title'])}",
        "",
        f"**{meta['date']} · {_markdown_text(meta['timezone'])} · {_markdown_text(meta['status'])} · v{meta['report_version']}**",
        "",
        "## 活动事实",
        "",
        "| 指标 | 数量 |",
        "|---|---:|",
    ]
    labels = {
        "issues_new": "新 Issue",
        "issue_comments_new": "新 Issue 评论",
        "discussions_new": "新 Discussion",
        "discussion_top_level_comments_new": "新 Discussion 顶层评论",
        "discussion_replies_new": "新 Discussion 回复",
        "active_threads": "活跃线程",
        "active_accounts": "活跃账号",
    }
    lines.extend(f"| {labels[key]} | {activity[key]} |" for key in labels)
    lines.extend(["", "## 声明任务活动", "", "| declared_task_id | 新线程 | 顶层评论 | 回复 | 评论账号 |", "|---|---:|---:|---:|---:|"])
    if report["tasks"]:
        lines.extend(
            f"| {_markdown_text(item['declared_task_id'])} | {item['new_threads']} | {item['new_top_level_comments']} | {item['new_replies']} | {item['commenting_accounts']} |"
            for item in report["tasks"]
        )
    else:
        lines.append("| （无） | 0 | 0 | 0 | 0 |")
    lines.extend(["", "## 24h 无非作者响应", ""])
    if report["queues"]["no_non_author_response_24h"]:
        lines.extend(
            f"- [{_markdown_text(item['source'])} #{item['number']}] {_markdown_text(item['title'])} — {item['age_hours']}h"
            for item in report["queues"]["no_non_author_response_24h"]
        )
    else:
        lines.append("无。")
    lines.extend(["", "## 评论增量较高讨论", ""])
    if report["high_activity_threads"]:
        lines.extend(
            f"- #{item['number']} {_markdown_text(item['title'])} — {item['new_top_level_comments']} 顶层评论，{item['new_replies']} 回复"
            for item in report["high_activity_threads"]
        )
    else:
        lines.append("无。")
    ai = report["ai"]
    lines.extend(
        [
            "",
            "## AI 辅助阅读",
            "",
            f"状态：{_markdown_text(ai['status'])}；eligible={ai['eligible']}，reviewed={ai['reviewed']}，pending={ai['pending']}，failed={ai['failed']}，withheld_sensitive={ai['withheld_sensitive']}。",
            "",
            "## 数据质量与口径",
            "",
            f"pagination_complete={str(report['quality']['pagination_complete']).lower()}；source_coverage={json.dumps(report['quality']['source_coverage'])}。",
            "",
        ]
    )
    lines.extend(f"- {_markdown_text(note)}" for note in report["quality"]["notes"])
    return "\n".join(lines).rstrip("\n") + "\n"


def report_csv(report: Mapping[str, Any]) -> str:
    output = io.StringIO(newline="")
    fields = [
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
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for trend in report["trend"]:
        # Richer trend fields are extra JSON keys, allowing historical CSV rows
        # to retain real values instead of substituting invented zeroes.
        row = {key: trend.get(key, 0) for key in fields}
        writer.writerow(row)
    return output.getvalue()


def write_report_files(
    report: Mapping[str, Any], template_path: str | os.PathLike[str], output_dir: str | os.PathLike[str]
) -> list[Path]:
    # Render everything before replacing any destination, so a bad template
    # cannot leave a misleading new JSON beside an old HTML report.
    html = render_report_html(report, template_path)
    json_text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    markdown = report_markdown(report)
    csv_text = report_csv(report)
    output = Path(output_dir)
    day = report["report"]["date"]
    destinations = [
        (output / "daily.csv", csv_text),
        (output / f"{day}.json", json_text),
        (output / f"{day}.md", markdown),
        (output / f"{day}.html", html),
    ]
    for path, content in destinations:
        atomic_write_text(path, content)
    return [path for path, _ in destinations]


def create_report(
    db: Database,
    repo: str,
    day: str,
    timezone_name: str,
    ai_enabled: bool = False,
    ai_model: str = DEFAULT_MODEL,
    prompt_version: str = DEFAULT_PROMPT_VERSION,
    ai_token_budget: int = 2_000_000,
    ai_call_budget: int = 5_000,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    builder = ReportBuilder(db, repo, day, timezone_name)
    report = builder.build(generated_at)
    processor = AIProcessor(
        db,
        repo,
        day,
        model=ai_model,
        prompt_version=prompt_version,
        token_budget=ai_token_budget,
        call_budget=ai_call_budget,
    )
    key = os.environ.get("DEEPSEEK_API_KEY")
    if ai_enabled and key:
        processor.client = DeepSeekClient(key, ai_model)
        report["ai"] = processor.process(builder.ai_candidates)
    else:
        # No key (or default-disabled invocation): exact-hash cached results may
        # be displayed, but no new thread is sent and no network client is built.
        report["ai"] = processor.restore(builder.ai_candidates)
    return persist_report(db, report)


FIXTURE_DAY = "2026-12-08"
FIXTURE_TIMEZONE = "Asia/Shanghai"
FIXTURE_RUN = "offline-full-20261208"
FIXTURE_STARTED = "2026-12-08T16:15:00Z"
FIXTURE_FINISHED = "2026-12-08T16:19:30Z"
FIXTURE_GENERATED = datetime(2026, 12, 8, 16, 20, tzinfo=UTC)


def populate_offline_fixture(db: Database) -> None:
    """Populate a reproducible SQLite data set without any network client."""
    repo = DEFAULT_REPO
    web_root = f"https://github.com/{repo}"
    api_root = f"https://api.github.com/repos/{repo}"
    db.start_run(repo, FIXTURE_RUN, FIXTURE_STARTED)

    def thread(
        source: str,
        number: int,
        title: str,
        created_at: str,
        author: str,
        body: str = "",
        state: str = "open",
        closed_at: str | None = None,
        category: str | None = None,
    ) -> None:
        node_id = f"{'I' if source == 'issue' else 'D'}_{number}"
        db.upsert_thread(
            repo,
            source,
            {
                "node_id": node_id,
                "number": number,
                "title": title,
                "body": body,
                "author": author,
                "created_at": created_at,
                "updated_at": created_at,
                "state": state,
                "closed_at": closed_at,
                "url": f"{web_root}/{'issues' if source == 'issue' else 'discussions'}/{number}",
                "native_category": category,
                "issue_url": f"{api_root}/issues/{number}" if source == "issue" else None,
            },
            FIXTURE_RUN,
        )

    def comment(
        source: str,
        thread_number: int,
        node_number: int,
        created_at: str,
        author: str,
        body: str,
        parent_node_id: str | None = None,
    ) -> None:
        thread_id = f"{'I' if source == 'issue' else 'D'}_{thread_number}"
        kind = (
            "issue_comment"
            if source == "issue"
            else "discussion_reply"
            if parent_node_id
            else "discussion_comment"
        )
        db.upsert_comment(
            repo,
            source,
            {
                "node_id": f"{'IC' if source == 'issue' else 'DR' if parent_node_id else 'DC'}_{node_number}",
                "thread_node_id": thread_id,
                "parent_node_id": parent_node_id,
                "kind": kind,
                "body": body,
                "author": author,
                "created_at": created_at,
                "updated_at": created_at,
                "url": (
                    f"{web_root}/{'issues' if source == 'issue' else 'discussions'}/{thread_number}"
                    f"#{'issuecomment' if source == 'issue' else 'discussioncomment'}-{node_number}"
                ),
                "issue_url": f"{api_root}/issues/{thread_number}" if source == "issue" else None,
            },
            FIXTURE_RUN,
        )

    thread(
        "issue",
        900001,
        "L-goldbach-community-proof-900001 区间估计讨论",
        "2026-12-08T02:00:00Z",
        "alice",
        "梳理区间条件，关联 L-goldbach-community-literature-900003。",
    )
    thread(
        "issue",
        900002,
        "L-goldbach-community-lean-900002 归约条件核对",
        "2026-12-07T02:00:00Z",
        "bob",
    )
    thread(
        "issue",
        900003,
        "长期无新内容的区间问题复核",
        "2026-09-01T00:00:00Z",
        "carol",
    )
    thread(
        "issue",
        900004,
        "历史讨论串的引用整理",
        "2026-12-04T03:00:00Z",
        "dave",
        state="closed",
        closed_at="2026-12-05T03:00:00Z",
    )
    thread(
        "issue",
        900005,
        "L-goldbach--invalid 条件讨论",
        "2026-12-08T08:00:00Z",
        "frank",
    )
    thread(
        "issue",
        900006,
        "未声明任务编号的资料核对",
        "2026-12-08T09:00:00Z",
        "grace",
    )
    thread(
        "discussion",
        900101,
        "L-goldbach-community-proof-900001 归约路线比较",
        "2026-12-08T04:00:00Z",
        "carol",
        "比较两条归约路线。",
        category="General",
    )
    thread(
        "discussion",
        900102,
        "L-goldbach-community-proof-900001 与 L-goldbach-community-lean-900002",
        "2026-12-06T04:00:00Z",
        "dave",
        category="Ideas",
    )
    thread(
        "discussion",
        900103,
        "早期文献线索整理",
        "2026-12-02T04:00:00Z",
        "erin",
        category="General",
    )

    comment(
        "issue",
        900001,
        900301,
        "2026-12-08T03:00:00Z",
        "bob",
        f"公开拉取请求 {web_root}/pull/900201",
    )
    comment("issue", 900002, 900302, "2026-12-08T10:00:00Z", "bob", "补充作者自己的核对记录。")
    comment(
        "discussion",
        900101,
        900401,
        "2026-12-08T05:00:00Z",
        "bob",
        "有限区间估计仍需核对输入。",
    )
    comment(
        "discussion",
        900101,
        900402,
        "2026-12-08T06:00:00Z",
        "dave",
        f"相关讨论 {web_root}/discussions/900103",
    )
    comment(
        "discussion",
        900101,
        900501,
        "2026-12-08T07:00:00Z",
        "alice",
        "回复：需要区分端点情形。",
        parent_node_id="DC_900401",
    )
    comment(
        "discussion",
        900102,
        900403,
        "2026-12-08T08:00:00Z",
        "alice",
        "提及 L-goldbach-community-literature-900003。",
    )

    db.finish_run(FIXTURE_RUN, FIXTURE_FINISHED, [])
    for source in ("issues", "discussions"):
        db.set_source_state(
            repo,
            source,
            FIXTURE_RUN,
            1.0,
            True,
            None,
            FIXTURE_STARTED,
            FIXTURE_FINISHED,
        )


def create_offline_fixture_report(db: Database) -> dict[str, Any]:
    """Seed real AI cache rows, then use the normal build/restore/persist path."""
    builder = ReportBuilder(db, DEFAULT_REPO, FIXTURE_DAY, FIXTURE_TIMEZONE)
    builder.build(FIXTURE_GENERATED)
    processor = AIProcessor(db, DEFAULT_REPO, FIXTURE_DAY)
    statuses = {
        "I_900001": "reviewed",
        "I_900002": "pending",
        "I_900005": "failed",
        "I_900006": "withheld_sensitive",
        "D_900101": "reviewed",
        "D_900102": "pending",
    }
    errors = {
        "pending": "daily AI budget exhausted",
        "failed": "response validation failed",
        "withheld_sensitive": "suspected secret; not sent",
    }
    for candidate in builder.ai_candidates:
        status = statuses[candidate["thread_node_id"]]
        payload = None
        if status == "reviewed":
            allowed = {candidate["thread_node_id"], *[n["node_id"] for n in candidate["content"]]}
            clean = validate_ai_payload(
                {
                    "auxiliary_topic": "命题条件与资料"
                    if candidate["source"] == "issue"
                    else "归约路线与有限区间估计",
                    "summary_zh": (
                        "作者补充区间条件和相关链接，可核对行内 \\(a+b=c\\) 公式。"
                        if candidate["source"] == "issue"
                        else "**归约要点**：\n"
                        "- 比较两条路线\n"
                        "- 核对 `endpoint` 条件\n\n"
                        "行内分数 $\\frac{a}{b}$。\n\n"
                        "$$\n"
                        "\\sum_{i=1}^{n} i = \\frac{n(n+1)}{2}\n"
                        "$$"
                    ),
                    "risk_flags": [],
                    "source_node_ids": sorted(allowed)[:2],
                },
                allowed,
            )
            payload = {
                "source": candidate["source"],
                "number": candidate["number"],
                "url": candidate["url"],
                **clean,
            }
        processor._save(
            candidate,
            ai_content_hash(candidate),
            status,
            payload=payload,
            error=errors.get(status),
        )
    return create_report(
        db,
        DEFAULT_REPO,
        FIXTURE_DAY,
        FIXTURE_TIMEZONE,
        ai_enabled=False,
        generated_at=FIXTURE_GENERATED,
    )


def write_offline_fixture_outputs(
    report: Mapping[str, Any], template_path: str | os.PathLike[str], output_dir: str | os.PathLike[str]
) -> list[Path]:
    """Write the public contract and report from the same generated object."""
    output = Path(output_dir)
    destinations = [
        (output / "daily-report.html", render_report_html(report, template_path)),
        (output / "report.sample.json", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"),
        (output / "daily-report.md", report_markdown(report)),
        (output / "daily.csv", report_csv(report)),
    ]
    for path, content in destinations:
        atomic_write_text(path, content)
    return [path for path, _ in destinations]


def _add_common_collection_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", default="var/analytics.sqlite3")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--max-retries", type=int, default=4)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    backfill = sub.add_parser("backfill", help="full read-only GitHub reconciliation")
    backfill.add_argument("--repo", default=DEFAULT_REPO)
    _add_common_collection_options(backfill)

    daily = sub.add_parser("daily", help="collect and generate one local-day report")
    daily.add_argument("--repo", default=DEFAULT_REPO)
    daily.add_argument("--date", required=True)
    daily.add_argument("--timezone", default="Asia/Shanghai")
    daily.add_argument("--template", default="web/report.template.html")
    daily.add_argument("--output", default="data")
    _add_common_collection_options(daily)
    daily.add_argument("--ai-enabled", action="store_true", help="opt in to DeepSeek content sending")
    daily.add_argument("--ai-model", default=os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL))
    daily.add_argument("--ai-prompt-version", default=DEFAULT_PROMPT_VERSION)
    daily.add_argument("--ai-token-budget", type=int, default=2_000_000)
    daily.add_argument("--ai-call-budget", type=int, default=5_000)

    report = sub.add_parser("report", help="render from SQLite without network or new AI calls")
    report.add_argument("--repo")
    report.add_argument("--date", required=True)
    report.add_argument("--timezone", default="Asia/Shanghai")
    report.add_argument("--db", default="var/analytics.sqlite3")
    report.add_argument("--template", default="web/report.template.html")
    report.add_argument("--output", default="data")
    report.add_argument("--ai-model", default=os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL))
    report.add_argument("--ai-prompt-version", default=DEFAULT_PROMPT_VERSION)

    demo = sub.add_parser("demo", help="build an offline SQLite-backed production-path report")
    demo.add_argument(
        "--sample",
        help="legacy mode: render an existing JSON instead of building the offline fixture",
    )
    demo.add_argument("--template", default="web/report.template.html")
    demo.add_argument("--output", default="examples")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "demo":
            if args.sample is not None:
                # Legacy compatibility: render only the supplied JSON and never
                # overwrite the public contract fixture in the output directory.
                with open(args.sample, "r", encoding="utf-8") as handle:
                    report = json.load(handle)
                html = render_report_html(report, args.template)
                destination = Path(args.output) / "daily-report.html"
                atomic_write_text(destination, html)
                print(destination)
                return 0
            with Database(":memory:") as db:
                populate_offline_fixture(db)
                report = create_offline_fixture_report(db)
            paths = write_offline_fixture_outputs(report, args.template, args.output)
            for path in paths:
                print(path)
            return 0
        if hasattr(args, "timeout"):
            if args.timeout <= 0 or args.max_retries < 0:
                raise AnalyticsError("--timeout must be positive and --max-retries nonnegative")
        if args.command in {"backfill", "daily"}:
            client = GitHubClient(http=HttpClient(args.timeout, args.max_retries))
            with Database(args.db) as db:
                result = Collector(db, client).collect(args.repo)
                for error in result.errors:
                    print(f"WARNING: {error}", file=sys.stderr)
                if args.command == "backfill":
                    print(f"collection {result.run_id}: {'complete' if result.complete else 'incomplete'}")
                    return 0 if result.complete else 1
                if args.ai_token_budget < 0 or args.ai_call_budget < 0:
                    raise AnalyticsError("AI budgets must be nonnegative")
                report = create_report(
                    db,
                    args.repo,
                    args.date,
                    args.timezone,
                    ai_enabled=args.ai_enabled,
                    ai_model=args.ai_model,
                    prompt_version=args.ai_prompt_version,
                    ai_token_budget=args.ai_token_budget,
                    ai_call_budget=args.ai_call_budget,
                )
                paths = write_report_files(report, args.template, args.output)
                for path in paths:
                    print(path)
                return 0 if result.complete else 1
        if args.command == "report":
            with Database(args.db) as db:
                repo = args.repo or db.resolve_repo()
                report = create_report(
                    db,
                    repo,
                    args.date,
                    args.timezone,
                    ai_enabled=False,
                    ai_model=args.ai_model,
                    prompt_version=args.ai_prompt_version,
                )
                paths = write_report_files(report, args.template, args.output)
                for path in paths:
                    print(path)
                return 0
        raise AnalyticsError(f"unknown command: {args.command}")
    except (AnalyticsError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
