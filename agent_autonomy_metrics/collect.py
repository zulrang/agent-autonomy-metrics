"""The collector run: read each enabled source, write one batch (ADR-0005, ADR-0019, ADR-0021).

Source readers return `SourceResult`s holding raw facts. This module turns
them into snapshot records, which is the only place raw paths and branch
names are hashed or dropped, and the only place the privacy level applies.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from .batch import PruneResult, prune_batches, write_batch
from .config import Config, HostKind, SourceConfig, SqliteOptions
from .model import (
    Event,
    GhPost,
    PrivacyLevel,
    PrRecord,
    Record,
    RunRecord,
    SessionRecord,
    SessionRef,
    SessionRole,
    SourceKind,
    SourceRun,
    SourceStatus,
    Tokens,
    Turn,
    format_time,
    parse_time,
)
from .privacy import Hasher, Salt, load_salt, repository_identity
from .sessions import summarize

WATERMARK_FILE = "watermarks.json"


@dataclass(frozen=True)
class CollectedSession:
    """One Session as a source reader saw it. `cwd`, `remote_url` and `branch`
    are raw and stay in memory: `to_record` hashes or drops them."""

    source: SourceKind
    native_id: str
    started_at: datetime
    ended_at: datetime
    role: SessionRole
    cwd: Optional[str] = None
    remote_url: Optional[str] = None
    branch: Optional[str] = None
    parent: Optional[SessionRef] = None
    continues: Optional[SessionRef] = None
    provider_ref: Optional[SessionRef] = None
    segments: int = 1
    end_reason: Optional[str] = None
    errors: int = 0
    cost_usd: Optional[float] = None
    tokens: Tokens = field(default_factory=Tokens)
    pr_refs: Tuple[str, ...] = ()
    commit_shas: Tuple[str, ...] = ()
    gh_posts: Tuple[GhPost, ...] = ()
    events: Tuple[Event, ...] = ()
    turns: Tuple[Turn, ...] = ()


@dataclass(frozen=True)
class SourceResult:
    sessions: Tuple[CollectedSession, ...] = ()
    prs: Tuple[PrRecord, ...] = ()


@dataclass(frozen=True)
class CollectContext:
    """What a source reader may use. `since` bounds the activity it returns."""

    since: datetime
    now: datetime
    salt: Hasher
    host_label: str
    sqlite: SqliteOptions


SourceReader = Callable[[SourceConfig, CollectContext], SourceResult]


def to_record(session: CollectedSession, *, source_label: Optional[str], config: Config, salt: Salt,
              collected_at: datetime) -> SessionRecord:
    events = tuple(sorted(session.events, key=lambda e: e.at))
    turns = tuple(sorted(session.turns, key=lambda t: t.started_at))
    summary = summarize(events, turns)
    counts_only = config.privacy_level is PrivacyLevel.COUNTS_ONLY
    return SessionRecord(
        host_label=config.host_label,
        source=session.source,
        source_label=source_label,
        native_id=session.native_id,
        collected_at=collected_at,
        privacy_level=config.privacy_level,
        salt_epoch=salt.epoch,
        started_at=session.started_at,
        ended_at=session.ended_at,
        repository=repository_identity(salt, cwd=session.cwd, remote_url=session.remote_url),
        branch_hash=None if counts_only or not session.branch else salt.hash_branch(session.branch),
        role=session.role,
        parent=session.parent,
        continues=session.continues,
        provider_ref=session.provider_ref,
        segments=session.segments,
        end_reason=session.end_reason,
        errors=session.errors,
        cost_usd=session.cost_usd,
        tokens=session.tokens,
        pr_refs=tuple(sorted(set(session.pr_refs))),
        commit_shas=() if counts_only else tuple(sorted(set(session.commit_shas))),
        gh_posts=() if counts_only else session.gh_posts,
        events=() if counts_only else events,
        turns=() if counts_only else turns,
        summary=summary,
    )


# --- watermarks ---------------------------------------------------------


def _watermark_path(config: Config) -> Path:
    return config.state_dir / WATERMARK_FILE


def load_watermarks(config: Config) -> Dict[str, datetime]:
    path = _watermark_path(config)
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {key: parse_time(value) for key, value in data.items()}


def save_watermarks(config: Config, marks: Mapping[str, datetime]) -> None:
    path = _watermark_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: format_time(v) for k, v in sorted(marks.items())}, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def window_start(config: Config, now: datetime, watermark: Optional[datetime]) -> datetime:
    """Backfill on the first run; afterwards the lookback, or the watermark if older (ADR-0021)."""
    earliest = now - timedelta(days=config.backfill_days)
    if watermark is None:
        return earliest
    return max(earliest, min(watermark, now - timedelta(days=config.lookback_days)))


def _latest_activity(result: SourceResult) -> Optional[datetime]:
    times = [s.ended_at for s in result.sessions] + [p.collected_at for p in result.prs]
    return max(times) if times else None


# --- the run ------------------------------------------------------------


@dataclass(frozen=True)
class CollectReport:
    batch: Path
    records: int
    sources: Tuple[SourceRun, ...]
    prune: Optional[PruneResult]


def run_collect(config: Config, readers: Mapping[SourceKind, SourceReader], *,
                now: Optional[datetime] = None, log: Callable[[str], None] = print) -> CollectReport:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    salt = load_salt(config, create=True)
    marks = load_watermarks(config)
    records: List[Record] = []
    runs: List[SourceRun] = []
    starts: List[datetime] = []
    for source in config.enabled_sources:
        reader = readers.get(source.kind)
        if reader is None:
            runs.append(SourceRun(source.kind, source.label, SourceStatus.ERROR, "unsupported source kind"))
            log(f"{source.display}: this version cannot read this source kind")
            continue
        since = window_start(config, now, marks.get(source.display))
        starts.append(since)
        ctx = CollectContext(since, now, salt, config.host_label, config.sqlite)
        try:
            result = reader(source, ctx)
            built = [to_record(s, source_label=source.label, config=config, salt=salt, collected_at=now)
                     for s in result.sessions]
        except Exception as exc:  # noqa: BLE001 - one broken source must not stop the others
            # The batch gets only the exception type: messages can hold local paths.
            runs.append(SourceRun(source.kind, source.label, SourceStatus.ERROR, type(exc).__name__))
            log(f"{source.display}: failed: {exc!r}")
            continue
        records.extend(built)
        records.extend(result.prs)
        runs.append(SourceRun(source.kind, source.label, SourceStatus.OK))
        latest = _latest_activity(result)
        if latest is not None:
            marks[source.display] = max(latest, marks.get(source.display, latest))
        log(f"{source.display}: {len(result.sessions)} sessions, {len(result.prs)} PRs since {format_time(since)}")
    run = RunRecord(config.host_label, now, min(starts, default=now), tuple(runs))
    batch = write_batch(config.destination_dir, config.host_label, now.date(), [*records, run])
    save_watermarks(config, marks)
    prune = None
    if config.host_kind is HostKind.MEMBER:
        prune = prune_batches(config.destination_dir, config.host_label, now.date())
        if prune.stale_since is not None:
            log(stale_pull_warning(prune))
    return CollectReport(batch, len(records), tuple(runs), prune)


def stale_pull_warning(prune: PruneResult) -> str:
    return (f"warning: central pull appears stale since {prune.stale_since.isoformat()}: "
            f"{len(prune.unreceipted_overdue)} batches older than 14 days have no pull receipt. "
            "They are kept until the central host pulls them.")


def stderr_log(message: str) -> None:
    print(message, file=sys.stderr)
