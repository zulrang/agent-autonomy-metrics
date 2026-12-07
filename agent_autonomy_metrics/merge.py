"""Rebuild the SQLite store from batch files (ADR-0019).

The database is disposable: every merge deletes it and builds it again from
the batches, which stay the source of truth.
"""
from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .batch import BatchLine, batch_date, batch_files, read_batch
from .label_store import STOP_LABELS_TABLE, copy_labels
from .linking import attribute_all, link_pr
from .model import (
    Ask,
    Assignment,
    Intervention,
    PermissionRequest,
    PrRecord,
    Record,
    RunRecord,
    SessionRecord,
    format_time,
)
from .sessions import Session, combine

SCHEMA = """
CREATE TABLE sessions (
  session_key TEXT PRIMARY KEY, tree_key TEXT NOT NULL, host_label TEXT NOT NULL, source TEXT NOT NULL,
  contributing_sources TEXT NOT NULL, contributing_source_labels TEXT NOT NULL, source_label TEXT, native_id TEXT NOT NULL, role TEXT NOT NULL,
  parent_key TEXT, continues_key TEXT, is_orchestrator INTEGER NOT NULL, started_at TEXT NOT NULL,
  ended_at TEXT NOT NULL, repository TEXT, salt_epoch TEXT NOT NULL, privacy_level TEXT NOT NULL,
  segments INTEGER NOT NULL, end_reason TEXT, errors INTEGER NOT NULL, cost_usd REAL,
  input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, cache_read_tokens INTEGER NOT NULL,
  cache_write_tokens INTEGER NOT NULL, assignment_responder TEXT, turns INTEGER NOT NULL,
  tool_calls INTEGER NOT NULL, active_seconds REAL NOT NULL, collected_at TEXT NOT NULL
);
CREATE TABLE session_counts (
  session_key TEXT NOT NULL, family TEXT NOT NULL, kind TEXT NOT NULL, responder TEXT NOT NULL, n INTEGER NOT NULL
);
CREATE TABLE events (
  session_key TEXT NOT NULL, seq INTEGER NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL, subkind TEXT,
  responder TEXT, text_hash TEXT, length INTEGER, classifier_version INTEGER, tool TEXT, resolved_at TEXT,
  PRIMARY KEY (session_key, seq)
);
CREATE TABLE turns (
  session_key TEXT NOT NULL, seq INTEGER NOT NULL, started_at TEXT NOT NULL, ended_at TEXT NOT NULL,
  tool_calls INTEGER NOT NULL, input_tokens INTEGER, output_tokens INTEGER, inference_seconds REAL,
  tool_seconds REAL, PRIMARY KEY (session_key, seq)
);
CREATE TABLE prs (
  pr_key TEXT PRIMARY KEY, host_label TEXT NOT NULL, repository TEXT NOT NULL, number INTEGER NOT NULL,
  state TEXT NOT NULL, created_at TEXT NOT NULL, closed_at TEXT, merged_at TEXT, head_sha TEXT,
  collected_at TEXT NOT NULL
);
CREATE TABLE findings (
  pr_key TEXT NOT NULL, bug_id TEXT NOT NULL, severity TEXT NOT NULL, created_at TEXT NOT NULL,
  outcome TEXT NOT NULL, fixed_at TEXT, PRIMARY KEY (pr_key, bug_id)
);
CREATE TABLE comments (
  pr_key TEXT NOT NULL, comment_id TEXT NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL,
  review_state TEXT, author_is_bot INTEGER NOT NULL, is_bugbot INTEGER NOT NULL, attribution TEXT,
  evidence TEXT, agent_id TEXT, PRIMARY KEY (pr_key, kind, comment_id)
);
CREATE TABLE links (
  pr_key TEXT NOT NULL, tree_key TEXT NOT NULL, link_method TEXT NOT NULL, PRIMARY KEY (pr_key, tree_key)
);
CREATE TABLE runs (
  host_label TEXT NOT NULL, collected_at TEXT NOT NULL, since TEXT NOT NULL, kind TEXT NOT NULL,
  label TEXT, status TEXT NOT NULL, error TEXT
);
"""


@dataclass(frozen=True)
class Snapshot:
    """The latest snapshot of every record key across all batches."""

    sessions: Tuple[SessionRecord, ...]
    prs: Tuple[PrRecord, ...]
    runs: Tuple[RunRecord, ...]


def _rank(line: BatchLine) -> Tuple[object, ...]:
    return (line.record.collected_at, batch_date(line.path), line.line)


def latest_records(lines: Iterable[BatchLine]) -> Snapshot:
    """Latest `collected_at` wins and replaces earlier versions whole (ADR-0019)."""
    best: Dict[Tuple[str, ...], BatchLine] = {}
    for line in lines:
        record = line.record
        key = ("pr", record.native_id) if isinstance(record, PrRecord) else record.key
        current = best.get(key)
        if current is None or _rank(line) > _rank(current):
            best[key] = line
    records: List[Record] = [line.record for _, line in sorted(best.items())]
    return Snapshot(
        tuple(r for r in records if isinstance(r, SessionRecord)),
        tuple(r for r in records if isinstance(r, PrRecord)),
        tuple(r for r in records if isinstance(r, RunRecord)),
    )


def read_all(destination_dir: Path) -> Snapshot:
    lines: List[BatchLine] = []
    for path in batch_files(destination_dir):
        lines.extend(read_batch(path))
    return latest_records(lines)


def _t(value):
    return None if value is None else format_time(value)


def _event_row(key: str, seq: int, event) -> Tuple[object, ...]:
    if isinstance(event, Assignment):
        return (key, seq, _t(event.at), "assignment", None, event.responder.value, None, None, None, None, None)
    if isinstance(event, Intervention):
        return (key, seq, _t(event.at), "intervention", event.kind.value, event.responder.value,
                None, None, None, None, None)
    if isinstance(event, Ask):
        return (key, seq, _t(event.at), "ask", event.ask_type.value, event.responder.value, event.text_hash,
                event.length, event.classifier_version, None, _t(event.answered_at))
    if isinstance(event, PermissionRequest):
        return (key, seq, _t(event.at), "permission_request", event.outcome.value, event.responder.value,
                None, None, None, event.tool, _t(event.decided_at))
    raise TypeError(event)


def _write_session(db: sqlite3.Connection, s: Session) -> None:
    p = s.primary
    summary = s.summary
    db.execute("INSERT INTO sessions VALUES (" + ",".join("?" * 30) + ")", (
        s.key, s.tree_key, s.host_label, p.source.value, ",".join(k.value for k in s.sources),
        json.dumps(list(s.source_labels)), p.source_label,
        p.native_id, s.role.value, s.parent_key, s.continues_key, int(s.is_orchestrator), _t(s.started_at),
        _t(s.ended_at), s.repository, p.salt_epoch, p.privacy_level.value, p.segments, p.end_reason, p.errors,
        s.cost_usd, s.tokens.input, s.tokens.output, s.tokens.cache_read, s.tokens.cache_write,
        None if summary.assignment_responder is None else summary.assignment_responder.value,
        summary.turns, summary.tool_calls, summary.active_seconds,
        _t(p.collected_at)))
    for family, counts in (("intervention", summary.interventions), ("ask", summary.asks),
                           ("permission_request", summary.permission_requests)):
        for name, n in sorted(counts.items()):
            kind, responder = name.split(".", 1)
            db.execute("INSERT INTO session_counts VALUES (?,?,?,?,?)", (s.key, family, kind, responder, n))
    db.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   [_event_row(s.key, i, e) for i, e in enumerate(s.events)])
    db.executemany("INSERT INTO turns VALUES (?,?,?,?,?,?,?,?,?)",
                   [(s.key, i, _t(t.started_at), _t(t.ended_at), t.tool_calls, t.input_tokens, t.output_tokens,
                     None if t.waits is None else t.waits.inference_seconds,
                     None if t.waits is None else t.waits.tool_seconds)
                    for i, t in enumerate(s.turns)])


def build_database(snapshot: Snapshot, db_path: Path, labels_path: Optional[Path] = None) -> List[Session]:
    """`labels_path` is the stop-label store (ADR-0045); its rows are copied in when given."""
    sessions = combine(snapshot.sessions)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_name(db_path.name + ".building")
    if tmp.exists():
        tmp.unlink()
    db = sqlite3.connect(str(tmp))
    try:
        db.executescript(SCHEMA + STOP_LABELS_TABLE)
        for session in sessions:
            _write_session(db, session)
        attributions = attribute_all(snapshot.prs, sessions)
        for pr in snapshot.prs:
            db.execute("INSERT INTO prs VALUES (?,?,?,?,?,?,?,?,?,?)", (
                pr.native_id, pr.host_label, pr.repository, pr.number, pr.state.value, _t(pr.created_at),
                _t(pr.closed_at), _t(pr.merged_at), pr.head_sha, _t(pr.collected_at)))
            for f in pr.findings:
                db.execute("INSERT INTO findings VALUES (?,?,?,?,?,?)", (
                    pr.native_id, f.bug_id, f.severity.value, _t(f.created_at), f.outcome.value, _t(f.fixed_at)))
            for c in pr.comments:
                a = attributions.get((pr.native_id, c.kind.value, c.comment_id))
                db.execute("INSERT INTO comments VALUES (?,?,?,?,?,?,?,?,?,?)", (
                    pr.native_id, c.comment_id, c.kind.value, _t(c.created_at), c.review_state,
                    int(c.author_is_bot), int(c.is_bugbot),
                    None if a is None else ("agent" if a.is_agent else "human"),
                    None if a is None or a.evidence is None else a.evidence.value,
                    None if a is None else a.agent_id))
            for link in link_pr(pr, sessions):
                db.execute("INSERT INTO links VALUES (?,?,?)", (link.pr_key, link.tree_key, link.method.value))
        for run in snapshot.runs:
            for src in run.sources:
                db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", (
                    run.host_label, _t(run.collected_at), _t(run.since), src.kind.value, src.label,
                    src.status.value, src.error))
        if labels_path is not None:
            copy_labels(db, labels_path)
        db.commit()
    finally:
        db.close()
    os.replace(str(tmp), str(db_path))
    return sessions


def merge(destination_dir: Path, db_path: Path, labels_path: Optional[Path] = None) -> List[Session]:
    return build_database(read_all(destination_dir), db_path, labels_path)
