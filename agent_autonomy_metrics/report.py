"""`report`: a text summary, one self-contained HTML file, and CSVs (ADR-0027).

The HTML has inline CSS and inline SVG charts, with no JavaScript, so it
opens the same anywhere and can be archived.
"""
from __future__ import annotations

import csv
import html
import io
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .metrics import MetricRow, Report
from .sources.common import readonly_uri

EXPORTED_TABLES = ("sessions", "events", "turns", "prs", "findings", "comments", "links", "runs")


@dataclass(frozen=True)
class Item:
    number: int
    title: str
    question: str
    headline: str
    unit: str


# Items 1 and 4 come first: they answer the project's question directly (ADR-0027).
ITEMS: Tuple[Item, ...] = (
    Item(1, "Human interventions per Session tree", "How often does a human step in after the Assignment?",
         "per_tree.total", "per tree"),
    Item(4, "Asks and permission requests by responder", "Who answers the agents' asks and permission requests?",
         "ask.human", "asks a human answered"),
    Item(2, "Autonomous run length", "How long do agents work between Stops only a human resolves?",
         "wall_seconds.median", "median seconds"),
    Item(3, "Human latency", "How long do Stops wait for a human?", "seconds.median", "median seconds"),
    Item(5, "Assignments by responder", "Who starts the work?", "assignment.human", "human Assignments"),
    Item(6, "Top recurring decisions", "Which asks recur across Session trees of a repository?", "", ""),
    Item(7, "Bugbot findings", "What does Bugbot find, and what happens to it?", "findings", "findings"),
    Item(8, "Human share of PR comments", "An upper bound, shown with the coverage it depends on.",
         "human_share_upper_bound", "share (upper bound)"),
    Item(9, "Cost and tokens per Session tree", "What does a piece of work cost?", "cost_usd.per_tree",
         "USD per tree"),
    Item(10, "Errors and end reasons", "How do sessions fail or end?", "errors", "errors"),
    # Shown only when labels exist: stop reasons come from the opt-in `label` command (ADR-0045).
    Item(11, "Why Session trees stop", "Why did human-assigned Session trees stop? Each session's own model "
         "labeled its stop; n is the number of labeled trees.", "labeled", "trees labeled"),
    Item(12, "Inference and tool waits", "How much of the agents' working time is spent waiting on model inference "
         "rather than on tools? Only turns a source could time count in the share.", "inference_share",
         "inference share"),
)
OPTIONAL_ITEMS = (11,)


def _fmt(value: Optional[float]) -> str:
    if value is None:
        return "–"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.2f}" if abs(value) < 1000 else f"{value:,.0f}"


def _rows(report: Report, item: int, dimension: str) -> List[MetricRow]:
    return [r for r in report.rows if r.item == item and r.dimension == dimension]


def _series(report: Report, item: int, measure: str) -> List[Tuple[date, Optional[float]]]:
    values = {r.week: r.value for r in _rows(report, item, "all") if r.measure == measure}
    return [(week, values.get(week)) for week in report.window.weeks()]


# --- text -----------------------------------------------------------------------


def text_summary(report: Report) -> str:
    lines = [f"agent-autonomy-metrics report, {report.window.start} to {report.window.end}"]
    coverage = "no expected sources" if report.coverage is None else f"{report.coverage:.0%}"
    lines.append(f"coverage: {coverage}")
    for item in ITEMS:
        if item.number in OPTIONAL_ITEMS and not _rows(report, item.number, "all"):
            continue
        if item.number == 6:
            lines.append(f"{item.number:>2}. {item.title}: {len(report.recurring)} recurring, "
                         f"{report.repeat_asks} repeat asks")
            continue
        latest = [v for _, v in _series(report, item.number, item.headline) if v is not None]
        value = _fmt(latest[-1]) if latest else "no data"
        lines.append(f"{item.number:>2}. {item.title}: {value} {item.unit} (latest week)")
    return "\n".join(lines) + "\n"


# --- HTML -------------------------------------------------------------------------

CSS = """
:root { --bg: #ffffff; --fg: #1c1d21; --muted: #5d6170; --line: #d9dbe1; --bar: #3a6ea5; --empty: #eceef2; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #141518; --fg: #e8e9ec; --muted: #a2a6b3; --line: #33363d; --bar: #7aa7d9; --empty: #24262b; }
}
body { background: var(--bg); color: var(--fg); font: 15px/1.5 system-ui, sans-serif; margin: 0 auto;
       max-width: 960px; padding: 24px 16px; }
h1 { font-size: 1.5rem; margin: 0 0 4px; }
h2 { font-size: 1.15rem; margin: 32px 0 2px; }
p.q, p.meta { color: var(--muted); margin: 0 0 12px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; font-variant-numeric: tabular-nums; }
th, td { border-bottom: 1px solid var(--line); padding: 4px 8px; text-align: right; }
th:first-child, td:first-child { text-align: left; }
.scroll { overflow-x: auto; }
svg text { fill: var(--muted); font-size: 11px; }
"""


def _chart(series: Sequence[Tuple[date, Optional[float]]], label: str) -> str:
    width, height, pad = 640, 140, 24
    values = [v for _, v in series if v is not None]
    top = max(values) if values and max(values) > 0 else 1.0
    slot = (width - pad) / max(1, len(series))
    parts = [f'<svg viewBox="0 0 {width} {height + 20}" width="100%" role="img" '
             f'aria-label="{html.escape(label)} by week">']
    for i, (week, value) in enumerate(series):
        x = pad + i * slot + slot * 0.15
        w = slot * 0.7
        if value is None:
            parts.append(f'<rect x="{x:.1f}" y="{height - 2}" width="{w:.1f}" height="2" fill="var(--empty)"/>')
        else:
            h = max(1.0, (value / top) * (height - 20))
            parts.append(f'<rect x="{x:.1f}" y="{height - h:.1f}" width="{w:.1f}" height="{h:.1f}" '
                         f'fill="var(--bar)"><title>{week}: {_fmt(value)}</title></rect>')
            parts.append(f'<text x="{x + w / 2:.1f}" y="{height - h - 4:.1f}" text-anchor="middle">'
                         f'{_fmt(value)}</text>')
        parts.append(f'<text x="{x + w / 2:.1f}" y="{height + 14}" text-anchor="middle">{week:%b %d}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _table(header: Sequence[str], body: Sequence[Sequence[str]]) -> str:
    head = "".join(f"<th>{html.escape(h)}</th>" for h in header)
    rows = "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>" for row in body)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'


def _weekly_table(report: Report, item: int) -> str:
    weeks = report.window.weeks()
    rows = _rows(report, item, "all")
    measures = sorted({r.measure for r in rows})
    if not measures:
        return "<p class=\"meta\">No data in this window.</p>"
    values: Dict[Tuple[str, date], Optional[float]] = {(r.measure, r.week): r.value for r in rows}
    body = [[m] + [_fmt(values.get((m, w))) for w in weeks] for m in measures]
    return _table(["measure"] + [f"{w:%b %d}" for w in weeks], body)


def _split_table(report: Report, item: Item, dimension: str) -> str:
    weeks = report.window.weeks()
    rows = [r for r in _rows(report, item.number, dimension) if r.measure == item.headline]
    groups = sorted({r.group for r in rows})
    if not groups:
        return ""
    values = {(r.group, r.week): r.value for r in rows}
    body = [[g] + [_fmt(values.get((g, w))) for w in weeks] for g in groups]
    return (f"<p class=\"meta\">{html.escape(item.headline)} by {dimension}</p>"
            + _table([dimension] + [f"{w:%b %d}" for w in weeks], body))


def _recurring(report: Report) -> str:
    body = [[d.text_hash, d.repository, str(d.trees), str(d.asks), d.salt_epoch] for d in report.recurring]
    note = (f"<p class=\"meta\">{report.repeat_asks} repeat asks (an ask matching an earlier ask in its own "
            "Session tree). Run <code>explain &lt;hash&gt;</code> on the host that collected an ask to read it; "
            "the text never leaves that host.</p>")
    if not body:
        return note + "<p class=\"meta\">No recurring decisions in this window.</p>"
    return note + _table(["ask hash", "repository", "Session trees", "asks", "epoch"], body)


def _stop_reasons_by_source(report: Report) -> str:
    weeks = report.window.weeks()
    rows = _rows(report, 11, "source")
    values = {(r.group, r.measure, r.week): r.value for r in rows}
    keys = sorted({(r.group, r.measure) for r in rows}, key=lambda k: (k[0], k[1] != "labeled", k[1]))
    body = [[g, "n" if m == "labeled" else m[len("stop."):]] + [_fmt(values.get((g, m, w))) for w in weeks]
            for g, m in keys]
    return ("<p class=\"meta\">Stop reasons by source</p>"
            + _table(["source", "reason"] + [f"{w:%b %d}" for w in weeks], body))


def render_html(report: Report, split_by: str = "host") -> str:
    coverage = "no expected sources" if report.coverage is None else f"{report.coverage:.0%}"
    out = ["<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
           "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">",
           "<title>Agent autonomy report</title>", f"<style>{CSS}</style></head><body>",
           "<h1>Agent autonomy report</h1>",
           f"<p class=\"meta\">{report.window.start} to {report.window.end}, by week. "
           f"Coverage of expected hosts and sources: {coverage}.</p>"]
    for item in ITEMS:
        if item.number in OPTIONAL_ITEMS and not _rows(report, item.number, "all"):
            continue
        out.append(f"<h2>{item.number}. {html.escape(item.title)}</h2>")
        out.append(f"<p class=\"q\">{html.escape(item.question)}</p>")
        if item.number == 6:
            out.append(_recurring(report))
            continue
        out.append(_chart(_series(report, item.number, item.headline), f"{item.title}: {item.unit}"))
        out.append(_weekly_table(report, item.number))
        if item.number == 11:
            out.append(_stop_reasons_by_source(report))
            continue
        if split_by != "all":
            out.append(_split_table(report, item, split_by))
    out.append("</body></html>\n")
    return "\n".join(out)


# --- CSV ---------------------------------------------------------------------------


def _csv(header: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def metrics_csv(report: Report) -> str:
    return _csv(["item", "week", "dimension", "group", "measure", "value"],
                [[r.item, r.week.isoformat(), r.dimension, r.group, r.measure, "" if r.value is None else r.value]
                 for r in report.rows])


def recurring_csv(report: Report) -> str:
    return _csv(["text_hash", "repository", "salt_epoch", "session_trees", "asks"],
                [[d.text_hash, d.repository, d.salt_epoch, d.trees, d.asks] for d in report.recurring])


def table_csv(db_path: Path, table: str) -> str:
    db = sqlite3.connect(readonly_uri(db_path), uri=True)
    try:
        cursor = db.execute(f"SELECT * FROM {table} ORDER BY 1, 2")
        return _csv([d[0] for d in cursor.description], cursor.fetchall())
    finally:
        db.close()


def write_report(report: Report, db_path: Path, out_dir: Path, split_by: str = "host") -> List[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "report.html": render_html(report, split_by),
        "metrics.csv": metrics_csv(report),
        "recurring_decisions.csv": recurring_csv(report),
        **{f"{table}.csv": table_csv(db_path, table) for table in EXPORTED_TABLES},
    }
    written = []
    for name, text in files.items():
        path = out_dir / name
        path.write_bytes(text.encode("utf-8"))
        written.append(path)
    return written
