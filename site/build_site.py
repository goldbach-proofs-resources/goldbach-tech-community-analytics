#!/usr/bin/env python3
"""Build the static GitHub Pages site from the daily reports in ``reports/``.

Only the Python standard library is required (Python 3.11+).

The build is deliberately boring and deterministic:

* every ``reports/YYYY-MM-DD.html`` is copied verbatim into ``<output>/reports/``;
* ``index.html`` is generated from the JSON reports: latest metrics, task
  activity, high-activity threads, AI-assisted reading, queues/quality, and an
  archive table of all available days;
* ``latest.html`` redirects to the most recent report;
* ``.json`` / ``.md`` sidecars are copied for the most recent
  ``--data-days`` report dates (0 = all), keeping the published site bounded.

All community-supplied text is escaped; only https://github.com/ URLs are
turned into hyperlinks.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo

    BEIJING_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # pragma: no cover - Windows may lack the IANA tz database
    BEIJING_TZ = timezone(timedelta(hours=8))  # Asia/Shanghai has no DST

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MATH_RE = re.compile(r"\$\$.*?\$\$|\$[^$\n]*\$", re.S)

REPORT_REPO_URL = (
    "https://github.com/goldbach-proofs-resources/goldbach-tech-community-analytics"
)
MAIN_REPO_URL = "https://github.com/CGandGameEngineLearner/goldbach-proofs"

MAX_AI_ITEMS = 6
MAX_TASKS = 5
MAX_THREADS = 5

METRICS = [
    ("issues_new", "新 Issue"),
    ("issue_comments_new", "Issue 评论"),
    ("discussions_new", "新 Discussion"),
    ("discussion_top_level_comments_new", "顶层评论"),
    ("discussion_replies_new", "Discussion 回复"),
    ("active_threads", "活跃线程"),
    ("active_accounts", "活跃账号"),
]

STATUS_CLASS = {
    "complete": "ok",
    "partial": "warn",
    "provisional": "warn",
    "disabled": "neutral",
    "incomplete": "bad",
    "failed": "bad",
    "unknown": "neutral",
}


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def nonneg_int(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def fmt_int(value: object) -> str:
    return f"{nonneg_int(value):,}"


def csv_int(row: dict[str, str] | None, key: str) -> int:
    if not row:
        return 0
    try:
        return max(0, int(str(row.get(key, "")).strip()))
    except (TypeError, ValueError):
        return 0


def safe_url(value: object) -> str | None:
    """Return a link target only for plain https://github.com/ URLs."""
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url.startswith("https://github.com/"):
        return None
    if any(ch.isspace() or ch in '"<>\\' for ch in url):
        return None
    return url


def parse_iso(ts: object) -> datetime | None:
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        return datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def fmt_beijing(ts: object) -> str:
    dt = parse_iso(ts)
    if dt is None:
        return esc(ts or "")
    try:
        dt = dt.astimezone(BEIJING_TZ)
    except Exception:
        pass
    return dt.strftime("%Y-%m-%d %H:%M")


def status_badge(status: object) -> str:
    text = str(status or "unknown")
    css = STATUS_CLASS.get(text.lower(), "neutral")
    return f'<span class="badge {css}">{esc(text)}</span>'


def plain_excerpt(text: object, limit: int = 150) -> str:
    if not isinstance(text, str):
        return ""
    value = MATH_RE.sub(" [公式] ", text)
    value = value.replace("**", "").replace("__", "").replace("`", "")
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) > limit:
        value = value[:limit].rstrip() + "…"
    return value


def as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: object) -> list:
    return value if isinstance(value, list) else []


# --------------------------------------------------------------------------
# data loading
# --------------------------------------------------------------------------


def load_csv_rows(path: Path) -> dict[str, dict[str, str]]:
    rows: dict[str, dict[str, str]] = {}
    if not path.is_file():
        return rows
    try:
        with path.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                day = (row.get("date") or "").strip()
                if DATE_RE.match(day):
                    rows[day] = row
    except OSError as exc:
        print(f"warning: cannot read {path}: {exc}", file=sys.stderr)
    return rows


def normalize_day(day: str, payload: dict | None, csv_row: dict[str, str] | None) -> dict:
    payload = payload or {}
    report = as_dict(payload.get("report"))
    activity = as_dict(payload.get("activity"))
    ai = as_dict(payload.get("ai"))
    queues = as_dict(payload.get("queues"))
    quality = as_dict(payload.get("quality"))

    if payload:
        metrics = {key: nonneg_int(activity.get(key)) for key, _ in METRICS}
    else:
        metrics = {key: csv_int(csv_row, key) for key, _ in METRICS}

    coverage = as_dict(quality.get("source_coverage"))
    coverage_text = " / ".join(
        f"{name} {esc(coverage.get(key) if coverage.get(key) is not None else '—')}"
        for name, key in (("Issues", "issues"), ("Discussions", "discussions"))
    )
    open_age = as_dict(queues.get("open_issue_age"))

    tasks = []
    for raw in as_list(payload.get("tasks")):
        item = as_dict(raw)
        threads = nonneg_int(item.get("new_threads"))
        top = nonneg_int(item.get("new_top_level_comments"))
        replies = nonneg_int(item.get("new_replies"))
        links = [u for u in (safe_url(x) for x in as_list(item.get("thread_urls"))) if u]
        tasks.append(
            {
                "id": str(item.get("declared_task_id") or "（无任务 ID）"),
                "threads": threads,
                "top": top,
                "replies": replies,
                "score": threads + top + replies,
                "url": links[0] if links else None,
            }
        )
    tasks.sort(key=lambda t: (-t["score"], t["id"]))

    threads = []
    for raw in as_list(payload.get("high_activity_threads")):
        item = as_dict(raw)
        threads.append(
            {
                "source": str(item.get("source") or "thread"),
                "number": item.get("number"),
                "title": str(item.get("title") or "（无标题）"),
                "url": safe_url(item.get("url")),
                "task_id": str(item.get("declared_task_id") or ""),
                "top": nonneg_int(item.get("new_top_level_comments")),
                "replies": nonneg_int(item.get("new_replies")),
                "accounts": nonneg_int(item.get("commenting_accounts")),
            }
        )

    ai_items = []
    for raw in as_list(ai.get("items")):
        item = as_dict(raw)
        flags = [str(x) for x in as_list(item.get("risk_flags")) if str(x).strip()]
        ai_items.append(
            {
                "source": str(item.get("source") or "thread"),
                "number": item.get("number"),
                "url": safe_url(item.get("url")),
                "topic": str(item.get("auxiliary_topic") or "（无辅助主题）"),
                "excerpt": plain_excerpt(item.get("summary_zh")),
                "risk_flags": flags,
            }
        )

    return {
        "date": day,
        "has_payload": bool(payload),
        "status": str(report.get("status") or ("recorded" if csv_row else "unknown")),
        "generated_at": report.get("generated_at"),
        "report_version": report.get("report_version"),
        "metrics": metrics,
        "tasks": tasks,
        "threads": threads,
        "ai": {
            "status": str(ai.get("status") or "unknown"),
            "model": str(ai.get("model") or ""),
            "prompt_version": str(ai.get("prompt_version") or ""),
            "eligible": nonneg_int(ai.get("eligible")),
            "reviewed": nonneg_int(ai.get("reviewed")),
            "pending": nonneg_int(ai.get("pending")),
            "failed": nonneg_int(ai.get("failed")),
            "withheld": nonneg_int(ai.get("withheld_sensitive")),
            "coverage": ai.get("coverage"),
            "items": ai_items,
        },
        "queues": {
            "no_response": len(as_list(queues.get("no_non_author_response_24h"))),
            "open_total": nonneg_int(open_age.get("total")),
            "age_buckets": [
                ("0–7 天", nonneg_int(open_age.get("0_7_days"))),
                ("8–30 天", nonneg_int(open_age.get("8_30_days"))),
                ("31–90 天", nonneg_int(open_age.get("31_90_days"))),
                ("90 天以上", nonneg_int(open_age.get("over_90_days"))),
            ] if open_age else [],
            "stale": len(as_list(queues.get("stale_open_issues"))),
        },
        "quality": {
            "pagination_complete": quality.get("pagination_complete"),
            "coverage_text": coverage_text or "—",
        },
    }


def load_days(reports_dir: Path) -> list[dict]:
    csv_rows = load_csv_rows(reports_dir / "daily.csv")
    payloads: dict[str, dict] = {}
    dates: set[str] = set()

    for path in reports_dir.iterdir():
        if not path.is_file():
            continue
        if path.suffix == ".json" and DATE_RE.match(path.stem):
            dates.add(path.stem)
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                print(f"warning: skipping malformed {path.name}: {exc}", file=sys.stderr)
                continue
            if isinstance(payload, dict):
                payloads[path.stem] = payload
        elif path.suffix == ".html" and DATE_RE.match(path.stem):
            dates.add(path.stem)

    for day in csv_rows:
        if (reports_dir / f"{day}.html").is_file() or day in payloads:
            dates.add(day)
    if not dates:
        return []

    return [
        normalize_day(day, payloads.get(day), csv_rows.get(day))
        for day in sorted(dates, reverse=True)
    ]


# --------------------------------------------------------------------------
# HTML rendering
# --------------------------------------------------------------------------

CSS = r"""
:root{
  color-scheme: light dark;
  --page:#f6f4ed; --panel:#fffdf8; --tint:#ecece1; --ink:#17231e; --muted:#58625a;
  --line:#dad9cc; --accent:#204136; --accent-ink:#fff; --gold:#8c6b2d;
  --ok:#2e614d; --ok-bg:#e8f1ea; --warn:#7a5a1d; --warn-bg:#f7efd9;
  --bad:#a73e24; --bad-bg:#f6e3dd; --neutral:#58625a; --neutral-bg:#ecece1;
  --radius:14px; --shadow:0 1px 2px rgba(23,35,30,.06),0 8px 24px rgba(23,35,30,.05);
}
@media (prefers-color-scheme: dark){
  :root{
    --page:#101814; --panel:#16211c; --tint:#1d2a24; --ink:#e9efe9; --muted:#a3b1a8;
    --line:#2b3a33; --accent:#8fc7ad; --accent-ink:#0d1712; --gold:#d6b46a;
    --ok:#9fd3ba; --ok-bg:#1b2f26; --warn:#e0c07a; --warn-bg:#332a16;
    --bad:#e6967c; --bad-bg:#3a1f17; --neutral:#a3b1a8; --neutral-bg:#22312a;
    --shadow:none;
  }
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0;background:var(--page);color:var(--ink);
  font:16px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",sans-serif;
  -webkit-font-smoothing:antialiased;
}
a{color:var(--accent);text-underline-offset:2px}
a:hover{text-decoration-thickness:2px}
.wrap{max-width:1080px;margin:0 auto;padding:0 20px}
.site-head{padding:44px 0 8px}
.eyebrow{margin:0 0 6px;color:var(--gold);font-size:.78rem;letter-spacing:.14em;font-weight:700}
h1{margin:0 0 10px;font-size:clamp(1.7rem,4vw,2.5rem);line-height:1.2;letter-spacing:-.01em}
.lede{margin:0 0 12px;max-width:62rem;color:var(--muted)}
.head-links{margin:0;font-size:.9rem;color:var(--muted);display:flex;flex-wrap:wrap;gap:8px}
.head-links span{opacity:.5}
main{padding-bottom:40px}
.card{
  background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);
  padding:20px 22px;box-shadow:var(--shadow);
}
.hero{margin-top:20px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:16px}
.hero h2{margin:0;font-size:clamp(1.25rem,2.4vw,1.6rem);line-height:1.3}
.kicker{margin:0 0 4px;color:var(--gold);font-size:.8rem;font-weight:700;letter-spacing:.08em}
.hero-meta{margin:8px 0 0;color:var(--muted);font-size:.9rem}
.actions{display:flex;flex-wrap:wrap;gap:10px}
.btn{
  display:inline-block;padding:9px 16px;border-radius:999px;border:1px solid var(--line);
  background:var(--panel);color:var(--ink);text-decoration:none;font-weight:600;font-size:.92rem;
}
.btn.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-ink)}
.btn:hover{border-color:var(--accent)}
.badge{
  display:inline-block;padding:1px 9px;border-radius:999px;font-size:.76rem;font-weight:700;
  vertical-align:middle;letter-spacing:.02em;
}
.badge.ok{background:var(--ok-bg);color:var(--ok)}
.badge.warn{background:var(--warn-bg);color:var(--warn)}
.badge.bad{background:var(--bad-bg);color:var(--bad)}
.badge.neutral{background:var(--neutral-bg);color:var(--neutral)}
.metrics{
  display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:12px;margin:16px 0 20px;
}
.metric{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.metric .num{display:block;font-size:1.65rem;font-weight:700;line-height:1.15;font-variant-numeric:tabular-nums}
.metric .label{display:block;margin-top:2px;color:var(--muted);font-size:.82rem}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.grid .wide{grid-column:1/-1}
.card h2{margin:0 0 4px;font-size:1.08rem}
.card h2 .badge{margin-left:4px}
.hint{margin:0 0 12px;color:var(--muted);font-size:.84rem}
.list{margin:0;padding-left:1.25em;display:grid;gap:10px}
.list li::marker{color:var(--muted)}
.row{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px}
.counts{color:var(--muted);font-size:.85rem;font-variant-numeric:tabular-nums}
.taskid{font-size:.86rem;word-break:break-all;background:var(--tint);padding:1px 6px;border-radius:6px}
.threads{margin:0;padding:0;list-style:none;display:grid;gap:12px}
.threads li{padding-top:10px;border-top:1px solid var(--line)}
.threads li:first-child{padding-top:0;border-top:0}
.threads a{font-weight:600;text-decoration:none}
.threads a:hover{text-decoration:underline}
.meta{margin:3px 0 0;color:var(--muted);font-size:.82rem;font-variant-numeric:tabular-nums}
.ai-stats{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0 14px}
.chip{
  display:inline-block;background:var(--tint);border-radius:999px;padding:2px 10px;font-size:.8rem;
  color:var(--ink);font-variant-numeric:tabular-nums;
}
.ai-list{margin:0;padding:0;list-style:none;display:grid;gap:14px}
.ai-item{padding-top:12px;border-top:1px solid var(--line)}
.ai-item:first-child{padding-top:0;border-top:0}
.ai-topic{margin:0;font-weight:700}
.ai-excerpt{margin:4px 0 6px;color:var(--muted);font-size:.9rem}
.ai-meta{margin:0;display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-size:.8rem}
.risk{display:inline-block;background:var(--warn-bg);color:var(--warn);border-radius:6px;padding:1px 7px;font-size:.76rem}
.kv{margin:0;display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:.9rem}
.kv dt{color:var(--muted)}
.kv dd{margin:0;font-variant-numeric:tabular-nums}
.table-wrap{overflow-x:auto;margin-top:12px}
table{width:100%;border-collapse:collapse;font-size:.9rem;font-variant-numeric:tabular-nums}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{color:var(--muted);font-weight:600;font-size:.8rem}
td.num,th.num{text-align:right}
td.links a{margin-right:8px}
.archive{margin-top:20px}
.notes{margin-top:16px;color:var(--muted);font-size:.86rem}
.notes ul{margin:8px 0 0;padding-left:1.2em;display:grid;gap:4px}
footer{border-top:1px solid var(--line);padding:22px 0 36px;color:var(--muted);font-size:.82rem}
footer p{margin:4px 0}
@media (max-width: 820px){
  .grid{grid-template-columns:1fr}
  .site-head{padding-top:28px}
}
@media (prefers-reduced-motion: reduce){
  html{scroll-behavior:auto}
}
@media print{
  body{background:#fff}
  .card,.metric{box-shadow:none;break-inside:avoid}
  .actions{display:none}
}
"""


def render_task_card(day: dict) -> str:
    tasks = [t for t in day["tasks"] if t["score"] > 0][:MAX_TASKS]
    if not tasks:
        body = '<p class="hint">当日没有带声明任务 ID 的活跃线程。</p>'
    else:
        rows = []
        for task in tasks:
            label = f'<code class="taskid">{esc(task["id"])}</code>'
            if task["url"]:
                label = f'<a href="{esc(task["url"])}" rel="noopener noreferrer">{label}</a>'
            rows.append(
                '<li><div class="row">'
                f"{label}"
                f'<span class="counts">新线程 {fmt_int(task["threads"])} · 顶层评论 {fmt_int(task["top"])} · 回复 {fmt_int(task["replies"])}</span>'
                "</div></li>"
            )
        body = '<ol class="list">' + "".join(rows) + "</ol>"
    return (
        '<section class="card" aria-labelledby="tasks-h">'
        '<h2 id="tasks-h">声明任务活跃 Top 5</h2>'
        '<p class="hint">按当日新线程、顶层评论与回复合计排序。任务 ID 取自帖子标题，未与任务目录核对，不代表任务进展。</p>'
        f"{body}"
        "</section>"
    )


def render_thread_card(day: dict) -> str:
    threads = day["threads"][:MAX_THREADS]
    if not threads:
        body = '<p class="hint">当日没有评论增量较高的讨论。</p>'
    else:
        rows = []
        for thread in threads:
            title = (
                f'<a href="{esc(thread["url"])}" rel="noopener noreferrer">{esc(thread["title"])}</a>'
                if thread["url"]
                else esc(thread["title"])
            )
            task = (
                f' · 声明任务 <code class="taskid">{esc(thread["task_id"])}</code>'
                if thread["task_id"]
                else ""
            )
            rows.append(
                "<li>"
                f"{title}"
                f'<p class="meta">{esc(thread["source"])} #{esc(thread["number"])} · 顶层评论 {fmt_int(thread["top"])} · 回复 {fmt_int(thread["replies"])} · 参与账号 {fmt_int(thread["accounts"])}{task}</p>'
                "</li>"
            )
        body = '<ul class="threads">' + "".join(rows) + "</ul>"
    return (
        '<section class="card" aria-labelledby="threads-h">'
        '<h2 id="threads-h">评论增量较高讨论 Top 5</h2>'
        '<p class="hint">按当日顶层评论与回复的增量挑选；标题为原帖标题，不代表结论被确认。</p>'
        f"{body}"
        "</section>"
    )


def pick_ai_items(day: dict) -> list[dict]:
    items = day["ai"]["items"]
    if not items:
        return []
    by_key = {(it["source"], it["number"]): it for it in items}
    picked: list[dict] = []
    seen: set[tuple] = set()
    for thread in day["threads"]:
        key = (thread["source"], thread["number"])
        it = by_key.get(key)
        if it and key not in seen:
            picked.append(it)
            seen.add(key)
        if len(picked) >= MAX_AI_ITEMS:
            break
    for it in items:
        if len(picked) >= MAX_AI_ITEMS:
            break
        key = (it["source"], it["number"])
        if key not in seen:
            picked.append(it)
            seen.add(key)
    return picked


def render_ai_card(day: dict) -> str:
    ai = day["ai"]
    coverage = ai["coverage"]
    coverage_text = f"{float(coverage) * 100:.1f}%" if isinstance(coverage, (int, float)) and not isinstance(coverage, bool) else "—"
    stats = [
        status_badge(ai["status"]),
        f'<span class="chip">已审 {fmt_int(ai["reviewed"])} / 应审 {fmt_int(ai["eligible"])}</span>',
        f'<span class="chip">覆盖率 {esc(coverage_text)}</span>',
        f'<span class="chip">待审 {fmt_int(ai["pending"])}</span>',
        f'<span class="chip">失败 {fmt_int(ai["failed"])}</span>',
        f'<span class="chip">敏感拒送 {fmt_int(ai["withheld"])}</span>',
    ]
    if ai["model"]:
        stats.append(f'<span class="chip">模型 {esc(ai["model"])}</span>')
    if ai["prompt_version"]:
        stats.append(f'<span class="chip">prompt {esc(ai["prompt_version"])}</span>')

    picked = pick_ai_items(day)
    if picked:
        rows = []
        for item in picked:
            topic = esc(item["topic"])
            if item["url"]:
                topic = f'<a href="{esc(item["url"])}" rel="noopener noreferrer">{topic}</a>'
            flags = "".join(f'<span class="risk">{esc(flag)}</span>' for flag in item["risk_flags"])
            excerpt = f'<p class="ai-excerpt">{esc(item["excerpt"])}</p>' if item["excerpt"] else ""
            rows.append(
                '<li class="ai-item">'
                f'<p class="ai-topic">{topic}</p>'
                f"{excerpt}"
                f'<p class="ai-meta"><span class="meta">{esc(item["source"])} #{esc(item["number"])}</span>{flags}</p>'
                "</li>"
            )
        body = '<ul class="ai-list">' + "".join(rows) + "</ul>"
    else:
        body = '<p class="hint">当日没有可用的 AI 辅助阅读条目（AI 默认禁用或尚未审阅）。</p>'
    return (
        '<section class="card wide" aria-labelledby="ai-h">'
        f'<h2 id="ai-h">AI 辅助阅读 {status_badge(ai["status"])}</h2>'
        '<p class="hint">AI 只为阅读提供辅助主题与风险候选，不确认成果、缺陷、主任务或任务状态；摘要全文与公式见完整日报。</p>'
        f'<div class="ai-stats">{"".join(stats)}</div>'
        f"{body}"
        "</section>"
    )


def render_queue_card(day: dict) -> str:
    queues = day["queues"]
    quality = day["quality"]
    buckets = " · ".join(f"{esc(name)} {fmt_int(count)}" for name, count in queues["age_buckets"])
    pagination = quality["pagination_complete"]
    pagination_text = "✓ 完整" if pagination is True else ("✗ 不完整" if pagination is False else "—")
    items = [
        ("24h 无非作者响应", f"{fmt_int(queues['no_response'])} 个线程"),
        (
            "Open Issue",
            f"{fmt_int(queues['open_total'])} 个" + (f"（{buckets}）" if buckets else ""),
        ),
        ("停滞复核候选", f"{fmt_int(queues['stale'])} 个"),
        ("分页完整性", pagination_text),
        ("来源覆盖率", esc(quality["coverage_text"])),
        ("报告版本", f"v{esc(day['report_version'])}" if day["report_version"] is not None else "—"),
    ]
    rows = "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in items)
    return (
        '<section class="card" aria-labelledby="queue-h">'
        '<h2 id="queue-h">队列与数据质量</h2>'
        '<p class="hint">open Issue 不天然等于积压；队列只按规则列出候选，供人工复核。</p>'
        f'<dl class="kv">{rows}</dl>'
        "</section>"
    )


def render_archive(days: list[dict], copied: dict[str, dict[str, bool]]) -> str:
    rows = []
    for day in days:
        m = day["metrics"]
        links = copied.get(day["date"], {})
        parts = []
        if links.get("html"):
            parts.append(f'<a href="reports/{esc(day["date"])}.html">HTML</a>')
        if links.get("md"):
            parts.append(f'<a href="reports/{esc(day["date"])}.md">MD</a>')
        if links.get("json"):
            parts.append(f'<a href="reports/{esc(day["date"])}.json">JSON</a>')
        rows.append(
            "<tr>"
            f'<td>{esc(day["date"])}</td>'
            f"<td>{status_badge(day['status'])}</td>"
            f'<td class="num">{fmt_int(m["issues_new"])}</td>'
            f'<td class="num">{fmt_int(m["discussions_new"])}</td>'
            f'<td class="num">{fmt_int(m["discussion_top_level_comments_new"])}</td>'
            f'<td class="num">{fmt_int(m["discussion_replies_new"])}</td>'
            f'<td class="num">{fmt_int(m["active_threads"])}</td>'
            f'<td class="num">{fmt_int(m["active_accounts"])}</td>'
            f'<td class="links">{"".join(parts) or "—"}</td>'
            "</tr>"
        )
    header = (
        "<thead><tr>"
        "<th>报告日</th><th>状态</th>"
        '<th class="num">新 Issue</th><th class="num">新 Discussion</th>'
        '<th class="num">顶层评论</th><th class="num">回复</th>'
        '<th class="num">活跃线程</th><th class="num">活跃账号</th>'
        "<th>文件</th>"
        "</tr></thead>"
    )
    return (
        '<section class="card archive" aria-labelledby="archive-h">'
        '<h2 id="archive-h">历史日报</h2>'
        '<p class="hint">点击 HTML 阅读当日的完整可视化日报；MD / JSON 为对应纯文本与结构化数据。</p>'
        f'<div class="table-wrap"><table>{header}<tbody>{"".join(rows)}</tbody></table></div>'
        "</section>"
    )


def render_hero(day: dict | None, copied_links: dict[str, bool]) -> str:
    if day is None:
        return (
            '<section class="card hero"><div>'
            '<p class="kicker">最新一期</p><h2>暂无日报</h2>'
            '<p class="hero-meta">还没有可用的报告文件。</p></div></section>'
        )
    actions = []
    if copied_links.get("html"):
        actions.append(f'<a class="btn primary" href="reports/{esc(day["date"])}.html">阅读完整日报</a>')
    if copied_links.get("md"):
        actions.append(f'<a class="btn" href="reports/{esc(day["date"])}.md">Markdown</a>')
    if copied_links.get("json"):
        actions.append(f'<a class="btn" href="reports/{esc(day["date"])}.json">JSON</a>')
    generated = f" · 生成于 {fmt_beijing(day['generated_at'])}（北京时间）" if day["generated_at"] else ""
    return (
        '<section class="card hero">'
        "<div>"
        '<p class="kicker">最新一期</p>'
        f'<h2>{esc(day["date"])} 社区活动日报 {status_badge(day["status"])}</h2>'
        f'<p class="hero-meta">统计口径：北京时间自然日 · 来源：主站公开 Issues / Discussions{generated}</p>'
        "</div>"
        f'<div class="actions">{"".join(actions)}</div>'
        "</section>"
    )


def render_metrics(day: dict | None) -> str:
    if day is None:
        return ""
    cards = []
    for key, label in METRICS:
        cards.append(
            '<div class="metric">'
            f'<span class="num">{fmt_int(day["metrics"][key])}</span>'
            f'<span class="label">{esc(label)}</span>'
            "</div>"
        )
    return '<section aria-label="当日活动指标" class="metrics">' + "".join(cards) + "</section>"


def render_index(days: list[dict], copied: dict[str, dict[str, bool]]) -> str:
    latest = days[0] if days else None
    latest_links = copied.get(latest["date"], {}) if latest else {}

    if latest is not None:
        body_sections = [
            render_hero(latest, latest_links),
            render_metrics(latest),
            '<div class="grid">',
            render_task_card(latest),
            render_thread_card(latest),
            render_ai_card(latest),
            render_queue_card(latest),
            "</div>",
            render_archive(days, copied),
        ]
        body = "\n".join(body_sections)
    else:
        body = render_hero(None, {})

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Goldbach 社区每日观察</title>
<meta name="description" content="Goldbach 社区 Issues / Discussions 每日统计与 AI 辅助阅读日报归档。">
<style>{CSS}</style>
</head>
<body>
<header class="site-head"><div class="wrap">
<p class="eyebrow">GOLDBACH · 社区活动日报</p>
<h1>Goldbach 社区每日观察</h1>
<p class="lede">每日汇总主站 Issues / Discussions 的活动事实与 AI 辅助阅读，由 GitHub Actions 在北京时间每天 04:17 自动生成。活动量不是研究进展；标题任务 ID 未经核验；AI 仅为辅助阅读。</p>
<p class="head-links"><a href="{REPORT_REPO_URL}">统计仓库</a><span>·</span><a href="{MAIN_REPO_URL}">主站 goldbach-proofs</a><span>·</span><a href="{REPORT_REPO_URL}/tree/main/reports">reports/ 原始文件</a></p>
</div></header>
<main class="wrap">
{body}
<section class="notes" aria-label="口径说明">
<h2>口径说明</h2>
<ul>
<li>社区活动量不等于研究进展；open Issue 不天然等于积压。</li>
<li>声明任务 ID 取自帖子标题，未与任务目录核对，不构成已验证关联。</li>
<li>AI 辅助阅读只提供辅助主题、摘要与风险候选，不确认成果、缺陷、主任务或任务状态。</li>
<li>数据来源为主站公开的 Issues / Discussions；本项目对主站始终只读。</li>
<li>详细口径见 <a href="{REPORT_REPO_URL}/blob/main/docs/DATA_DEFINITIONS.md">DATA_DEFINITIONS.md</a> 与 <a href="{REPORT_REPO_URL}/blob/main/docs/ACCEPTANCE.md">ACCEPTANCE.md</a>。</li>
</ul>
</section>
</main>
<footer><div class="wrap">
<p>本页由 <code>site/build_site.py</code> 从 <code>reports/</code> 自动生成，共收录 {len(days)} 期日报。</p>
<p>完整可视化日报为自包含单文件 HTML，可离线打开。</p>
</div></footer>
</body>
</html>
"""


def render_latest_redirect(latest_day: str | None) -> str:
    target = f"reports/{latest_day}.html" if latest_day else "index.html"
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        f'<meta http-equiv="refresh" content="0; url={esc(target)}">'
        f'<link rel="canonical" href="{esc(target)}">'
        "<title>最新日报</title></head><body>"
        f'<p>正在前往最新一期日报：<a href="{esc(target)}">{esc(target)}</a></p>'
        "</body></html>\n"
    )


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------


def build(reports_dir: Path, output_dir: Path, data_days: int = 90) -> int:
    if not reports_dir.is_dir():
        print(f"error: reports directory not found: {reports_dir}", file=sys.stderr)
        return 2

    days = load_days(reports_dir)
    latest_date = days[0]["date"] if days else None

    if output_dir.exists():
        shutil.rmtree(output_dir)
    (output_dir / "reports").mkdir(parents=True, exist_ok=True)

    # Which dates keep their JSON / Markdown sidecars on the published site.
    keep_data = {d["date"] for d in days} if data_days <= 0 else {d["date"] for d in days[:data_days]}

    copied: dict[str, dict[str, bool]] = {}
    for day in days:
        name = day["date"]
        flags = {"html": False, "md": False, "json": False}
        html_src = reports_dir / f"{name}.html"
        if html_src.is_file():
            shutil.copy2(html_src, output_dir / "reports" / html_src.name)
            flags["html"] = True
        if name in keep_data:
            for suffix, flag in ((".md", "md"), (".json", "json")):
                src = reports_dir / f"{name}{suffix}"
                if src.is_file():
                    shutil.copy2(src, output_dir / "reports" / src.name)
                    flags[flag] = True
        copied[name] = flags

    csv_src = reports_dir / "daily.csv"
    if csv_src.is_file():
        shutil.copy2(csv_src, output_dir / "daily.csv")

    (output_dir / "index.html").write_text(render_index(days, copied), encoding="utf-8", newline="\n")
    (output_dir / "latest.html").write_text(render_latest_redirect(latest_date), encoding="utf-8", newline="\n")
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    print(
        f"built site: {output_dir} ({len(days)} reports, latest={latest_date or 'none'}, "
        f"data sidecars kept for {len(keep_data)} dates)"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reports", default="reports", type=Path, help="reports directory (default: reports)")
    parser.add_argument("--output", default="_site", type=Path, help="output directory (default: _site)")
    parser.add_argument(
        "--data-days",
        default=90,
        type=int,
        help="copy .json/.md sidecars for the most recent N report dates; 0 = all (default: 90)",
    )
    args = parser.parse_args(argv)
    return build(args.reports, args.output, args.data_days)


if __name__ == "__main__":
    raise SystemExit(main())
