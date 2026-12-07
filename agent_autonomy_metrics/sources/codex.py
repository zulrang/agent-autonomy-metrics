"""Codex rollouts: `~/.codex/sessions/**/*.jsonl` (docs/sources.md, docs/extraction.md).

Codex is a one-time historical import (ADR-0014). One rollout file is one
Session. Responders are all `unknown` and no permission requests are emitted,
because Codex persists neither who typed an input nor approval outcomes.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ..collect import CollectContext, CollectedSession, SourceResult
from ..config import SourceConfig
from ..model import GhPost, Responder, SessionRef, SessionRole, SourceKind, Tokens, Turn
from ..privacy import Hasher
from ..labelers import ResumeTarget
from ..stop_reasons import is_labeler_prompt
from .common import (
    WaitClock,
    commit_shas_from,
    gh_post_from_command,
    modified_since,
    pr_refs_in,
    read_json_lines,
    to_utc,
)
from .inputs import InputLog

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_WRAPPER_RE = re.compile(r"\A\s*<([a-z_]+)>.*</\1>\s*\Z", re.DOTALL)
_ROOT_SOURCES = {"cli", "vscode", "exec", "mcp"}
_TURN_START = {"turn_started", "task_started"}
_TURN_END = {"turn_complete", "task_complete"}
_TOOL_CALLS = {"function_call", "custom_tool_call", "local_shell_call"}
_TOOL_OUTPUTS = {"function_call_output", "custom_tool_call_output"}
# Calls whose time is not the tools' time (ADR-0046): a spawned agent's work is in its own Session,
# and a question for a person waits on the person.
_UNTIMED_TOOLS = frozenset({"spawn_agent", "send_input", "wait_agent", "wait", "close_agent", "resume_agent",
                            "request_user_input"})


def _text_of(value: Any) -> str:
    """Text of a string, a content-item list, or a TurnItem-like dict."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(_text_of(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "message", "content", "output"):
            if key in value:
                return _text_of(value[key])
    return ""


def _is_injected(text: str) -> bool:
    """User-role response items that Codex itself injected (environment, instructions)."""
    return not text.strip() or text.lstrip().startswith("# AGENTS.md") or _WRAPPER_RE.match(text) is not None


_SHELLS = {"bash", "sh", "zsh", "dash", "fish"}


def _command_text(command: Any) -> str:
    """The command a shell call ran. Only a shell wrapper (`bash -lc <script>`) is
    unwrapped; `git -c key=value ...` is a command, not a wrapper."""
    if isinstance(command, list) and command:
        parts = [str(c) for c in command]
        shell = parts[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        if shell.endswith(".exe"):
            shell = shell[:-4]  # Git Bash and friends on Windows
        if shell in _SHELLS and len(parts) >= 3 and parts[1] in ("-c", "-lc"):
            return parts[2]
        return " ".join(parts)
    return command if isinstance(command, str) else ""


def _shell_command(payload: Dict[str, Any]) -> str:
    if payload.get("type") == "local_shell_call":
        action = payload.get("action")
        return _command_text(action.get("command")) if isinstance(action, dict) else ""
    if payload.get("type") != "function_call":
        return ""
    try:
        args = json.loads(payload.get("arguments") or "")
    except ValueError:
        return ""
    return _command_text(args.get("command", args.get("cmd"))) if isinstance(args, dict) else ""


def _output_text(output: Any) -> str:
    text = _text_of(output)
    if isinstance(output, str):
        try:
            inner = json.loads(output)
        except ValueError:
            return text
        if isinstance(inner, dict) and isinstance(inner.get("output"), str):
            return inner["output"]  # older rollouts wrap the output with metadata
    return text


def _tokens(info: Any) -> Optional[Tokens]:
    usage = info.get("total_token_usage") if isinstance(info, dict) else None
    if not isinstance(usage, dict):
        return None
    get = lambda key: int(usage.get(key) or 0)
    cached = get("cached_input_tokens")
    # Codex counts cached input inside input_tokens; Tokens.input is uncached input.
    return Tokens(max(get("input_tokens") - cached, 0), get("output_tokens"), cached, get("cache_write_input_tokens"))


@dataclass
class _Pending:
    at: datetime
    command: str


@dataclass
class _Rollout:
    salt: Hasher
    markers: bool
    first_at: Optional[datetime] = None
    last_at: Optional[datetime] = None
    log: InputLog = field(init=False)
    turns: List[Turn] = field(default_factory=list)
    turn_start: Optional[datetime] = None
    turn_last: Optional[datetime] = None
    turn_tools: int = 0
    clock: Optional[WaitClock] = None
    pending: Dict[str, _Pending] = field(default_factory=dict)
    compactions: Dict[str, int] = field(default_factory=lambda: {"line": 0, "event": 0, "item": 0})
    tokens: Optional[Tokens] = None
    pr_refs: List[str] = field(default_factory=list)
    commit_shas: List[str] = field(default_factory=list)
    gh_posts: List[GhPost] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.log = InputLog(self.salt)

    def seen(self, at: datetime) -> None:
        self.first_at = at if self.first_at is None else min(self.first_at, at)
        self.last_at = at if self.last_at is None else max(self.last_at, at)

    # -- turns ------------------------------------------------------------

    def open_turn(self, at: datetime) -> None:
        self.close_turn()
        self.turn_start, self.turn_last, self.turn_tools = at, at, 0
        self.clock = WaitClock(at)

    def close_turn(self, end: Optional[datetime] = None) -> None:
        if self.turn_start is not None:
            ended = max(end or self.turn_last or self.turn_start, self.turn_start)
            waits = self.clock.waits(until=ended) if self.clock is not None else None
            self.turns.append(Turn(self.turn_start, ended, self.turn_tools, waits=waits))
            self.seen(ended)
        self.turn_start, self.turn_last, self.clock = None, None, None

    def touch(self, at: datetime) -> None:
        if self.turn_start is not None:
            self.turn_last = at

    # -- lines ------------------------------------------------------------

    def user_input(self, at: datetime, text: str) -> None:
        self.pr_refs.extend(pr_refs_in(text))
        self.log.user_input(at, Responder.UNKNOWN)
        if not self.markers:
            self.open_turn(at)

    def event(self, at: datetime, payload: Dict[str, Any], input_kind: str) -> None:
        kind = payload.get("type")
        if kind in _TURN_START:
            if self.markers:
                self.open_turn(to_utc(payload.get("started_at")) or at)
        elif kind in _TURN_END or kind == "turn_aborted":
            if kind in _TURN_END and isinstance(payload.get("last_agent_message"), str) and payload["last_agent_message"]:
                self.log.agent_text(payload["last_agent_message"], at)
            if kind == "turn_aborted":
                if self.clock is not None:
                    self.clock.abandon(at)
                if payload.get("reason") == "interrupted":
                    self.log.interrupt(at, Responder.UNKNOWN)
                else:
                    self.log.drop_agent_text()
            else:
                self.log.stop()
            if self.markers:
                if self.turn_start is None and to_utc(payload.get("started_at")) is not None:
                    self.open_turn(to_utc(payload.get("started_at")))
                self.close_turn(to_utc(payload.get("completed_at")) or at)
            else:
                self.close_turn()
        elif kind == "user_message" and input_kind == "event":
            self.user_input(at, _text_of(payload.get("message")))
        elif kind == "agent_message":
            self._agent_text(at, _text_of(payload.get("message")))
        elif kind == "item_completed":
            item = payload.get("item")
            item_type = str(item.get("type", "")).lower().replace("_", "") if isinstance(item, dict) else ""
            if item_type == "usermessage" and input_kind == "item":
                self.user_input(at, _text_of(item))
            elif item_type == "agentmessage":
                self._agent_text(at, _text_of(item))
        elif kind == "context_compacted":
            self.compactions["event"] += 1
        elif kind == "token_count":
            self.tokens = _tokens(payload.get("info")) or self.tokens

    def _agent_text(self, at: datetime, text: str) -> None:
        self.pr_refs.extend(pr_refs_in(text))
        if self.clock is not None:
            self.clock.output(at)
        if text:
            self.log.agent_text(text, at)

    def response_item(self, at: datetime, payload: Dict[str, Any], input_kind: str) -> None:
        kind = payload.get("type")
        if kind == "message":
            text = _text_of(payload.get("content"))
            if payload.get("role") == "user" and input_kind == "response" and not _is_injected(text):
                self.user_input(at, text)
            elif payload.get("role") == "assistant":
                self._agent_text(at, text)
        elif kind in _TOOL_CALLS:
            self.log.drop_agent_text()
            if self.turn_start is not None:
                self.turn_tools += 1
            self.pending[str(payload.get("call_id", ""))] = _Pending(at, _shell_command(payload))
            if self.clock is not None:
                self.clock.call_issued(at, str(payload.get("call_id", "")),
                                       timed=str(payload.get("name", "")) not in _UNTIMED_TOOLS)
        elif kind == "reasoning" and self.clock is not None:
            self.clock.output(at)
        elif kind in _TOOL_OUTPUTS:
            if self.clock is not None:
                self.clock.call_returned(at, str(payload.get("call_id", "")))
            call = self.pending.pop(str(payload.get("call_id", "")), None)
            if call is not None and call.command:
                result = _output_text(payload.get("output"))
                post = gh_post_from_command(call.command, result, call.at, None)
                if post is not None:
                    self.gh_posts.append(post)
                self.commit_shas.extend(commit_shas_from(call.command, result))
        elif kind in ("compaction", "context_compaction"):
            self.compactions["item"] += 1


def _input_kind(lines: List[Dict[str, Any]]) -> str:
    """Which record carries the typed inputs: `event` (legacy history), `item` (paginated), else `response`.
    Only one is used per file, so a rollout that holds two views of an input never counts it twice."""
    kinds = set()
    for line in lines:
        payload = line.get("payload")
        if line.get("type") != "event_msg" or not isinstance(payload, dict):
            continue
        if payload.get("type") == "user_message":
            kinds.add("event")
        elif payload.get("type") == "item_completed" and isinstance(payload.get("item"), dict) \
                and str(payload["item"].get("type", "")).lower().replace("_", "") == "usermessage":
            kinds.add("item")
    return "event" if "event" in kinds else "item" if "item" in kinds else "response"


def _has_turn_markers(lines: List[Dict[str, Any]]) -> bool:
    return any(line.get("type") == "event_msg" and isinstance(line.get("payload"), dict)
               and (line["payload"].get("type") in _TURN_START | _TURN_END or line["payload"].get("type") == "turn_aborted")
               for line in lines)


def _role(source: Any, meta: Dict[str, Any]) -> Tuple[SessionRole, Optional[SessionRef]]:
    parent_id = None
    if isinstance(source, dict) and "subagent" in source:
        kind = source["subagent"]
        spawn = kind.get("thread_spawn") if isinstance(kind, dict) else None
        if isinstance(spawn, dict):
            parent_id = spawn.get("parent_thread_id")
        parent_id = parent_id or meta.get("parent_thread_id")
        if parent_id:
            return SessionRole.SUBAGENT, SessionRef(SourceKind.CODEX, str(parent_id))
        return SessionRole.UNKNOWN, None
    if isinstance(source, str) and source in _ROOT_SOURCES:
        return SessionRole.ROOT, None
    return SessionRole.UNKNOWN, None


def _is_labeler_rollout(lines: List[Dict[str, Any]], input_kind: str) -> bool:
    """A fork that `label` ran (ADR-0045) and Codex saved anyway: its first new input is the labeler prompt.
    A fork copies the parent's history, so any input carrying the marker marks the whole file."""
    for line in lines:
        payload = line.get("payload")
        if not isinstance(payload, dict):
            continue
        if line.get("type") == "event_msg" and payload.get("type") == "user_message" \
                and is_labeler_prompt(_text_of(payload.get("message"))):
            return True
        if line.get("type") == "response_item" and payload.get("type") == "message" \
                and payload.get("role") == "user" and is_labeler_prompt(_text_of(payload.get("content"))):
            return True
    return False


def read_rollout(path: Path, salt: Hasher) -> Optional[CollectedSession]:
    lines = [line for _, line in read_json_lines(path)]
    r = _Rollout(salt, _has_turn_markers(lines))
    input_kind = _input_kind(lines)
    meta: Dict[str, Any] = {}
    for line in lines:
        kind, payload = line.get("type"), line.get("payload")
        if not isinstance(payload, dict):
            continue
        at = to_utc(line.get("timestamp"))
        if kind == "session_meta":
            meta = meta or payload
            at = at or to_utc(payload.get("timestamp"))
        if at is None:
            continue
        r.seen(at)
        if kind != "session_meta":
            r.pr_refs.extend(pr_refs_in(json.dumps(payload)))
        if kind == "event_msg":
            r.event(at, payload, input_kind)
        elif kind == "response_item":
            r.response_item(at, payload, input_kind)
        elif kind == "compacted":
            r.compactions["line"] += 1
        if kind != "session_meta":
            r.touch(at)
    if r.first_at is None or r.last_at is None or _is_labeler_rollout(lines, input_kind):
        return None
    r.close_turn()
    r.log.stop()
    git = meta.get("git") if isinstance(meta.get("git"), dict) else {}
    branch = git.get("branch")
    role, parent = _role(meta.get("source"), meta)
    match = _UUID_RE.search(path.stem)
    native_id = str(meta.get("id") or (match.group(0) if match else path.stem))
    return CollectedSession(
        source=SourceKind.CODEX, native_id=native_id, started_at=r.first_at, ended_at=r.last_at, role=role,
        cwd=meta.get("cwd") if isinstance(meta.get("cwd"), str) else None,
        remote_url=git.get("repository_url") if isinstance(git.get("repository_url"), str) else None,
        branch=branch if isinstance(branch, str) and branch != "HEAD" else None, parent=parent,
        segments=1 + max(r.compactions.values()), tokens=r.tokens or Tokens(), pr_refs=tuple(r.pr_refs),
        commit_shas=tuple(r.commit_shas), gh_posts=tuple(r.gh_posts), events=tuple(r.log.events),
        turns=tuple(r.turns))


_REVERT_SUFFIX_RE = re.compile(r"^(.*" + _UUID_RE.pattern + r")_[^/\\]+$")


def rollout_files(root: Path) -> Iterator[Path]:
    """Every rollout file. A `thread/revert` copy (`<uuid>_<rollout id>.jsonl`)
    repeats its thread's native ID, so it is read only when the original file
    is gone; otherwise it would replace the original's history."""
    if not root.is_dir():
        return
    files = sorted(root.rglob("*.jsonl"))
    originals = {p.with_suffix("").as_posix() for p in files if not _REVERT_SUFFIX_RE.match(p.stem)}
    for path in files:
        match = _REVERT_SUFFIX_RE.match(path.stem)
        if match and (path.parent / match.group(1)).as_posix() in originals:
            continue
        yield path


def read(source: SourceConfig, ctx: CollectContext) -> SourceResult:
    root = source.path
    if root is None or not root.is_dir():
        raise FileNotFoundError("Codex sessions directory not found")
    sessions = []
    for path in rollout_files(root):
        if not modified_since(path, ctx.since):
            continue
        session = read_rollout(path, ctx.salt)
        if session is not None and session.ended_at >= ctx.since:
            sessions.append(session)
    return SourceResult(sessions=tuple(sessions))


def resume_target(source: SourceConfig, native_id: str) -> Optional[ResumeTarget]:
    """The rollout's thread ID, working directory and latest model (`turn_context`), for `codex exec fork`."""
    root = source.path
    if root is None or not root.is_dir():
        return None
    path = next((p for p in rollout_files(root) if native_id in p.stem), None)
    if path is None:
        return None
    cwd, model = None, None
    for _, line in read_json_lines(path):
        payload = line.get("payload") if isinstance(line.get("payload"), dict) else {}
        if line.get("type") in ("session_meta", "turn_context"):
            cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) and payload["cwd"] else cwd
            model = payload.get("model") if isinstance(payload.get("model"), str) and payload["model"] else model
    return ResumeTarget(native_id, Path(cwd), model) if cwd else None
