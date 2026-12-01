"""T3 Code `statev2.sqlite` projection tables (docs/sources.md, docs/extraction.md).

One thread is one Session. The thread supplies who gave each input, which a
provider transcript cannot say (ADR-0009, ADR-0010). A Claude Code thread
carries the transcript's own session ID in its provider thread payload, so
the two records join into one Session downstream.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..classify import PLAIN_TEXT_ASK_VERSION, plain_text_ask
from ..collect import CollectContext, CollectedSession, SourceResult
from ..config import SourceConfig
from ..model import (
    Ask,
    AskType,
    Assignment,
    Event,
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
    is_pr_ref,
)
from ..privacy import Hasher, normalize_text
from .claude_code import structured_ask_text
from .common import load_json, open_sqlite_readonly, pr_refs_in, select_rows, to_utc

CLAUDE_DRIVER = "claudeAgent"  # ProviderDriverKind of Claude Code in the public T3 Code contracts
STEER_INTENTS = frozenset({"steer", "promoted_queued_to_steer"})
# Turn item types that are a tool call (orchestrationV2.ts turn item union).
TOOL_ITEM_TYPES = ("command_execution", "file_change", "file_search", "web_search", "dynamic_tool")
APPROVAL_KINDS = frozenset({"command", "file-read", "file-change", "permission", "mcp-elicitation",
                            "dynamic_tool_call"})
_CREATED_BY = {"user": Responder.HUMAN, "agent": Responder.ORCHESTRATOR, "system": Responder.AUTOMATED}
# `creationSource` when `createdBy` is missing: a person's client, or an agent's tool call.
_CREATION_SOURCE = {"web": Responder.HUMAN, "mobile": Responder.HUMAN, "mcp": Responder.ORCHESTRATOR,
                    "provider": Responder.ORCHESTRATOR}
INTERRUPT_ITEM = "run_interrupt_request"
GENERIC_QUESTION_ID = re.compile(r"q[0-9]+(?:_other)?")
# The start of a run_interrupt_request `message`: who stopped the run.
_INTERRUPTED_BY = (("Stopped by user", Responder.HUMAN), ("Stopped by an agent", Responder.ORCHESTRATOR))


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _payload(row: Dict[str, Any]) -> Dict[str, Any]:
    return _dict(load_json(row.get("payload_json")))


def _when(row: Dict[str, Any], column: str, payload: Dict[str, Any], key: str) -> Optional[datetime]:
    return to_utc(row.get(column)) or to_utc(payload.get(key))


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def input_responder(payload: Dict[str, Any]) -> Responder:
    """Who supplied a user message (ADR-0010): a schedule, else `createdBy`, else `creationSource`."""
    if payload.get("scheduledTaskId"):
        return Responder.AUTOMATED
    if payload.get("createdBy") in _CREATED_BY:
        return _CREATED_BY[payload["createdBy"]]
    return _CREATION_SOURCE.get(payload.get("creationSource"), Responder.UNKNOWN)


def interrupter(message: Any) -> Responder:
    if isinstance(message, str):
        for prefix, responder in _INTERRUPTED_BY:
            if message.startswith(prefix):
                return responder
    return Responder.UNKNOWN


def permission_outcome(status: Any, decision: Any) -> PermissionOutcome:
    if status != "resolved" or not isinstance(decision, str):
        return PermissionOutcome.UNKNOWN
    if decision.startswith("accept"):
        return PermissionOutcome.APPROVED
    if decision == "decline":
        return PermissionOutcome.DENIED
    return PermissionOutcome.UNKNOWN


def user_input_text(payload: Dict[str, Any]) -> Optional[str]:
    """What a user_input request hash covers. The request keeps the questions' IDs (the keys of
    `answers`), never the answer text. Question text and options are used when a payload has them.

    None when nothing identifies the question: no answers, or only generic IDs such as `q1` and
    `q1_other`, which every such ask shares, so their hash would recur everywhere (ADR-0044)."""
    if payload.get("questions"):
        return structured_ask_text({"questions": payload["questions"]})
    answers = payload.get("answers")
    keys = sorted(str(key) for key in answers) if isinstance(answers, dict) else []
    if not keys or all(GENERIC_QUESTION_ID.fullmatch(key) for key in keys):
        return None
    return "\x1e".join(keys)


def role_and_links(payload: Dict[str, Any]) -> Tuple[SessionRole, Optional[SessionRef], Optional[SessionRef]]:
    """Role, parent and continues for a thread, from its lineage and creator (ADR-0023, ADR-0032)."""
    lineage = _dict(payload.get("lineage"))
    delegated_from = _dict(payload.get("delegatedFrom"))
    parent_id = lineage.get("parentThreadId") or delegated_from.get("threadId")
    parent = SessionRef(SourceKind.T3_CODE, str(parent_id)) if parent_id else None
    relationship = lineage.get("relationshipToParent")
    source = payload.get("creationSource")
    # A missing creationSource is no evidence of an agent start: it is the only
    # field that tells a provider subagent from a delegate_task child.
    agent_started = bool(source == "mcp" or delegated_from
                         or (payload.get("createdBy") == "agent" and source not in (None, "provider")))
    if relationship == "fork":
        return SessionRole.ROOT, None, parent
    if relationship == "subagent" and source == "provider":
        return (SessionRole.SUBAGENT, parent, None) if parent else (SessionRole.UNKNOWN, None, None)
    if parent is not None and agent_started:
        return SessionRole.DELEGATE, parent, None
    if relationship == "subagent":
        return (SessionRole.SUBAGENT, parent, None) if parent else (SessionRole.UNKNOWN, None, None)
    if relationship is None and parent is None:
        return SessionRole.ROOT, None, None
    return SessionRole.UNKNOWN, parent, None


def pull_request_refs(payload: Dict[str, Any]) -> List[str]:
    refs = []
    links = payload.get("pullRequests")
    for link in links if isinstance(links, list) else []:
        link = _dict(link)
        if link.get("host") not in (None, "github.com"):
            continue
        ref = f"{link.get('repository')}#{link.get('number')}"
        if is_pr_ref(ref):
            refs.append(ref)
    return refs


def claude_provider_ref(provider_threads: Iterable[Dict[str, Any]],
                        active_id: Optional[str]) -> Optional[SessionRef]:
    """The Claude Code session this thread drove. Only `nativeThreadRef.nativeId` is the transcript's
    ID; the `provider_thread_id` column is T3-internal and never used (ADR-0009)."""
    found: List[Tuple[bool, str, str]] = []
    for row in provider_threads:
        ref = _dict(_payload(row).get("nativeThreadRef"))
        native_id = ref.get("nativeId")
        if ref.get("driver") == CLAUDE_DRIVER and isinstance(native_id, str) and native_id:
            found.append((row.get("provider_thread_id") == active_id, str(row.get("updated_at") or ""), native_id))
    return SessionRef(SourceKind.CLAUDE_CODE, max(found)[2]) if found else None


# --- inputs and asks -----------------------------------------------------


@dataclass(frozen=True)
class _Input:
    at: datetime
    intent: Optional[str]
    responder: Responder


@dataclass(frozen=True)
class _Said:
    at: datetime
    text: str


def _plain_ask(said: _Said, salt: Hasher, responder: Responder, answered_at: Optional[datetime]) -> Optional[Ask]:
    ask = plain_text_ask(said.text)
    if ask is None:
        return None
    return Ask(said.at, AskType.PLAIN_TEXT, salt.hash_text(ask.text), len(normalize_text(ask.text)),
               PLAIN_TEXT_ASK_VERSION, responder, answered_at)


def conversation_events(inputs: List[_Input], said: List[_Said], interrupts: List[datetime],
                        salt: Hasher) -> List[Event]:
    """Assignment, interventions and plain-text asks from the thread's user and assistant messages.

    The first input is the Assignment. A `steer` is a steer. Any other later input answers the
    assistant's last message since the previous input when that message asks, else follows up. An
    interrupt after that message means the run was stopped instead: the ask stays unanswered and the
    input follows up, as in `sessions._answered_by_next_input`.
    """
    events: List[Event] = []
    previous: Optional[datetime] = None
    for number, item in enumerate(inputs):
        if number == 0:
            events.append(Assignment(item.at, item.responder))
        elif item.intent in STEER_INTENTS:
            events.append(Intervention(item.at, InterventionKind.STEER, item.responder))
        else:
            last = next((s for s in reversed(said) if previous < s.at < item.at), None)  # type: ignore[operator]
            stopped = last is not None and any(last.at <= t <= item.at for t in interrupts)
            ask = None
            if last is not None:
                ask = (_plain_ask(last, salt, Responder.UNKNOWN, None) if stopped
                       else _plain_ask(last, salt, item.responder, item.at))
            if ask is not None:
                events.append(ask)
            kind = InterventionKind.ANSWER if ask is not None and not stopped else InterventionKind.FOLLOW_UP
            events.append(Intervention(item.at, kind, item.responder))
        previous = item.at
    if previous is not None and said and said[-1].at > previous:
        trailing = _plain_ask(said[-1], salt, Responder.UNKNOWN, None)
        if trailing is not None:
            events.append(trailing)
    return events


def request_events(requests: List[Dict[str, Any]], salt: Hasher) -> List[Event]:
    """Runtime requests become asks (`user_input`) and permission requests (approvals).
    Nothing in the row says who resolved them, so the responder is unknown (ADR-0010)."""
    events: List[Event] = []
    for row in requests:
        payload = _payload(row)
        kind = row.get("kind") or payload.get("kind")
        at = _when(row, "created_at", payload, "createdAt")
        resolved = _when(row, "resolved_at", payload, "resolvedAt")
        status = row.get("status") or payload.get("status")
        if at is None:
            continue
        if kind == "user_input":
            answered = resolved if status == "resolved" else None
            text = user_input_text(payload)
            digest, length = (salt.hash_text(text), len(normalize_text(text))) if text else (None, 0)
            events.append(Ask(at, AskType.STRUCTURED, digest, length, None, Responder.UNKNOWN, answered))
            if answered is not None:
                events.append(Intervention(answered, InterventionKind.ANSWER, Responder.UNKNOWN))
        elif kind in APPROVAL_KINDS:
            outcome = permission_outcome(status, payload.get("decision"))
            events.append(PermissionRequest(at, str(kind), outcome, Responder.UNKNOWN, resolved))
    return events


def interrupt_events(items: List[Dict[str, Any]]) -> List[Event]:
    """A `run_interrupt_request` turn item is someone stopping the run. Its result item repeats it, so
    only requests are read."""
    events: List[Event] = []
    for row in items:
        if row.get("type") != INTERRUPT_ITEM:
            continue
        payload = _payload(row)
        at = to_utc(payload.get("createdAt")) or to_utc(row.get("updated_at"))
        if at is not None:
            events.append(Intervention(at, InterventionKind.INTERRUPT, interrupter(payload.get("message"))))
    return events


# --- one thread ----------------------------------------------------------


def _is_housekeeping(*payloads: Dict[str, Any]) -> bool:
    """T3's own /compact messages are not inputs (ADR-0023)."""
    return any(p.get("idleCompaction") or (p.get("createdBy") == "agent" and p.get("creationSource") == "server")
               for p in payloads)


def _inputs(items: List[Dict[str, Any]], messages: Dict[str, Dict[str, Any]],
            user_messages: List[Dict[str, Any]]) -> List[_Input]:
    inputs: List[Tuple[datetime, int, _Input]] = []
    for row in items:
        payload = _payload(row)
        message = messages.get(str(payload.get("messageId")), {})
        message_payload = _payload(message)
        if _is_housekeeping(payload, message_payload):
            continue
        at = _when(message, "created_at", message_payload, "createdAt") or to_utc(row.get("updated_at"))
        if at is not None:
            merged = {**message_payload, **payload}
            inputs.append((at, _count(row.get("ordinal")), _Input(at, payload.get("inputIntent"),
                                                                    input_responder(merged))))
    if not inputs:  # a database without usable turn items still has the messages
        for row in user_messages:
            payload = _payload(row)
            at = _when(row, "created_at", payload, "createdAt")
            if at is not None and not _is_housekeeping(payload):
                inputs.append((at, 0, _Input(at, None, input_responder(payload))))
    return [entry[2] for entry in sorted(inputs, key=lambda e: (e[0], e[1]))]


def _turns(rows: List[Dict[str, Any]], tool_counts: Dict[str, int]) -> Tuple[List[Turn], Tokens]:
    turns: List[Turn] = []
    totals = [0, 0, 0, 0]
    for row in sorted(rows, key=lambda r: (_count(r.get("ordinal")), str(r.get("provider_turn_id")))):
        payload = _payload(row)
        started = _when(row, "started_at", payload, "startedAt")
        if started is None:
            continue
        ended = _when(row, "completed_at", payload, "completedAt") or started
        usage = _dict(payload.get("turnTokenUsage"))
        counted = usage and usage.get("usageStatus") != "unavailable"
        tokens_in = _count(usage.get("inputTokens")) if counted else None
        tokens_out = _count(usage.get("outputTokens")) if counted else None
        if counted:
            for index, key in enumerate(("inputTokens", "outputTokens", "cachedInputTokens", "cacheCreationTokens")):
                totals[index] += _count(usage.get(key))
        turns.append(Turn(started, max(ended, started), tool_counts.get(str(row.get("provider_turn_id")), 0),
                          tokens_in, tokens_out))
    return turns, Tokens(*totals)


def _read_thread(conn: sqlite3.Connection, row: Dict[str, Any], workspaces: Dict[str, str],
                 ctx: CollectContext) -> Optional[CollectedSession]:
    thread_id = str(row["thread_id"])
    payload = _payload(row)
    where, params = "WHERE thread_id = ?", (thread_id,)
    messages = select_rows(conn, "orchestration_v2_projection_messages",
                           ["message_id", "role", "created_at", "updated_at", "payload_json"], where, params)
    items = select_rows(conn, "orchestration_v2_projection_turn_items",
                        ["turn_item_id", "provider_turn_id", "ordinal", "type", "updated_at", "payload_json"],
                        where, params)
    provider_threads = select_rows(conn, "orchestration_v2_projection_provider_threads",
                                   ["provider_thread_id", "updated_at", "payload_json"], where, params)
    turn_rows = select_rows(conn, "orchestration_v2_projection_provider_turns",
                            ["provider_turn_id", "ordinal", "started_at", "completed_at", "payload_json"],
                            where, params)
    requests = select_rows(conn, "orchestration_v2_projection_runtime_requests",
                           ["kind", "status", "created_at", "resolved_at", "payload_json"], where, params)

    by_id = {str(m["message_id"]): m for m in messages}
    user_items = [i for i in items if i.get("type") == "user_message"]
    inputs = _inputs(user_items, by_id, [m for m in messages if m.get("role") == "user"])
    said = sorted((_Said(at, str(_payload(m).get("text") or ""))
                   for m in messages if m.get("role") == "assistant" and not _payload(m).get("streaming")
                   for at in [_when(m, "updated_at", _payload(m), "updatedAt")
                              or _when(m, "created_at", _payload(m), "createdAt")] if at is not None),
                  key=lambda s: s.at)
    tool_counts: Dict[str, int] = {}
    for item in items:
        if item.get("type") in TOOL_ITEM_TYPES and item.get("provider_turn_id"):
            key = str(item["provider_turn_id"])
            tool_counts[key] = tool_counts.get(key, 0) + 1
    turns, tokens = _turns(turn_rows, tool_counts)
    interrupts = interrupt_events(items)
    events = sorted(conversation_events(inputs, said, [e.at for e in interrupts], ctx.salt)
                    + request_events(requests, ctx.salt) + interrupts, key=lambda e: e.at)

    created = _when(row, "created_at", payload, "createdAt")
    times = [t for t in [created, _when(row, "updated_at", payload, "updatedAt"),
                         *(e.at for e in events), *(t.ended_at for t in turns)] if t is not None]
    if not times:
        return None
    role, parent, continues = role_and_links(payload)
    cwd = workspaces.get(str(row.get("project_id"))) or payload.get("worktreePath")
    pr_refs = pull_request_refs(payload) + [ref for s in said for ref in pr_refs_in(s.text)]
    return CollectedSession(
        source=SourceKind.T3_CODE, native_id=thread_id, started_at=min(times), ended_at=max(times), role=role,
        cwd=cwd if isinstance(cwd, str) else None,
        branch=payload.get("branch") if isinstance(payload.get("branch"), str) else None,
        parent=parent, continues=continues,
        provider_ref=claude_provider_ref(provider_threads, payload.get("activeProviderThreadId")),
        segments=1 + sum(1 for i in items if i.get("type") == "compaction"), tokens=tokens,
        pr_refs=tuple(pr_refs), events=tuple(events), turns=tuple(turns))


def read(source: SourceConfig, ctx: CollectContext) -> SourceResult:
    if source.path is None:
        raise FileNotFoundError("T3 Code database path not set")
    sessions = []
    with open_sqlite_readonly(Path(source.path), ctx.sqlite) as conn:
        workspaces = {str(p["project_id"]): p["workspace_root"] for p in select_rows(
            conn, "projection_projects", ["project_id", "workspace_root"]) if p.get("workspace_root")}
        for row in select_rows(conn, "orchestration_v2_projection_threads",
                               ["thread_id", "project_id", "created_at", "updated_at", "payload_json"],
                               "ORDER BY thread_id"):
            updated = to_utc(row.get("updated_at"))
            if updated is not None and updated < ctx.since:
                continue
            session = _read_thread(conn, row, workspaces, ctx)
            if session is not None and session.ended_at >= ctx.since:
                sessions.append(session)
    return SourceResult(sessions=tuple(sessions))
