"""Domain types for snapshot records (ADR-0019) and their nested events.

Every type validates itself at construction, so a record that the domain
forbids cannot be built, written, or merged.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, Optional, Tuple, Union

SCHEMA_VERSION = 3
# Version 2 lets a structured ask have no text hash (ADR-0044).
# Version 3 gives a turn its inference and tool waits (ADR-0046).
KNOWN_SCHEMA_VERSIONS = frozenset({1, 2, 3})

HOST_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
KEYED_HASH_RE = re.compile(r"^[0-9a-f]{16}$")
AGENT_ID_RE = re.compile(r"^[a-z0-9-]+$")
SHA_PREFIX_RE = re.compile(r"^[0-9a-f]{7,40}$")


class SourceKind(str, Enum):
    CLAUDE_CODE = "claude_code"
    T3_CODE = "t3_code"
    HERMES = "hermes"
    CODEX = "codex"
    CURSOR_AGENT = "cursor_agent"
    GITHUB = "github"


SESSION_SOURCES = frozenset(SourceKind) - {SourceKind.GITHUB}


class Responder(str, Enum):
    HUMAN = "human"
    ORCHESTRATOR = "orchestrator"
    AUTOMATED = "automated"
    UNKNOWN = "unknown"


class SessionRole(str, Enum):
    ROOT = "root"
    DELEGATE = "delegate"
    SUBAGENT = "subagent"
    UNKNOWN = "unknown"


class InterventionKind(str, Enum):
    """Kinds of input a collector records after the Assignment.

    A permission decision is also an Intervention (GLOSSARY), but it is
    recorded once, as a PermissionRequest with its responder.
    """

    ANSWER = "answer"
    STEER = "steer"
    INTERRUPT = "interrupt"
    FOLLOW_UP = "follow_up"


class AskType(str, Enum):
    STRUCTURED = "structured"
    PLAIN_TEXT = "plain_text"


class PermissionOutcome(str, Enum):
    APPROVED = "approved"
    DENIED = "denied"
    UNKNOWN = "unknown"


class PrivacyLevel(str, Enum):
    METADATA = "metadata"
    COUNTS_ONLY = "counts-only"


class PrState(str, Enum):
    OPEN = "open"
    MERGED = "merged"
    CLOSED = "closed"


class CommentKind(str, Enum):
    ISSUE_COMMENT = "issue_comment"
    REVIEW = "review"
    REVIEW_COMMENT = "review_comment"


class FindingOutcome(str, Enum):
    FIXED = "fixed"
    DISMISSED = "dismissed"
    OPEN = "open"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    UNKNOWN = "unknown"


class SourceStatus(str, Enum):
    OK = "ok"
    ERROR = "error"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _utc(value: datetime, name: str) -> None:
    _require(isinstance(value, datetime), f"{name} must be a datetime")
    _require(value.tzinfo is not None and value.utcoffset().total_seconds() == 0,
             f"{name} must be timezone-aware UTC")


def _opt_utc(value: Optional[datetime], name: str) -> None:
    if value is not None:
        _utc(value, name)


def _non_negative(value: Union[int, float], name: str) -> None:
    _require(value >= 0, f"{name} must not be negative")


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0,
        second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


# --- references ---------------------------------------------------------


@dataclass(frozen=True)
class SessionRef:
    """Points at one contributing record on the same host."""

    source: SourceKind
    native_id: str
    source_label: Optional[str] = None

    def __post_init__(self) -> None:
        _require(self.source in SESSION_SOURCES, "a session ref needs a session source")
        _require(isinstance(self.native_id, str) and bool(self.native_id), "native_id must be non-empty text")


# --- interaction events (ADR-0011) --------------------------------------


@dataclass(frozen=True)
class Assignment:
    at: datetime
    responder: Responder

    def __post_init__(self) -> None:
        _utc(self.at, "assignment.at")


@dataclass(frozen=True)
class Intervention:
    at: datetime
    kind: InterventionKind
    responder: Responder

    def __post_init__(self) -> None:
        _utc(self.at, "intervention.at")


@dataclass(frozen=True)
class Ask:
    """An agent's request for input. Text is never stored, only its keyed hash."""

    at: datetime
    ask_type: AskType
    text_hash: Optional[str]  # None: the ask carried no question text to hash (ADR-0044)
    length: int
    classifier_version: Optional[int]
    responder: Responder
    answered_at: Optional[datetime]

    def __post_init__(self) -> None:
        _utc(self.at, "ask.at")
        _opt_utc(self.answered_at, "ask.answered_at")
        if self.text_hash is None:
            _require(self.ask_type is AskType.STRUCTURED and self.length == 0,
                     "only a structured ask with no text may lack a text hash")
        else:
            _require(KEYED_HASH_RE.match(self.text_hash) is not None, "ask.text_hash must be a keyed hash")
        _non_negative(self.length, "ask.length")
        _require((self.ask_type is AskType.PLAIN_TEXT) == (self.classifier_version is not None),
                 "plain-text asks, and only they, carry a classifier version")
        _require(self.answered_at is not None or self.responder is Responder.UNKNOWN,
                 "an unanswered ask has an unknown responder")


@dataclass(frozen=True)
class PermissionRequest:
    at: datetime
    tool: str
    outcome: PermissionOutcome
    responder: Responder
    decided_at: Optional[datetime]

    def __post_init__(self) -> None:
        _utc(self.at, "permission_request.at")
        _opt_utc(self.decided_at, "permission_request.decided_at")


Event = Union[Assignment, Intervention, Ask, PermissionRequest]


@dataclass(frozen=True)
class Waits:
    """Where a turn's wall-clock time went (ADR-0046): waiting on model inference, or on tools to run.

    The rest of the turn is neither: time a human held a tool open, delegated subagent time, and
    stretches a source can't attribute.
    """

    inference_seconds: float
    tool_seconds: float

    def __post_init__(self) -> None:
        for name in ("inference_seconds", "tool_seconds"):
            value = getattr(self, name)
            _require(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value),
                     f"waits.{name} must be a finite number")
            _non_negative(value, f"waits.{name}")


# Rounding slack when a source's sub-second sums are compared with a turn's length.
WAITS_TOLERANCE_SECONDS = 1e-6


@dataclass(frozen=True)
class Turn:
    """One agent turn. Usage is stored when the source reports it per turn (ADR-0026).

    `waits` is None when the source cannot time the turn, never zeros (ADR-0046).
    """

    started_at: datetime
    ended_at: datetime
    tool_calls: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    waits: Optional[Waits] = None

    def __post_init__(self) -> None:
        _utc(self.started_at, "turn.started_at")
        _utc(self.ended_at, "turn.ended_at")
        _require(self.ended_at >= self.started_at, "a turn cannot end before it starts")
        _non_negative(self.tool_calls, "turn.tool_calls")
        if self.waits is not None:
            waited = self.waits.inference_seconds + self.waits.tool_seconds
            _require(waited <= (self.ended_at - self.started_at).total_seconds() + WAITS_TOLERANCE_SECONDS,
                     "a turn cannot wait longer than it lasts")


@dataclass(frozen=True)
class Tokens:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def __post_init__(self) -> None:
        for name in ("input", "output", "cache_read", "cache_write"):
            _non_negative(getattr(self, name), f"tokens.{name}")


@dataclass(frozen=True)
class GhPost:
    """A GitHub posting call seen in a transcript (ADR-0015 transcript evidence).

    `pr` is `owner/name#n` when the call names its PR. `refs` holds the
    comments and reviews the call returned, as `<comment kind>:<id>`, because
    issue comments, review comments and reviews number their IDs separately.
    """

    at: datetime
    pr: Optional[str]
    refs: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _utc(self.at, "gh_post.at")


# --- session record -----------------------------------------------------


@dataclass(frozen=True)
class SessionSummary:
    """Per-session counters (ADR-0011). Kept even at `counts-only`."""

    assignment_responder: Optional[Responder]
    interventions: Dict[str, int]
    asks: Dict[str, int]
    permission_requests: Dict[str, int]
    turns: int
    tool_calls: int
    active_seconds: float

    def __post_init__(self) -> None:
        _non_negative(self.turns, "summary.turns")
        _non_negative(self.tool_calls, "summary.tool_calls")
        _non_negative(self.active_seconds, "summary.active_seconds")


@dataclass(frozen=True)
class SessionRecord:
    host_label: str
    source: SourceKind
    source_label: Optional[str]
    native_id: str
    collected_at: datetime
    privacy_level: PrivacyLevel
    salt_epoch: str
    started_at: datetime
    ended_at: datetime
    repository: Optional[str]
    branch_hash: Optional[str]
    role: SessionRole
    parent: Optional[SessionRef]
    continues: Optional[SessionRef]
    provider_ref: Optional[SessionRef]
    segments: int
    end_reason: Optional[str]
    errors: int
    cost_usd: Optional[float]
    tokens: Tokens
    pr_refs: Tuple[str, ...]
    commit_shas: Tuple[str, ...]
    gh_posts: Tuple[GhPost, ...]
    events: Tuple[Event, ...]
    turns: Tuple[Turn, ...]
    summary: SessionSummary
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require(HOST_LABEL_RE.match(self.host_label) is not None, "host_label is not a valid label")
        _require(self.source in SESSION_SOURCES, "a session record needs a session source")
        _require(isinstance(self.native_id, str) and bool(self.native_id), "native_id must be non-empty text")
        _require(self.source_label is None or isinstance(self.source_label, str), "source_label must be text")
        _utc(self.collected_at, "collected_at")
        _utc(self.started_at, "started_at")
        _utc(self.ended_at, "ended_at")
        _require(self.ended_at >= self.started_at, "a session cannot end before it starts")
        _require(self.segments >= 1, "a session has at least one segment")
        _non_negative(self.errors, "errors")
        if self.cost_usd is not None:
            _non_negative(self.cost_usd, "cost_usd")
        if self.repository is not None:
            _require(is_repository_identity(self.repository), "repository must be owner/name or a keyed hash")
        if self.branch_hash is not None:
            _require(KEYED_HASH_RE.match(self.branch_hash) is not None, "branch_hash must be a keyed hash")
        _require(self.role is not SessionRole.ROOT or self.parent is None,
                 "a root session has no parent; a continuation uses `continues`")
        _require(self.role not in (SessionRole.DELEGATE, SessionRole.SUBAGENT) or self.parent is not None,
                 "delegates and subagents name their parent")
        for ref in self.pr_refs:
            _require(is_pr_ref(ref), f"pr ref {ref!r} must be owner/name#n")
        for sha in self.commit_shas:
            _require(SHA_PREFIX_RE.match(sha) is not None, "commit shas are lowercase hex")
        _require(self.schema_version in KNOWN_SCHEMA_VERSIONS, "unknown schema_version")
        _require(self.schema_version >= 3 or all(t.waits is None for t in self.turns),
                 "a record older than schema_version 3 has no turn waits")
        if self.privacy_level is PrivacyLevel.COUNTS_ONLY:
            _require(not self.events and not self.turns and not self.gh_posts
                     and self.branch_hash is None and not self.commit_shas,
                     "counts-only records hold counters only")

    @property
    def key(self) -> Tuple[str, str, str, str]:
        return (self.host_label, self.source.value, self.source_label or "", self.native_id)

    @property
    def ref(self) -> SessionRef:
        return SessionRef(self.source, self.native_id, self.source_label)


# --- PR record ----------------------------------------------------------


@dataclass(frozen=True)
class Comment:
    """A PR comment or review. Only metadata: the body is never stored."""

    comment_id: str
    kind: CommentKind
    created_at: datetime
    review_state: Optional[str]
    author_is_bot: bool
    is_bugbot: bool
    has_agent_marker: bool
    agent_id: Optional[str]

    def __post_init__(self) -> None:
        _require(bool(self.comment_id), "comment_id must not be empty")
        _utc(self.created_at, "comment.created_at")
        _require(self.agent_id is None or self.has_agent_marker, "an agent id comes only from a marker")
        if self.agent_id is not None:
            _require(AGENT_ID_RE.match(self.agent_id) is not None, "agent id is lowercase letters, digits, hyphens")


@dataclass(frozen=True)
class Finding:
    """One Bugbot finding, identified by its bug ID marker."""

    bug_id: str
    severity: Severity
    created_at: datetime
    outcome: FindingOutcome
    fixed_at: Optional[datetime]

    def __post_init__(self) -> None:
        _require(bool(self.bug_id), "bug_id must not be empty")
        _utc(self.created_at, "finding.created_at")
        _opt_utc(self.fixed_at, "finding.fixed_at")
        _require((self.fixed_at is not None) == (self.outcome is FindingOutcome.FIXED),
                 "only a fixed finding has a fix time")


@dataclass(frozen=True)
class PrRecord:
    host_label: str
    repository: str
    number: int
    collected_at: datetime
    state: PrState
    created_at: datetime
    closed_at: Optional[datetime]
    merged_at: Optional[datetime]
    head_branch_hash: Optional[str]
    head_sha: Optional[str]
    comments: Tuple[Comment, ...]
    findings: Tuple[Finding, ...]
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require(HOST_LABEL_RE.match(self.host_label) is not None, "host_label is not a valid label")
        _require(REPO_NAME_RE.match(self.repository) is not None, "a PR repository is owner/name")
        _require(self.number > 0, "PR number must be positive")
        _utc(self.collected_at, "collected_at")
        _utc(self.created_at, "created_at")
        _opt_utc(self.closed_at, "closed_at")
        _opt_utc(self.merged_at, "merged_at")
        _require((self.merged_at is not None) == (self.state is PrState.MERGED), "only a merged PR has merged_at")
        _require((self.closed_at is None) == (self.state is PrState.OPEN), "only an open PR lacks closed_at")
        if self.head_sha is not None:
            _require(SHA_PREFIX_RE.match(self.head_sha) is not None, "head_sha is lowercase hex")
        if self.head_branch_hash is not None:
            _require(KEYED_HASH_RE.match(self.head_branch_hash) is not None, "head_branch_hash is a keyed hash")
        _require(self.schema_version in KNOWN_SCHEMA_VERSIONS, "unknown schema_version")
        comment_keys = [(c.kind, c.comment_id) for c in self.comments]
        _require(len(set(comment_keys)) == len(comment_keys), "a PR lists each comment once")
        bug_ids = [f.bug_id for f in self.findings]
        _require(len(set(bug_ids)) == len(bug_ids), "a PR lists each finding once")

    @property
    def native_id(self) -> str:
        return f"{self.repository}#{self.number}"

    @property
    def key(self) -> Tuple[str, str, str, str]:
        return (self.host_label, SourceKind.GITHUB.value, "", self.native_id)


# --- run record ---------------------------------------------------------


@dataclass(frozen=True)
class SourceRun:
    kind: SourceKind
    label: Optional[str]
    status: SourceStatus
    error: Optional[str] = None

    def __post_init__(self) -> None:
        _require((self.error is not None) == (self.status is SourceStatus.ERROR),
                 "only a failed source carries an error")


@dataclass(frozen=True)
class RunRecord:
    """One collector run: which sources it read, over which window.

    Coverage (ADR-0015, ADR-0036) needs to know a source was read even on a
    day it held no sessions; session records alone cannot say that.
    """

    host_label: str
    collected_at: datetime
    since: datetime
    sources: Tuple[SourceRun, ...]
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require(HOST_LABEL_RE.match(self.host_label) is not None, "host_label is not a valid label")
        _utc(self.collected_at, "collected_at")
        _utc(self.since, "since")
        _require(self.since <= self.collected_at, "a run window cannot start after the run")
        _require(self.schema_version in KNOWN_SCHEMA_VERSIONS, "unknown schema_version")

    @property
    def key(self) -> Tuple[str, str, str, str]:
        return (self.host_label, "run", "", format_time(self.collected_at))


Record = Union[SessionRecord, PrRecord, RunRecord]


# --- small shared helpers -----------------------------------------------

_PR_REF_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*$")


def is_pr_ref(value: str) -> bool:
    return _PR_REF_RE.match(value) is not None


def is_repository_identity(value: str) -> bool:
    return REPO_NAME_RE.match(value) is not None or (
        value.startswith("h:") and KEYED_HASH_RE.match(value[2:]) is not None)


def format_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    fraction = re.fullmatch(r"(.*T\d\d:\d\d:\d\d)\.(\d+)(.*)", text)
    if fraction:  # Python 3.9 parses only 3 or 6 fractional digits
        text = f"{fraction.group(1)}.{(fraction.group(2) + '000000')[:6]}{fraction.group(3)}"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp {value!r} has no timezone")
    return parsed.astimezone(timezone.utc)
