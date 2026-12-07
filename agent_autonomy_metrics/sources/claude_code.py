"""Claude Code transcripts: `~/.claude/projects/**/*.jsonl` (docs/sources.md, docs/extraction.md).

One file is one Session. Subagent transcripts (`isSidechain: true`, usually
under `<session>/subagents/`) are their own Sessions with role `subagent`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from glob import escape as glob_escape
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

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
from ..labelers import ResumeTarget
from ..stop_reasons import is_labeler_prompt
from .common import (
    commit_shas_from,
    gh_post_from_command,
    modified_since,
    pr_refs_in,
    WaitClock,
    read_json_lines,
    to_utc,
)

STRUCTURED_ASK_TOOL = "AskUserQuestion"
INTERRUPT_PREFIX = "[Request interrupted by user"
# Calls whose time is not the tools' time (ADR-0046): a subagent's work is in the subagent's own Session,
# and a structured ask waits for a person.
UNTIMED_TOOLS = frozenset({"Agent", "Task", STRUCTURED_ASK_TOOL})

_ORIGIN_KIND = {"human": Responder.HUMAN, "peer": Responder.ORCHESTRATOR,
                "task-notification": Responder.AUTOMATED}
_TURN_ORIGIN = {"human": Responder.HUMAN, "peer": Responder.ORCHESTRATOR, "scheduled": Responder.AUTOMATED,
                "task_notification": Responder.AUTOMATED}
_PROMPT_SOURCE = {"typed": Responder.HUMAN, "suggestion_accepted": Responder.HUMAN,
                  "system": Responder.AUTOMATED}
_APPROVE = {"allow", "approve", "approved", "accept", "accepted"}
_DENY = {"deny", "denied", "reject", "rejected", "decline", "declined"}


def input_responder(line: Dict[str, Any]) -> Responder:
    """Who supplied a prompt line (ADR-0010). Under T3 every prompt is `sdk`,
    which says nothing, so it maps to unknown like any missing field."""
    origin = line.get("origin")
    if isinstance(origin, dict) and origin.get("kind") in _ORIGIN_KIND:
        return _ORIGIN_KIND[origin["kind"]]
    if line.get("turnOrigin") in _TURN_ORIGIN:
        return _TURN_ORIGIN[line["turnOrigin"]]
    if line.get("promptSource") in _PROMPT_SOURCE:
        return _PROMPT_SOURCE[line["promptSource"]]
    return Responder.UNKNOWN


# `permissionDecision.source`: a settings rule, or the person at the prompt.
_DECISION_SOURCE = {"config": Responder.AUTOMATED, "user_temporary": Responder.HUMAN,
                    "user_permanent": Responder.HUMAN, "user_reject": Responder.HUMAN, "user_abort": Responder.HUMAN}
# `toolDenialKind` without a `permissionDecision`. Auto mode's classifier is a model, not a person or a rule.
_DENIAL_KIND = {"permission-rule": Responder.AUTOMATED, "user_reject": Responder.HUMAN,
                "user_abort": Responder.HUMAN}


def permission_responder(source: Any) -> Responder:
    return _DECISION_SOURCE.get(source, Responder.UNKNOWN) if isinstance(source, str) else Responder.UNKNOWN


def denial_kind(line: Dict[str, Any]) -> Optional[str]:
    """`toolDenialKind` sits on the line itself, where `toolUseResult` is often a string; a dict `toolUseResult` may carry it too."""
    kind = line.get("toolDenialKind")
    if kind is None and isinstance(line.get("toolUseResult"), dict):
        kind = line["toolUseResult"].get("toolDenialKind")
    return kind if isinstance(kind, str) and kind else None


def permission_outcome(decision: Any) -> PermissionOutcome:
    value = str(decision).lower()
    if value in _APPROVE:
        return PermissionOutcome.APPROVED
    if value in _DENY:
        return PermissionOutcome.DENIED
    return PermissionOutcome.UNKNOWN


def structured_ask_text(tool_input: Any) -> str:
    """The question and its option set, which is what a structured ask hash covers (ADR-0025)."""
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    parts = []
    for q in questions if isinstance(questions, list) else []:
        if not isinstance(q, dict):
            continue
        raw_options = q.get("options")
        options = [o.get("label", "") if isinstance(o, dict) else str(o)
                   for o in (raw_options if isinstance(raw_options, list) else [])]
        parts.append("\x1f".join([str(q.get("question", ""))] + [str(o) for o in options]))
    return "\x1e".join(parts)


def _text(value: Any) -> Optional[str]:
    """A field's value when it is non-empty text. Anything else counts as missing."""
    return value if isinstance(value, str) and value else None


def _content_blocks(message: Any) -> List[Dict[str, Any]]:
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _text_of(block: Dict[str, Any]) -> str:
    content = block.get("content", block.get("text", ""))
    if isinstance(content, list):
        return "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return str(content)


@dataclass
class _Pending:
    """A tool call waiting for its result."""

    name: str
    at: datetime
    tool_input: Any
    message_id: str


@dataclass
class _Transcript:
    """Fold state while reading one transcript, in line order."""

    salt: Hasher
    entrypoint: Optional[str] = None
    session_id: Optional[str] = None
    agent_id: Optional[str] = None
    sidechain: bool = False
    cwd: Optional[str] = None
    branch: Optional[str] = None
    first_at: Optional[datetime] = None
    last_at: Optional[datetime] = None
    events: List[Event] = field(default_factory=list)
    turns: List[Turn] = field(default_factory=list)
    turn_start: Optional[datetime] = None
    turn_last: Optional[datetime] = None
    turn_tools: int = 0
    turn_open: bool = False
    clock: Optional[WaitClock] = None
    last_text: Optional[str] = None
    last_text_at: Optional[datetime] = None
    pending: Dict[str, _Pending] = field(default_factory=dict)
    open_asks: Dict[str, Tuple[datetime, str]] = field(default_factory=dict)
    plain_ask_pending: bool = False
    segments: int = 1
    errors: int = 0
    cost: float = 0.0
    has_cost: bool = False
    usage_by_message: Dict[str, Tokens] = field(default_factory=dict)
    pr_refs: List[str] = field(default_factory=list)
    commit_shas: List[str] = field(default_factory=list)
    gh_posts: List[GhPost] = field(default_factory=list)
    seen_assignment: bool = False

    # -- turns ------------------------------------------------------------

    def start_turn(self, at: datetime) -> None:
        self.end_turn()
        self.turn_start, self.turn_last, self.turn_tools, self.turn_open = at, at, 0, True
        self.clock = WaitClock(at)

    def end_turn(self) -> None:
        if self.turn_start is not None and self.turn_last is not None:
            ended = max(self.turn_last, self.turn_start)
            waits = self.clock.waits(until=ended) if self.clock is not None else None
            self.turns.append(Turn(self.turn_start, ended, self.turn_tools, waits=waits))
        self.turn_start, self.turn_last, self.turn_open, self.clock = None, None, False, None

    def output(self, at: datetime, message_id: str, final: bool) -> None:
        if self.clock is not None:
            self.clock.output(at, message_id, final)

    def input(self, at: datetime) -> None:
        if self.clock is not None:
            self.clock.input(at)

    def attachment(self, at: datetime) -> None:
        """A background-task notification is sent with the model's next request. While the agent sits
        idle after a finished reply it starts the wait for the reply to it."""
        if self.clock is not None and not self.clock.awaiting_model:
            self.clock.input(at)

    def touch(self, at: datetime) -> None:
        if self.turn_start is not None:
            self.turn_last = at

    # -- inputs -----------------------------------------------------------

    def close_plain_ask(self) -> None:
        """At a Stop, the assistant's last message may be a plain-text ask."""
        if self.last_text is None or self.last_text_at is None:
            return
        ask = plain_text_ask(self.last_text)
        if ask is not None:
            self.events.append(Ask(self.last_text_at, AskType.PLAIN_TEXT, self.salt.hash_text(ask.text),
                                   len(normalize_text(ask.text)), PLAIN_TEXT_ASK_VERSION, Responder.UNKNOWN, None))
            self.plain_ask_pending = True
        self.last_text = None

    def prompt(self, at: datetime, responder: Responder, text: str) -> None:
        if text.lstrip().startswith(INTERRUPT_PREFIX):
            interrupter = Responder.HUMAN if self.entrypoint == "cli" else Responder.UNKNOWN
            self.events.append(Intervention(at, InterventionKind.INTERRUPT, interrupter))
            self.pending.clear()
            self.end_turn()
            self.last_text = None
            return
        if not self.seen_assignment:
            self.seen_assignment = True
            if self.sidechain and responder is Responder.UNKNOWN:
                responder = Responder.ORCHESTRATOR
            self.events.append(Assignment(at, responder))
            self.start_turn(at)
            return
        if self.turn_open and self.pending:
            kind = InterventionKind.STEER
        else:
            self.end_turn()
            self.close_plain_ask()
            kind = InterventionKind.ANSWER if self.plain_ask_pending else InterventionKind.FOLLOW_UP
            if self.plain_ask_pending:
                self._answer_last_plain_ask(at, responder)
        self.events.append(Intervention(at, kind, responder))
        if kind is InterventionKind.STEER:
            self.input(at)
        else:
            self.start_turn(at)

    def _answer_last_plain_ask(self, at: datetime, responder: Responder) -> None:
        self.plain_ask_pending = False
        for i in range(len(self.events) - 1, -1, -1):
            event = self.events[i]
            if isinstance(event, Ask) and event.ask_type is AskType.PLAIN_TEXT and event.answered_at is None:
                self.events[i] = Ask(event.at, event.ask_type, event.text_hash, event.length,
                                     event.classifier_version, responder, at)
                return

    # -- tool calls -------------------------------------------------------

    def tool_use(self, block: Dict[str, Any], at: datetime, message_id: str) -> None:
        name = str(block.get("name", ""))
        tool_id = str(block.get("id", ""))
        self.turn_tools += 1
        self.pending[tool_id] = _Pending(name, at, block.get("input"), message_id)
        if self.clock is not None:
            self.clock.call_issued(at, tool_id, timed=name not in UNTIMED_TOOLS, message=message_id)
        if name == STRUCTURED_ASK_TOOL:
            text = structured_ask_text(block.get("input"))
            self.open_asks[tool_id] = (at, text)
            self.touch(at)
            self.end_turn()

    def keep_unanswered_asks(self) -> None:
        """A structured ask still waiting when the transcript ends is an Ask nobody answered yet."""
        for asked_at, text in self.open_asks.values():
            self.events.append(Ask(asked_at, AskType.STRUCTURED, self.salt.hash_text(text),
                                   len(normalize_text(text)), None, Responder.UNKNOWN, None))
        self.open_asks.clear()

    def forget_unanswered_calls(self, message_id: str, at: datetime) -> None:
        """A new assistant message without a tool call means the agent moved on:
        calls still waiting will get no result (for example, the process was killed)."""
        if any(p.message_id != message_id for p in self.pending.values()):
            self.pending.clear()
            if self.clock is not None:
                self.clock.abandon(at)

    def ask_responder(self, line: Dict[str, Any]) -> Responder:
        """Who answered a structured ask. A `user_*` `permissionDecision.source` on the result line names the
        person at the prompt under any entrypoint; without one, only the CLI says a person answered."""
        decision = line.get("permissionDecision")
        if isinstance(decision, dict) and permission_responder(decision.get("source")) is Responder.HUMAN:
            return Responder.HUMAN
        return Responder.HUMAN if self.entrypoint == "cli" else Responder.UNKNOWN

    def held_open_by_human(self, line: Dict[str, Any]) -> bool:
        """A person decided at a permission prompt, so the time since the call mixes in theirs (ADR-0046)."""
        decision = line.get("permissionDecision")
        if isinstance(decision, dict):
            return permission_responder(decision.get("source")) is Responder.HUMAN
        return _DENIAL_KIND.get(denial_kind(line)) is Responder.HUMAN

    def tool_result(self, line: Dict[str, Any], block: Dict[str, Any], at: datetime) -> None:
        tool_id = str(block.get("tool_use_id", ""))
        call = self.pending.pop(tool_id, None)
        if self.clock is not None:
            self.clock.call_returned(at, tool_id, timed=not self.held_open_by_human(line))
        result_text = _text_of(block)
        self.pr_refs.extend(pr_refs_in(result_text))
        if tool_id in self.open_asks:
            asked_at, text = self.open_asks.pop(tool_id)
            responder = self.ask_responder(line)
            self.events.append(Ask(asked_at, AskType.STRUCTURED, self.salt.hash_text(text),
                                   len(normalize_text(text)), None, responder, at))
            self.events.append(Intervention(at, InterventionKind.ANSWER, responder))
            self.start_turn(at)
            return
        self.touch(at)
        decision = line.get("permissionDecision")
        denial = denial_kind(line)
        tool_name = call.name if call else "unknown"
        if isinstance(decision, dict):
            self.events.append(PermissionRequest(call.at if call else at, tool_name,
                                                 permission_outcome(decision.get("decision")),
                                                 permission_responder(decision.get("source")), None))
        elif denial:
            self.events.append(PermissionRequest(call.at if call else at, tool_name, PermissionOutcome.DENIED,
                                                 _DENIAL_KIND.get(denial, Responder.UNKNOWN), None))
        if call and call.name == "Bash" and isinstance(call.tool_input, dict):
            command = str(call.tool_input.get("command", ""))
            post = gh_post_from_command(command, result_text, call.at, None)
            if post is not None:
                self.gh_posts.append(post)
            self.commit_shas.extend(commit_shas_from(command, result_text))


def _usage(message: Dict[str, Any]) -> Optional[Tokens]:
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return None
    get = lambda k: int(usage.get(k) or 0)
    return Tokens(get("input_tokens"), get("output_tokens"), get("cache_read_input_tokens"),
                  get("cache_creation_input_tokens"))


def _stop_reason(message: Any) -> Optional[str]:
    return message.get("stop_reason") if isinstance(message, dict) else None


def read_transcript(path: Path, salt: Hasher) -> Optional[CollectedSession]:
    t = _Transcript(salt)
    for number, line in read_json_lines(path):
        at = to_utc(line.get("timestamp"))
        kind = line.get("type")
        if at is not None and kind == "attachment" and (
                t.first_at is None or bool(line.get("isSidechain")) == t.sidechain):
            t.attachment(at)
            continue
        if at is None or kind not in ("user", "assistant", "system"):
            continue
        if t.first_at is None:
            t.sidechain = bool(line.get("isSidechain"))
        elif bool(line.get("isSidechain")) != t.sidechain:
            continue  # older layouts interleave subagent lines; they belong to the subagent, not this Session
        t.first_at = at if t.first_at is None else min(t.first_at, at)
        t.last_at = at if t.last_at is None else max(t.last_at, at)
        t.session_id = t.session_id or _text(line.get("sessionId"))
        t.agent_id = t.agent_id or _text(line.get("agentId"))
        t.entrypoint = t.entrypoint or _text(line.get("entrypoint"))
        t.cwd = _text(line.get("cwd")) or t.cwd
        branch = _text(line.get("gitBranch"))
        if branch and branch != "HEAD":
            t.branch = branch
        if kind == "system":
            if line.get("subtype") == "compact_boundary":
                t.segments += 1
            continue
        if line.get("isMeta") or line.get("isCompactSummary"):
            continue
        message = line.get("message")
        blocks = _content_blocks(message)
        if kind == "assistant":
            t.touch(at)
            if line.get("isApiErrorMessage"):
                t.errors += 1
            usage = _usage(message) if isinstance(message, dict) else None
            if usage is not None:
                t.usage_by_message[str(message.get("id") or line.get("uuid"))] = usage
            if isinstance(line.get("costUSD"), (int, float)):
                t.cost += float(line["costUSD"])
                t.has_cost = True
            message_id = str((message.get("id") if isinstance(message, dict) else None) or f"line-{number}")
            if not any(b.get("type") == "tool_use" for b in blocks):
                t.forget_unanswered_calls(message_id, at)
                t.output(at, message_id, _stop_reason(message) == "end_turn")
            for block in blocks:
                if block.get("type") == "text":
                    t.last_text, t.last_text_at = str(block.get("text", "")), at
                    t.pr_refs.extend(pr_refs_in(t.last_text))
                elif block.get("type") == "tool_use":
                    t.last_text = None
                    t.tool_use(block, at, message_id)
            continue
        results = [b for b in blocks if b.get("type") == "tool_result"]
        if results:
            for block in results:
                t.tool_result(line, block, at)
            continue
        text = "\n".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
        if is_labeler_prompt(text):
            return None  # a fork `label` ran and Claude Code saved anyway (ADR-0045): not work, not a Session
        t.pr_refs.extend(pr_refs_in(text))
        t.prompt(at, input_responder(line), text)
    if t.first_at is None or t.last_at is None:
        return None
    t.end_turn()
    t.close_plain_ask()
    t.keep_unanswered_asks()
    session_id = t.session_id or path.stem
    tokens = Tokens(*(sum(getattr(u, f) for u in t.usage_by_message.values())
                      for f in ("input", "output", "cache_read", "cache_write")))
    if t.sidechain:
        native_id = f"{session_id}/{t.agent_id or path.stem}"
        role, parent = SessionRole.SUBAGENT, SessionRef(SourceKind.CLAUDE_CODE, session_id)
    else:
        native_id, parent = session_id, None
        first = next((e for e in t.events if isinstance(e, Assignment)), None)
        role = SessionRole.UNKNOWN if first is not None and first.responder is Responder.ORCHESTRATOR \
            else SessionRole.ROOT
    return CollectedSession(
        source=SourceKind.CLAUDE_CODE, native_id=native_id, started_at=t.first_at, ended_at=t.last_at,
        role=role, cwd=t.cwd, branch=t.branch, parent=parent, segments=t.segments, errors=t.errors,
        cost_usd=round(t.cost, 6) if t.has_cost else None, tokens=tokens, pr_refs=tuple(t.pr_refs),
        commit_shas=tuple(t.commit_shas), gh_posts=tuple(t.gh_posts), events=tuple(t.events),
        turns=tuple(t.turns))


def transcript_files(root: Path) -> Iterator[Path]:
    if root.is_dir():
        yield from sorted(root.rglob("*.jsonl"))


def read(source: SourceConfig, ctx: CollectContext) -> SourceResult:
    root = source.path
    if root is None or not root.is_dir():
        raise FileNotFoundError("Claude Code projects directory not found")
    sessions = []
    for path in transcript_files(root):
        if not modified_since(path, ctx.since):
            continue
        session = read_transcript(path, ctx.salt)
        if session is not None and session.ended_at >= ctx.since:
            sessions.append(session)
    return SourceResult(sessions=tuple(sessions))


def _transcript_path(root: Path, native_id: str) -> Optional[Path]:
    return next((p for p in root.rglob(glob_escape(native_id) + ".jsonl") if "subagents" not in p.parts), None)


def resume_target(source: SourceConfig, native_id: str) -> Optional[ResumeTarget]:
    """The session's ID, first working directory and latest model, for `claude --resume --fork-session`.
    Claude Code files a session under the directory it started in; later lines follow `cd`."""
    root = source.path
    if root is None or not root.is_dir():
        return None
    path = _transcript_path(root, native_id)
    if path is None:
        return None
    cwd, model = None, None
    for _, line in read_json_lines(path):
        if line.get("isSidechain"):
            continue
        cwd = cwd or _text(line.get("cwd"))
        message = line.get("message")
        if line.get("type") == "assistant" and isinstance(message, dict):
            named = _text(message.get("model"))
            model = named if named and not named.startswith("<") else model  # `<synthetic>` is no model
    return ResumeTarget(native_id, Path(cwd), model) if cwd else None
