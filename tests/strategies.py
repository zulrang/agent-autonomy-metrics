"""Hypothesis strategies for valid domain values."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hypothesis import strategies as st

from agent_autonomy_metrics.model import (
    SESSION_SOURCES,
    Ask,
    AskType,
    Assignment,
    Comment,
    CommentKind,
    Finding,
    FindingOutcome,
    GhPost,
    Intervention,
    InterventionKind,
    PermissionOutcome,
    PermissionRequest,
    PrivacyLevel,
    PrRecord,
    PrState,
    Responder,
    RunRecord,
    SessionRecord,
    SessionRef,
    SessionRole,
    Severity,
    SourceKind,
    SourceRun,
    SourceStatus,
    Tokens,
    Turn,
    Waits,
)
from agent_autonomy_metrics.sessions import summarize

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)

times = st.integers(min_value=0, max_value=400 * 86400 * 1000).map(lambda ms: BASE + timedelta(milliseconds=ms))
host_labels = st.from_regex(r"\A[a-z][a-z0-9-]{0,15}\Z")
native_ids = st.from_regex(r"\A[a-z0-9][a-z0-9-]{0,20}\Z")
hashes = st.from_regex(r"\A[0-9a-f]{16}\Z")
repos = st.one_of(st.from_regex(r"\A[a-z][a-z0-9-]{0,8}/[a-z][a-z0-9-]{0,8}\Z"), hashes.map(lambda h: "h:" + h))
gh_repos = st.from_regex(r"\A[a-z][a-z0-9-]{0,8}/[a-z][a-z0-9-]{0,8}\Z")
responders = st.sampled_from(list(Responder))
session_sources = st.sampled_from(sorted(SESSION_SOURCES, key=lambda k: k.value))


@st.composite
def asks(draw):
    at = draw(times)
    ask_type = draw(st.sampled_from(list(AskType)))
    answered = draw(st.booleans())
    responder = draw(responders) if answered else Responder.UNKNOWN
    if ask_type is AskType.STRUCTURED and draw(st.booleans()):
        return Ask(at, ask_type, None, 0, None, responder,
                   at + timedelta(seconds=draw(st.integers(0, 9999))) if answered else None)
    return Ask(at, ask_type, draw(hashes), draw(st.integers(0, 5000)),
               1 if ask_type is AskType.PLAIN_TEXT else None, responder,
               at + timedelta(seconds=draw(st.integers(0, 9999))) if answered else None)


events = st.one_of(
    st.builds(Assignment, times, responders),
    st.builds(Intervention, times, st.sampled_from(list(InterventionKind)), responders),
    asks(),
    st.builds(PermissionRequest, times, st.sampled_from(["Bash", "Edit", "terminal"]),
              st.sampled_from(list(PermissionOutcome)), responders, st.none() | times),
)


@st.composite
def turns(draw):
    start = draw(times)
    seconds = draw(st.integers(0, 3600))
    inference = draw(st.integers(0, seconds * 1000)) / 1000
    tool = draw(st.integers(0, seconds * 1000 - round(inference * 1000))) / 1000
    waits = draw(st.none() | st.just(Waits(inference, tool)))
    return Turn(start, start + timedelta(seconds=seconds), draw(st.integers(0, 50)),
                draw(st.none() | st.integers(0, 10**6)), draw(st.none() | st.integers(0, 10**6)), waits)


@st.composite
def session_records(draw, host_label=None, source=None, native_id=None, collected_at=None):
    level = draw(st.sampled_from(list(PrivacyLevel)))
    counts_only = level is PrivacyLevel.COUNTS_ONLY
    started = draw(times)
    ended = started + timedelta(seconds=draw(st.integers(0, 86400)))
    evs = () if counts_only else tuple(sorted(draw(st.lists(events, max_size=6)), key=lambda e: e.at))
    trs = () if counts_only else tuple(draw(st.lists(turns(), max_size=4)))
    role = draw(st.sampled_from(list(SessionRole)))
    parent = None
    if role in (SessionRole.DELEGATE, SessionRole.SUBAGENT) or (
            role is SessionRole.UNKNOWN and draw(st.booleans())):
        parent = SessionRef(draw(session_sources), draw(native_ids))
    return SessionRecord(
        host_label=host_label or draw(host_labels),
        source=source or draw(session_sources),
        source_label=draw(st.none() | st.sampled_from(["default", "work"])),
        native_id=native_id or draw(native_ids),
        collected_at=collected_at or draw(times),
        privacy_level=level,
        salt_epoch=draw(st.from_regex(r"\A[0-9a-f]{8}\Z")),
        started_at=started,
        ended_at=ended,
        repository=draw(st.none() | repos),
        branch_hash=None if counts_only else draw(st.none() | hashes),
        role=role,
        parent=parent,
        continues=draw(st.none() | st.builds(SessionRef, session_sources, native_ids)),
        provider_ref=draw(st.none() | st.builds(SessionRef, session_sources, native_ids)),
        segments=draw(st.integers(1, 5)),
        end_reason=draw(st.none() | st.sampled_from(["user_exit", "compression", "error"])),
        errors=draw(st.integers(0, 3)),
        cost_usd=draw(st.none() | st.floats(0, 100, allow_nan=False)),
        tokens=Tokens(*draw(st.tuples(*[st.integers(0, 10**7)] * 4))),
        pr_refs=tuple(draw(st.lists(st.builds(lambda r, n: f"{r}#{n}", gh_repos, st.integers(1, 999)),
                                    max_size=2, unique=True))),
        commit_shas=() if counts_only else tuple(draw(st.lists(st.from_regex(r"\A[0-9a-f]{7,40}\Z"),
                                                               max_size=2, unique=True))),
        gh_posts=() if counts_only else tuple(draw(st.lists(
            st.builds(GhPost, times, st.none() | st.just("example-org/x#1"),
                      st.lists(st.from_regex(r"\A(issue_comment|review|review_comment):[0-9]{1,9}\Z"),
                               max_size=2).map(tuple)), max_size=2))),
        events=evs,
        turns=trs,
        summary=summarize(evs, trs),
    )


@st.composite
def pr_records(draw, host_label=None, number=None, collected_at=None):
    state = draw(st.sampled_from(list(PrState)))
    created = draw(times)
    closed = None if state is PrState.OPEN else created + timedelta(hours=draw(st.integers(0, 500)))
    comments = tuple(
        Comment(str(i + 1), draw(st.sampled_from(list(CommentKind))), draw(times),
                draw(st.none() | st.sampled_from(["APPROVED", "COMMENTED"])), bot, bot and draw(st.booleans()),
                marker, draw(st.none() | st.sampled_from(["claude-code", "codex"])) if marker else None)
        for i, (bot, marker) in enumerate(draw(st.lists(st.tuples(st.booleans(), st.booleans()), max_size=4))))
    findings = []
    for i in range(draw(st.integers(0, 3))):
        outcome = draw(st.sampled_from(list(FindingOutcome)))
        at = draw(times)
        findings.append(Finding(f"bug-{i}", draw(st.sampled_from(list(Severity))), at, outcome,
                                at + timedelta(minutes=5) if outcome is FindingOutcome.FIXED else None))
    return PrRecord(
        host_label=host_label or draw(host_labels),
        repository=draw(gh_repos),
        number=number or draw(st.integers(1, 9999)),
        collected_at=collected_at or draw(times),
        state=state,
        created_at=created,
        closed_at=closed,
        merged_at=closed if state is PrState.MERGED else None,
        head_branch_hash=draw(st.none() | hashes),
        head_sha=draw(st.none() | st.from_regex(r"\A[0-9a-f]{40}\Z")),
        comments=comments,
        findings=tuple(findings),
    )


@st.composite
def run_records(draw, host_label=None, collected_at=None):
    at = collected_at or draw(times)
    runs = []
    for kind in draw(st.lists(st.sampled_from(list(SourceKind)), max_size=3)):
        ok = draw(st.booleans())
        runs.append(SourceRun(kind, None, SourceStatus.OK if ok else SourceStatus.ERROR,
                              None if ok else "OSError"))
    return RunRecord(host_label or draw(host_labels), at, at - timedelta(days=draw(st.integers(0, 30))),
                     tuple(runs))


records = st.one_of(session_records(), pr_records(), run_records())
