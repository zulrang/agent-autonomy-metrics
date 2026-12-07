"""Hermes Agent `state.db`, one database per profile (docs/sources.md, docs/extraction.md).

One `sessions` row is one Session, except that the older rotation form of
compression (a parent ended with `end_reason = 'compression'` and a child
created for it) is folded into one Session (ADR-0023). The config entry's
`label` names the profile and becomes the record's `source_label`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..classify import PLAIN_TEXT_ASK_VERSION, plain_text_ask
from ..collect import CollectContext, CollectedSession, SourceResult
from ..config import SourceConfig
from ..model import (
    Ask,
    AskType,
    Assignment,
    Event,
    GhPost,
    Intervention,
    InterventionKind,
    PermissionOutcome,
    PermissionRequest,
    Responder,
    SessionRef,
    SessionRole,
    SourceKind,
    Tokens,
    Turn,
)
from ..privacy import Hasher, normalize_text
from .common import (
    commit_shas_from,
    gh_post_from_command,
    load_json,
    open_sqlite_readonly,
    pr_refs_in,
    select_rows,
    WaitClock,
    table_exists,
    to_utc,
)

SUBAGENT_SOURCE = "subagent"
COMPRESSION_END = "compression"
DEFERRED_TOOL = "tool_call"
CLARIFY_TOOL = "clarify"
DELEGATE_TOOL = "delegate_task"
# Calls whose time is not the tools' time (ADR-0046): a delegate's work is in its own Session,
# and a clarifying question waits on a person.
UNTIMED_TOOLS = frozenset({DELEGATE_TOOL, CLARIFY_TOOL})
TERMINAL_TOOLS = ("terminal",)
CHUNK = 400

# Where a person types: the creation surfaces (`created_source`, else `source`) and the chat gateway platforms.
INTERACTIVE_SURFACES = frozenset({"cli", "tui", "desktop", "gui", "acp"})
GATEWAY_PLATFORMS = frozenset({
    "telegram", "discord", "slack", "whatsapp", "signal", "matrix", "mattermost", "email", "sms", "dingtalk",
    "feishu", "wecom", "weixin", "bluebubbles", "qqbot"})
AUTOMATED_SOURCES = frozenset({"cron", "scheduled", "batch", "webhook"})
HUMAN_SURFACES = INTERACTIVE_SURFACES | GATEWAY_PLATFORMS
KNOWN_SURFACES = HUMAN_SURFACES | AUTOMATED_SOURCES | {SUBAGENT_SOURCE}
# A `model_config` marker on a child that was branched or reset from its parent, never rotated for compression.
NOT_ROTATION_MARKERS = ("_branched_from", "_reset_from")

SESSION_COLUMNS = [
    "id", "source", "created_source", "parent_session_id", "model_config", "started_at", "ended_at", "end_reason",
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "cwd", "git_branch",
    "git_repo_root", "estimated_cost_usd", "actual_cost_usd"]
MESSAGE_COLUMNS = [
    "id", "session_id", "role", "content", "tool_call_id", "tool_calls", "tool_name", "timestamp",
    "display_metadata", "_compressed_summary", "active", "compacted", "message_uid", "display_kind"]

_APPROVED_RE = re.compile(r"Command required approval \(.*?\) and was approved by the user", re.DOTALL)
_AUTO_APPROVED_RE = re.compile(r"Command was flagged \(.*?\) and auto-approved by (.*?)\.(?:\s|$)", re.DOTALL)
_RULE_APPROVALS = ("the command_allowlist entry", "an 'always' approval", "an approval the user gave earlier")
_DECISION_FIELDS = ("approval", "error", "message")
INTERRUPT_MARKERS = ("[Command interrupted]",)
INTERRUPT_PREFIXES = ("Operation interrupted:", "[Tool execution cancelled")
# A `user` row's `display_kind`: a person steering a running agent, or Hermes's own notifications.
STEER_DISPLAY_KIND = "steer"
NOTIFICATION_DISPLAY_KINDS = frozenset({"hidden", "internal_notification", "process_complete",
                                        "async_delegation_complete"})
COMPACTION_PREFIX = "[CONTEXT COMPACTION"


# --- surfaces and responders (ADR-0010) -------------------------------------


def surfaces(row: Dict[str, Any]) -> List[str]:
    """The recognized surface values of a session row, `created_source` first."""
    values = [str(row.get(k) or "").strip().lower() for k in ("created_source", "source")]
    return [v for v in values if v in KNOWN_SURFACES]


def input_responder(row: Dict[str, Any]) -> Responder:
    found = surfaces(row)
    if not found:
        return Responder.UNKNOWN
    surface = found[0]
    if surface == SUBAGENT_SOURCE:
        return Responder.ORCHESTRATOR
    if surface in AUTOMATED_SOURCES:
        return Responder.AUTOMATED
    return Responder.HUMAN


def _is_continuation(child: Dict[str, Any], parent: Dict[str, Any]) -> bool:
    """A child sharing a human surface with its parent is a resumed or forked conversation (ADR-0032)."""
    return bool((set(surfaces(child)) & set(surfaces(parent))) & HUMAN_SURFACES)


# --- tool calls ---------------------------------------------------------------


def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, str):
        value = load_json(value)
    return value if isinstance(value, dict) else {}


def inner_calls(entry: Any) -> List[Tuple[str, Dict[str, Any]]]:
    """The (tool name, arguments) pairs one persisted `tool_calls` entry stands for.

    A deferred tool is persisted as `tool_call` with the real calls inside its arguments.
    """
    function = entry.get("function") if isinstance(entry, dict) else None
    if not isinstance(function, dict):
        return []
    name = str(function.get("name") or "")
    args = _as_dict(function.get("arguments"))
    if name != DEFERRED_TOOL:
        return [(name, args)]
    wrapped = args.get("calls")
    if isinstance(wrapped, list):
        found = [(str(c.get("name") or ""), _as_dict(c.get("arguments"))) for c in wrapped if isinstance(c, dict)]
        if found:
            return found
    if args.get("name"):
        return [(str(args["name"]), _as_dict(args.get("arguments")))]
    return [(name, args)]


def structured_ask_text(questions: Any) -> str:
    """The questions and their choices, which is what a structured ask hash covers (ADR-0025)."""
    parts = []
    for q in questions if isinstance(questions, list) else []:
        if isinstance(q, dict):
            choices = q.get("choices", q.get("choices_offered")) or []
            parts.append("\x1f".join([str(q.get("question", ""))] + [str(c) for c in choices]))
    return "\x1e".join(parts)


def clarify_questions(args: Dict[str, Any]) -> Any:
    questions = args.get("questions")
    return questions if isinstance(questions, list) else [args] if args.get("question") else []


def decision_text(content: str) -> str:
    """The parts of a tool result a permission decision can appear in, never the command's own output."""
    parsed = load_json(content)
    if isinstance(parsed, dict):
        return "\n".join(str(parsed[k]) for k in _DECISION_FIELDS if isinstance(parsed.get(k), str))
    return content


def permission_from(content: str) -> Optional[Tuple[PermissionOutcome, Responder]]:
    """Approval outcomes exist only as text inside tool results (docs/sources.md)."""
    text = decision_text(content)
    if "BLOCKED: User denied" in text:
        return PermissionOutcome.DENIED, Responder.HUMAN
    if _APPROVED_RE.search(text):
        return PermissionOutcome.APPROVED, Responder.HUMAN
    auto = _AUTO_APPROVED_RE.search(text)
    if auto:
        rule = any(auto.group(1).startswith(p) for p in _RULE_APPROVALS)
        return PermissionOutcome.APPROVED, Responder.AUTOMATED if rule else Responder.UNKNOWN
    if "BLOCKED:" in text:
        return PermissionOutcome.UNKNOWN, Responder.UNKNOWN
    return None


def waited_on_a_person(found: Optional[Tuple[PermissionOutcome, Responder]]) -> bool:
    """A person at an approval prompt held the call open, or the prompt timed out waiting for one, so the
    call's span mixes in their time (ADR-0046). A rule or a model deciding adds none."""
    return found is not None and (found[1] is Responder.HUMAN or found[0] is PermissionOutcome.UNKNOWN)


def is_interrupt(role: str, content: str, metadata: Dict[str, Any]) -> bool:
    text = content.strip()
    if role == "assistant" and metadata.get("interrupted") is True:
        return True
    if text.startswith(INTERRUPT_PREFIXES):
        return True
    # Tool results are usually JSON, so a marker sits inside a field, not at the start.
    return role == "tool" and any(m in content for m in INTERRUPT_MARKERS + INTERRUPT_PREFIXES)


# --- messages -------------------------------------------------------------------


@dataclass(frozen=True)
class Message:
    id: int
    role: str
    at: datetime
    content: str
    tool_call_id: str
    tool_calls: List[Any]
    tool_name: str
    metadata: Dict[str, Any]
    display_kind: str
    summary: bool


def _flag(value: Any, default: int) -> int:
    return default if value is None else int(bool(value))


def messages_of(rows: Iterable[Dict[str, Any]]) -> List[Message]:
    """Messages in time order with `message_uid` clones folded into one.

    Compaction keeps an archived copy (`active = 0, compacted = 1`) next to
    the live one, with the same uid. The live copy wins; rewound rows
    (`active = 0, compacted = 0`) are kept because they happened.
    """
    best: Dict[str, Dict[str, Any]] = {}
    kept: List[Dict[str, Any]] = []
    for row in rows:
        uid = row.get("message_uid")
        if not uid:
            kept.append(row)
        elif uid not in best or _rank(row) < _rank(best[uid]):
            best[uid] = row
    out = []
    for row in [*kept, *best.values()]:
        at = to_utc(row.get("timestamp"))
        if at is None:
            continue
        tool_calls = load_json(row.get("tool_calls"))
        content = row.get("content")
        out.append(Message(
            id=row["id"], role=str(row.get("role") or ""), at=at,
            content=content if isinstance(content, str) else "",
            tool_call_id=str(row.get("tool_call_id") or ""),
            tool_calls=tool_calls if isinstance(tool_calls, list) else [],
            tool_name=str(row.get("tool_name") or ""), metadata=_as_dict(row.get("display_metadata")),
            display_kind=str(row.get("display_kind") or ""), summary=_is_compaction_summary(row)))
    out.sort(key=lambda m: (m.at, m.id))
    return out


def _is_compaction_summary(row: Dict[str, Any]) -> bool:
    content = row.get("content")
    return bool(row.get("_compressed_summary")) or (
        isinstance(content, str) and content.lstrip().startswith(COMPACTION_PREFIX))


def _rank(row: Dict[str, Any]) -> Tuple[int, int]:
    return (0 if _flag(row.get("active"), 1) else 1, row["id"])


def _in_place_compactions(rows: Sequence[Dict[str, Any]]) -> int:
    """Compactions inside one `sessions` row: its summary rows, or one when archived rows exist without one."""
    if not any(_flag(r.get("compacted"), 0) for r in rows):
        return 0
    summaries = {r.get("message_uid") or r["id"] for r in rows if r.get("_compressed_summary")}
    return max(1, len(summaries))


# --- folding one Session's messages into events ---------------------------------


@dataclass
class _Call:
    at: datetime
    calls: List[Tuple[str, Dict[str, Any]]]


@dataclass
class _Fold:
    salt: Hasher
    responder: Responder
    orchestrator_prefixes: Tuple[str, ...]
    events: List[Event] = field(default_factory=list)
    turns: List[Turn] = field(default_factory=list)
    gh_posts: List[GhPost] = field(default_factory=list)
    pr_refs: List[str] = field(default_factory=list)
    commit_shas: List[str] = field(default_factory=list)
    turn_start: Optional[datetime] = None
    turn_last: Optional[datetime] = None
    turn_tools: int = 0
    clock: Optional[WaitClock] = None
    last_text: Optional[str] = None
    last_text_at: Optional[datetime] = None
    pending_plain_asks: List[int] = field(default_factory=list)  # indices into `events`
    seen_assignment: bool = False
    kickoff_at: Optional[datetime] = None  # a Hermes notification ahead of any prompt, not yet the Assignment
    pending: Dict[str, _Call] = field(default_factory=dict)
    open_asks: Dict[str, Tuple[datetime, str]] = field(default_factory=dict)

    # -- turns ---------------------------------------------------------------

    def start_turn(self, at: datetime) -> None:
        self.end_turn()
        self.turn_start, self.turn_last, self.turn_tools = at, at, 0
        self.clock = WaitClock(at)

    def end_turn(self) -> None:
        if self.turn_start is not None and self.turn_last is not None:
            ended = max(self.turn_last, self.turn_start)
            waits = self.clock.waits(until=ended) if self.clock is not None else None
            self.turns.append(Turn(self.turn_start, ended, self.turn_tools, waits=waits))
        self.turn_start, self.turn_last, self.clock = None, None, None

    def touch(self, at: datetime) -> None:
        if self.turn_start is not None:
            self.turn_last = at

    # -- plain-text asks -------------------------------------------------------

    def close_plain_ask(self) -> None:
        """At a Stop, the assistant's last message may be a plain-text ask."""
        if self.last_text is None or self.last_text_at is None:
            return
        ask = plain_text_ask(self.last_text)
        if ask is not None:
            self.pending_plain_asks.append(len(self.events))
            self.events.append(Ask(self.last_text_at, AskType.PLAIN_TEXT, self.salt.hash_text(ask.text),
                                   len(normalize_text(ask.text)), PLAIN_TEXT_ASK_VERSION, Responder.UNKNOWN, None))
        self.last_text = None

    def _answer_plain_asks(self, at: datetime, responder: Responder) -> None:
        """An input answers every plain-text ask still waiting for one. Several wait when Hermes's own
        notifications woke the agent in between, and it asked again."""
        for i in self.pending_plain_asks:
            event = self.events[i]
            self.events[i] = Ask(event.at, event.ask_type, event.text_hash, event.length,
                                 event.classifier_version, responder, at)
        self.pending_plain_asks.clear()

    # -- messages ----------------------------------------------------------------

    def message(self, m: Message) -> None:
        if m.summary:
            return
        self.pr_refs.extend(pr_refs_in(m.content))
        if is_interrupt(m.role, m.content, m.metadata):
            self.events.append(Intervention(m.at, InterventionKind.INTERRUPT, Responder.UNKNOWN))
            self.touch(m.at)
            if m.role != "tool" and self.clock is not None:  # an interrupted tool still returns its result
                self.clock.abandon(m.at)
            if m.role == "user":
                return
        if m.role == "user":
            self.user(m)
        elif m.role == "assistant":
            self.assistant(m)
        elif m.role == "tool":
            self.tool(m)

    def user(self, m: Message) -> None:
        notification = m.display_kind in NOTIFICATION_DISPLAY_KINDS
        if notification and not self.seen_assignment:
            # Context Hermes places ahead of the first prompt. It is the Assignment only if the agent
            # acts on it before a prompt arrives (see `assistant`).
            if self.kickoff_at is None:
                self.kickoff_at = m.at
                self.start_turn(m.at)
            return
        relayed = m.content.lstrip().startswith(self.orchestrator_prefixes)
        if not self.seen_assignment:
            self.seen_assignment = True
            self.kickoff_at, self.turn_start = None, None  # the agent did nothing on the kickoff
            self.events.append(Assignment(m.at, Responder.ORCHESTRATOR if relayed else self.responder))
            self.start_turn(m.at)
            return
        if m.display_kind == STEER_DISPLAY_KIND:
            self.events.append(Intervention(m.at, InterventionKind.STEER,
                                            Responder.ORCHESTRATOR if relayed else Responder.HUMAN))
            self.touch(m.at)
            if self.clock is not None:
                self.clock.input(m.at)
            return
        self.end_turn()
        self.close_plain_ask()
        if notification:
            # Hermes woke the agent itself; a pending plain-text ask stays open for a person to answer.
            self.events.append(Intervention(m.at, InterventionKind.FOLLOW_UP, Responder.AUTOMATED))
            self.start_turn(m.at)
            return
        responder = Responder.ORCHESTRATOR if relayed else self.responder
        kind = InterventionKind.ANSWER if self.pending_plain_asks else InterventionKind.FOLLOW_UP
        self._answer_plain_asks(m.at, responder)
        self.events.append(Intervention(m.at, kind, responder))
        self.start_turn(m.at)

    def assistant(self, m: Message) -> None:
        if not self.seen_assignment and self.kickoff_at is not None:
            self.seen_assignment = True
            self.events.append(Assignment(self.kickoff_at, Responder.AUTOMATED))
        self.touch(m.at)
        for entry in m.tool_calls:
            calls = inner_calls(entry)
            call_id = str(entry.get("id") or "") if isinstance(entry, dict) else ""
            if not calls:
                continue
            self.pending[call_id] = _Call(m.at, calls)
            if self.clock is not None:
                self.clock.call_issued(m.at, call_id, timed=not any(n in UNTIMED_TOOLS for n, _ in calls))
            clarify = next((args for name, args in calls if name == CLARIFY_TOOL), None)
            if clarify is not None:
                self.open_asks[call_id] = (m.at, structured_ask_text(clarify_questions(clarify)))
        if not m.tool_calls and self.clock is not None:
            self.clock.output(m.at, str(m.id), final=True)
        if m.tool_calls:
            self.last_text = None
        elif m.content.strip():
            self.last_text, self.last_text_at = m.content, m.at

    def tool(self, m: Message) -> None:
        call = self.pending.pop(m.tool_call_id, None)
        names = [n for n, _ in call.calls] if call else []
        name = m.tool_name
        if (not name or name == DEFERRED_TOOL) and len(names) == 1:
            name = names[0]
        name = name or "unknown"
        result = _as_dict(m.content)
        output = result.get("output") if isinstance(result.get("output"), str) else m.content
        found = permission_from(m.content)
        if self.clock is not None:
            self.clock.call_returned(m.at, m.tool_call_id, timed=not waited_on_a_person(found))
        if m.tool_call_id in self.open_asks or name == CLARIFY_TOOL:
            self.clarify_result(m, result)
            return
        self.touch(m.at)
        self.turn_tools += 1
        if found is not None:
            self.events.append(PermissionRequest(call.at if call else m.at, name, found[0], found[1], m.at))
        if call is not None:
            for call_name, args in call.calls:
                command = args.get("command")
                if call_name in TERMINAL_TOOLS and isinstance(command, str):
                    post = gh_post_from_command(command, output, call.at, None)
                    if post is not None:
                        self.gh_posts.append(post)
                    self.commit_shas.extend(commit_shas_from(command, output))

    def clarify_result(self, m: Message, result: Dict[str, Any]) -> None:
        asked_at, text = self.open_asks.pop(m.tool_call_id, (m.at, ""))
        responses = [r for r in result.get("responses") or [] if isinstance(r, dict)]
        if not text:
            text = structured_ask_text(responses)
        answered = any(r.get("status") == "answered" for r in responses)
        digest, length = self.salt.hash_text(text), len(normalize_text(text))
        self.turn_tools += 1
        if not answered:
            self.events.append(Ask(asked_at, AskType.STRUCTURED, digest, length, None, Responder.UNKNOWN, None))
            self.touch(m.at)
            return
        self.events.append(Ask(asked_at, AskType.STRUCTURED, digest, length, None, self.responder, m.at))
        self.events.append(Intervention(m.at, InterventionKind.ANSWER, self.responder))
        if self.turn_start is not None:
            self.turn_last = min(self.turn_last or asked_at, asked_at)
        self.start_turn(m.at)

    def finish(self) -> None:
        if not self.seen_assignment:
            self.turn_start = None  # a kickoff nothing acted on is not a turn
        self.end_turn()
        self.close_plain_ask()
        for asked_at, text in self.open_asks.values():
            self.events.append(Ask(asked_at, AskType.STRUCTURED, self.salt.hash_text(text),
                                   len(normalize_text(text)), None, Responder.UNKNOWN, None))
        self.open_asks.clear()


# --- rows -> Sessions -------------------------------------------------------------


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _cost(row: Dict[str, Any]) -> Optional[float]:
    for key in ("actual_cost_usd", "estimated_cost_usd"):
        if isinstance(row.get(key), (int, float)) and not isinstance(row.get(key), bool):
            return max(0.0, float(row[key]))
    return None


def _rotation_children(rows: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    """child id -> parent id, for children created by the older rotation form of compression."""
    folded: Dict[str, str] = {}
    by_parent: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows.values():
        parent = row.get("parent_session_id")
        if parent and parent != row["id"] and parent in rows:
            by_parent.setdefault(parent, []).append(row)
    for parent_id, children in by_parent.items():
        parent = rows[parent_id]
        if parent.get("end_reason") != COMPRESSION_END:
            continue
        candidates = [c for c in children if _same_surface(c, parent) and not _marked_not_rotation(c)]
        if candidates:
            first = min(candidates, key=lambda c: (_number(c.get("started_at")), c["id"]))
            folded[first["id"]] = parent_id
    return folded


def _same_surface(child: Dict[str, Any], parent: Dict[str, Any]) -> bool:
    """Same `source`, and `created_source` agrees wherever both rows have one.
    Older rows lack `created_source`, so a missing one on either side never
    blocks the match."""
    child_created = child.get("created_source") or ""
    parent_created = parent.get("created_source") or ""
    return (child.get("source") == parent.get("source")
            and (not child_created or not parent_created or child_created == parent_created))


def _marked_not_rotation(row: Dict[str, Any]) -> bool:
    config = _as_dict(row.get("model_config"))
    return any(marker in config for marker in NOT_ROTATION_MARKERS)


def _chains(rows: Dict[str, Dict[str, Any]]) -> Tuple[Dict[str, List[str]], Dict[str, str]]:
    folded = _rotation_children(rows)
    child_of = {parent: child for child, parent in folded.items()}
    chains: Dict[str, List[str]] = {}
    root_of: Dict[str, str] = {}
    for sid in rows:
        if sid in folded:
            continue
        chain, seen = [sid], {sid}
        while chain[-1] in child_of and child_of[chain[-1]] not in seen:
            chain.append(child_of[chain[-1]])
            seen.add(chain[-1])
        chains[sid] = chain
        for member in chain:
            root_of[member] = sid
    return chains, root_of


def _role(root: Dict[str, Any], rows: Dict[str, Dict[str, Any]], root_of: Dict[str, str],
          label: Optional[str]) -> Tuple[SessionRole, Optional[SessionRef], Optional[SessionRef]]:
    parent_id = root.get("parent_session_id")
    if not parent_id or parent_id == root["id"]:
        return SessionRole.ROOT, None, None
    ref = SessionRef(SourceKind.HERMES, root_of.get(parent_id, parent_id), label)
    if str(root.get("source") or "").strip().lower() == SUBAGENT_SOURCE:
        return SessionRole.DELEGATE, ref, None
    parent = rows.get(parent_id)
    if parent is not None and _is_continuation(root, parent):
        return SessionRole.ROOT, None, ref
    return SessionRole.UNKNOWN, ref, None


def _build(chain: List[Dict[str, Any]], messages: List[Message], compactions: int, role: Tuple[Any, ...],
           orchestrator_prefixes: Tuple[str, ...], salt: Hasher, started: datetime,
           ended: datetime) -> CollectedSession:
    root = chain[0]
    fold = _Fold(salt, input_responder(root), orchestrator_prefixes)
    for message in messages:
        fold.message(message)
    fold.finish()
    costs = [c for c in (_cost(r) for r in chain) if c is not None]
    tokens = Tokens(*(int(sum(max(0.0, _number(r.get(col))) for r in chain))
                      for col in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")))
    branches = [str(r["git_branch"]) for r in chain if r.get("git_branch") and r["git_branch"] != "HEAD"]
    place = next((r[k] for k in ("git_repo_root", "cwd") for r in chain if r.get(k)), None)
    session_role, parent, continues = role
    return CollectedSession(
        source=SourceKind.HERMES, native_id=root["id"], started_at=started, ended_at=ended, role=session_role,
        cwd=place, branch=branches[-1] if branches else None, parent=parent, continues=continues,
        segments=len(chain) + compactions, end_reason=chain[-1].get("end_reason"), errors=0,
        cost_usd=round(sum(costs), 6) if costs else None, tokens=tokens, pr_refs=tuple(fold.pr_refs),
        commit_shas=tuple(fold.commit_shas), gh_posts=tuple(fold.gh_posts), events=tuple(fold.events),
        turns=tuple(fold.turns))


def _last_activity(conn: Any) -> Dict[str, float]:
    if not table_exists(conn, "messages"):
        return {}
    rows = conn.execute("SELECT session_id, MAX(timestamp) FROM messages GROUP BY session_id").fetchall()
    return {sid: ts for sid, ts in rows if isinstance(ts, (int, float))}


def _messages_for(conn: Any, session_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    by_session: Dict[str, List[Dict[str, Any]]] = {}
    for start in range(0, len(session_ids), CHUNK):
        chunk = tuple(session_ids[start:start + CHUNK])
        marks = ", ".join("?" * len(chunk))
        for row in select_rows(conn, "messages", MESSAGE_COLUMNS, f"WHERE session_id IN ({marks})", chunk):
            by_session.setdefault(row["session_id"], []).append(row)
    return by_session


def read(source: SourceConfig, ctx: CollectContext) -> SourceResult:
    if source.path is None:
        raise FileNotFoundError("Hermes state.db path is not configured")
    with open_sqlite_readonly(source.path, ctx.sqlite) as conn:
        rows = {r["id"]: r for r in select_rows(conn, "sessions", SESSION_COLUMNS) if r["id"]}
        chains, root_of = _chains(rows)
        last_message = _last_activity(conn)
        wanted = []
        for root_id, chain in chains.items():
            times = [to_utc(v) for sid in chain for v in (rows[sid].get("started_at"), rows[sid].get("ended_at"),
                                                          last_message.get(sid))]
            latest = max((t for t in times if t is not None), default=None)
            if latest is not None and latest >= ctx.since:
                wanted.extend(chain)
        by_session = _messages_for(conn, wanted)
    included = set(wanted)
    sessions = []
    for chain_ids in chains.values():
        if chain_ids[0] not in included:
            continue
        chain = [rows[sid] for sid in chain_ids]
        messages = messages_of(r for sid in chain_ids for r in by_session.get(sid, ()))
        compactions = sum(_in_place_compactions(by_session.get(sid, ())) for sid in chain_ids)
        stamps = [t for r in chain for t in (to_utc(r.get("started_at")), to_utc(r.get("ended_at"))) if t]
        stamps += [m.at for m in messages]
        if not stamps:
            continue
        role = _role(chain[0], rows, root_of, source.label)
        sessions.append(_build(chain, messages, compactions, role, source.orchestrator_prefixes, ctx.salt,
                               min(stamps), max(stamps)))
    sessions.sort(key=lambda s: (s.started_at, s.native_id))
    return SourceResult(sessions=tuple(sessions))
