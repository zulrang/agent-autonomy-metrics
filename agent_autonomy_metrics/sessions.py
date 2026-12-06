"""Contributing records become Sessions, and Sessions form Session trees (ADR-0009, ADR-0023, ADR-0032).

Pure functions over snapshot records: no I/O.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

from .model import (
    Ask,
    AskType,
    Assignment,
    Event,
    GhPost,
    Intervention,
    InterventionKind,
    PermissionRequest,
    SessionRecord,
    SessionRef,
    SessionRole,
    SessionSummary,
    SourceKind,
    Tokens,
    Turn,
)

SessionKey = str


def session_key(host_label: str, ref: SessionRef) -> SessionKey:
    return "/".join((host_label, ref.source.value, ref.source_label or "", ref.native_id))


@dataclass(frozen=True)
class Session:
    """One Session, combined from one or more contributing records."""

    key: SessionKey
    host_label: str
    sources: Tuple[SourceKind, ...]
    source_labels: Tuple[Optional[str], ...]  # of every contributing record, in the order of `sources`
    primary: SessionRecord
    role: SessionRole
    parent_key: Optional[SessionKey]
    continues_key: Optional[SessionKey]
    tree_key: SessionKey
    is_orchestrator: bool
    started_at: datetime
    ended_at: datetime
    repository: Optional[str]
    branch_hashes: Tuple[str, ...]
    events: Tuple[Event, ...]
    turns: Tuple[Turn, ...]
    tokens: Tokens
    cost_usd: Optional[float]
    pr_refs: Tuple[str, ...]
    commit_shas: Tuple[str, ...]
    gh_posts: Tuple[GhPost, ...]
    summary: SessionSummary


@dataclass(frozen=True)
class _Combined:
    role: SessionRole
    parent: Optional[SessionRef]
    continues: Optional[SessionRef]
    started_at: datetime
    ended_at: datetime
    repository: Optional[str]
    branch_hashes: Tuple[str, ...]
    events: Tuple[Event, ...]
    turns: Tuple[Turn, ...]
    tokens: Tokens
    cost_usd: Optional[float]
    pr_refs: Tuple[str, ...]
    commit_shas: Tuple[str, ...]
    gh_posts: Tuple[GhPost, ...]


def summarize(events: Tuple[Event, ...], turns: Tuple[Turn, ...]) -> SessionSummary:
    interventions: Dict[str, int] = {}
    asks: Dict[str, int] = {}
    permissions: Dict[str, int] = {}
    assignment = None
    for event in events:
        if isinstance(event, Assignment):
            assignment = event.responder
        elif isinstance(event, Intervention):
            key = f"{event.kind.value}.{event.responder.value}"
            interventions[key] = interventions.get(key, 0) + 1
        elif isinstance(event, Ask):
            key = f"{event.ask_type.value}.{event.responder.value}"
            asks[key] = asks.get(key, 0) + 1
        elif isinstance(event, PermissionRequest):
            key = f"{event.outcome.value}.{event.responder.value}"
            permissions[key] = permissions.get(key, 0) + 1
    active = sum((t.ended_at - t.started_at).total_seconds() for t in turns)
    return SessionSummary(assignment, interventions, asks, permissions, len(turns),
                          sum(t.tool_calls for t in turns), round(active, 3))


def _input_event(event: Event) -> bool:
    return isinstance(event, (Assignment, Intervention))


def _join_events(provider: SessionRecord, t3: SessionRecord) -> Tuple[Event, ...]:
    """Pick each kind of event from the contributing record that knows it best (ADR-0009, ADR-0010).

    - Inputs (Assignment, Interventions): T3 Code, which records who supplied them.
    - Structured asks: T3 Code when it recorded any, else the transcript.
    - Permission requests: the transcript when it recorded any, because its
      `permissionDecision.source` says whether a rule or a person decided;
      else T3 Code.
    - Plain-text asks: the transcript, the only record holding the assistant's text.
    """
    def pick(primary, fallback, wanted):
        chosen = [e for e in primary.events if wanted(e)]
        return chosen or [e for e in fallback.events if wanted(e)]

    structured = lambda e: isinstance(e, Ask) and e.ask_type is AskType.STRUCTURED
    plain = lambda e: isinstance(e, Ask) and e.ask_type is AskType.PLAIN_TEXT
    inputs = sorted((e for e in t3.events if _input_event(e)), key=lambda e: e.at)
    events = [
        *inputs,
        *pick(t3, provider, structured),
        *pick(provider, t3, lambda e: isinstance(e, PermissionRequest)),
        *[_answered_by_next_input(e, inputs) for e in provider.events if plain(e)],
    ]
    return tuple(sorted(events, key=lambda e: e.at))


def _join_summaries(provider: SessionRecord, t3: SessionRecord) -> SessionSummary:
    """The counters of a joined Session when its records hold no events (`counts-only`).
    Each counter comes from the record `_join_events` takes that kind of event from."""
    p, t = provider.summary, t3.summary
    structured_of = lambda summary: {k: n for k, n in summary.asks.items() if k.startswith("structured.")}
    structured = structured_of(t) or structured_of(p)
    plain = {k: n for k, n in p.asks.items() if k.startswith("plain_text.")}
    permissions = p.permission_requests or t.permission_requests
    work = p if p.turns else t
    return SessionSummary(t.assignment_responder, dict(t.interventions), {**structured, **plain},
                          dict(permissions), work.turns, work.tool_calls, work.active_seconds)


def _answered_by_next_input(ask: Ask, inputs: List[Event]) -> Ask:
    """The transcript can't say who answered its plain-text ask; T3 Code's first
    input after it that resolves the Stop does (ADR-0010, ADR-0024).

    Assignments and steers resolve no Stop and are passed over. An interrupt
    means the agent ran again, so something unrecorded resolved the ask, and
    the responder stays unknown.
    """
    for event in (e for e in inputs if e.at >= ask.at):
        if not isinstance(event, Intervention) or event.kind is InterventionKind.STEER:
            continue
        if event.kind is InterventionKind.INTERRUPT:
            return ask
        return Ask(ask.at, ask.ask_type, ask.text_hash, ask.length, ask.classifier_version, event.responder,
                   event.at)
    return ask


def _merge_pair(provider: SessionRecord, t3: SessionRecord) -> _Combined:
    role, parent = (t3.role, t3.parent) if t3.role is not SessionRole.UNKNOWN else (provider.role, provider.parent)
    return _Combined(
        role=role,
        parent=parent,
        continues=t3.continues or provider.continues,
        started_at=min(provider.started_at, t3.started_at),
        ended_at=max(provider.ended_at, t3.ended_at),
        repository=provider.repository or t3.repository,
        branch_hashes=tuple(sorted({h for h in (provider.branch_hash, t3.branch_hash) if h})),
        events=_join_events(provider, t3),
        turns=provider.turns or t3.turns,
        tokens=provider.tokens,
        cost_usd=provider.cost_usd if provider.cost_usd is not None else t3.cost_usd,
        pr_refs=tuple(sorted({*provider.pr_refs, *t3.pr_refs})),
        commit_shas=tuple(sorted({*provider.commit_shas, *t3.commit_shas})),
        gh_posts=provider.gh_posts + t3.gh_posts,
    )


def _single(record: SessionRecord) -> _Combined:
    return _Combined(
        role=record.role,
        parent=record.parent,
        continues=record.continues,
        started_at=record.started_at,
        ended_at=record.ended_at,
        repository=record.repository,
        branch_hashes=(record.branch_hash,) if record.branch_hash else (),
        events=record.events,
        turns=record.turns,
        tokens=record.tokens,
        cost_usd=record.cost_usd,
        pr_refs=record.pr_refs,
        commit_shas=record.commit_shas,
        gh_posts=record.gh_posts,
    )


def combine(records: Iterable[SessionRecord]) -> List[Session]:
    """Join contributing records, resolve parent links, and assign Session trees."""
    by_key: Dict[SessionKey, SessionRecord] = {session_key(r.host_label, r.ref): r for r in records}
    alias: Dict[SessionKey, SessionKey] = {k: k for k in by_key}
    partner: Dict[SessionKey, SessionKey] = {}
    for key, record in by_key.items():
        if record.provider_ref is None:
            continue
        provider_key = session_key(record.host_label, record.provider_ref)
        if provider_key in by_key and provider_key not in partner:
            alias[key] = provider_key
            partner[provider_key] = key

    parts: Dict[SessionKey, _Combined] = {}
    for key, record in by_key.items():
        if alias[key] != key:
            continue
        joined = partner.get(key)
        parts[key] = _merge_pair(record, by_key[joined]) if joined else _single(record)

    def resolve(host: str, ref: Optional[SessionRef]) -> Optional[SessionKey]:
        if ref is None:
            return None
        key = session_key(host, ref)
        return alias.get(key)

    parent_of: Dict[SessionKey, Optional[SessionKey]] = {}
    continues_of: Dict[SessionKey, Optional[SessionKey]] = {}
    for key, part in parts.items():
        host = by_key[key].host_label
        parent_of[key] = resolve(host, part.parent)
        continues_of[key] = resolve(host, part.continues)

    def tree_of(key: SessionKey) -> SessionKey:
        """Follow up-links to the root. Links that loop back form a cycle with no
        natural root, so the cycle's smallest key roots it: every member, and every
        Session below the cycle, then reaches the same tree whichever key it starts from."""
        path = [key]
        position = {key: 0}
        while True:
            up = parent_of[path[-1]] or continues_of[path[-1]]
            if up is None or up not in parts:
                return path[-1]
            if up in position:
                return min(path[position[up]:])
            position[up] = len(path)
            path.append(up)

    orchestrators = {parent for key, parent in parent_of.items()
                     if parent is not None and parts[key].role is SessionRole.DELEGATE}

    sessions = []
    for key, part in sorted(parts.items()):
        primary = by_key[key]
        contributing = (primary,) + ((by_key[partner[key]],) if key in partner else ())
        sessions.append(Session(
            key=key,
            host_label=primary.host_label,
            sources=tuple(r.source for r in contributing),
            source_labels=tuple(r.source_label for r in contributing),
            primary=primary,
            role=part.role,
            parent_key=parent_of[key],
            continues_key=continues_of[key],
            tree_key=tree_of(key),
            is_orchestrator=key in orchestrators,
            started_at=part.started_at,
            ended_at=part.ended_at,
            repository=part.repository,
            branch_hashes=part.branch_hashes,
            events=part.events,
            turns=part.turns,
            tokens=part.tokens,
            cost_usd=part.cost_usd,
            pr_refs=part.pr_refs,
            commit_shas=part.commit_shas,
            gh_posts=part.gh_posts,
            summary=(summarize(part.events, part.turns) if part.events or part.turns
                     else _join_summaries(primary, by_key[partner[key]]) if key in partner
                     else primary.summary),
        ))
    return sessions
