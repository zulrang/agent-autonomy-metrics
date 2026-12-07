"""JSON codec for snapshot records (ADR-0019, ADR-0038).

`encode` turns a record into a plain dict for a batch line. `decode` parses a
batch line back into a validated record and refuses schema versions it does
not know.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .model import (
    KNOWN_SCHEMA_VERSIONS,
    Ask,
    AskType,
    Assignment,
    Comment,
    CommentKind,
    Event,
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
    Record,
    Responder,
    RunRecord,
    SessionRecord,
    SessionRef,
    SessionRole,
    SessionSummary,
    Severity,
    SourceKind,
    SourceRun,
    SourceStatus,
    Tokens,
    Turn,
    Waits,
    format_time,
    parse_time,
)


class UnknownSchemaVersion(ValueError):
    def __init__(self, version: Any) -> None:
        super().__init__(f"unknown schema_version {version!r}")
        self.version = version


def _t(value):
    return None if value is None else format_time(value)


def _pt(value):
    return None if value is None else parse_time(value)


def _ref(ref: Optional[SessionRef]):
    if ref is None:
        return None
    return {"source": ref.source.value, "native_id": ref.native_id, "source_label": ref.source_label}


def _pref(data) -> Optional[SessionRef]:
    if data is None:
        return None
    return SessionRef(SourceKind(data["source"]), data["native_id"], data.get("source_label"))


def _encode_turn(t: Turn, schema_version: int) -> Dict[str, Any]:
    out = {"started_at": _t(t.started_at), "ended_at": _t(t.ended_at), "tool_calls": t.tool_calls,
           "input_tokens": t.input_tokens, "output_tokens": t.output_tokens}
    if schema_version >= 3:
        out["inference_seconds"] = None if t.waits is None else t.waits.inference_seconds
        out["tool_seconds"] = None if t.waits is None else t.waits.tool_seconds
    return out


def _decode_turn(d: Dict[str, Any], schema_version: int) -> Turn:
    waits = None
    if schema_version >= 3:
        inference, tool = d["inference_seconds"], d["tool_seconds"]
        if (inference is None) != (tool is None):
            raise ValueError("a turn has both waits or neither")
        waits = None if inference is None else Waits(float(inference), float(tool))
    return Turn(parse_time(d["started_at"]), parse_time(d["ended_at"]), int(d["tool_calls"]),
                d["input_tokens"], d["output_tokens"], waits)


def _encode_event(event: Event) -> Dict[str, Any]:
    if isinstance(event, Assignment):
        return {"kind": "assignment", "at": _t(event.at), "responder": event.responder.value}
    if isinstance(event, Intervention):
        return {"kind": "intervention", "at": _t(event.at), "intervention": event.kind.value,
                "responder": event.responder.value}
    if isinstance(event, Ask):
        return {"kind": "ask", "at": _t(event.at), "ask_type": event.ask_type.value,
                "text_hash": event.text_hash, "length": event.length,
                "classifier_version": event.classifier_version,
                "responder": event.responder.value, "answered_at": _t(event.answered_at)}
    if isinstance(event, PermissionRequest):
        return {"kind": "permission_request", "at": _t(event.at), "tool": event.tool,
                "outcome": event.outcome.value, "responder": event.responder.value,
                "decided_at": _t(event.decided_at)}
    raise TypeError(f"not an event: {event!r}")


def _decode_event(data: Dict[str, Any]) -> Event:
    kind = data["kind"]
    if kind == "assignment":
        return Assignment(parse_time(data["at"]), Responder(data["responder"]))
    if kind == "intervention":
        return Intervention(parse_time(data["at"]), InterventionKind(data["intervention"]),
                            Responder(data["responder"]))
    if kind == "ask":
        return Ask(parse_time(data["at"]), AskType(data["ask_type"]), data["text_hash"],
                   int(data["length"]), data["classifier_version"], Responder(data["responder"]),
                   _pt(data["answered_at"]))
    if kind == "permission_request":
        return PermissionRequest(parse_time(data["at"]), data["tool"], PermissionOutcome(data["outcome"]),
                                 Responder(data["responder"]), _pt(data["decided_at"]))
    raise ValueError(f"unknown event kind {kind!r}")


def _encode_session(r: SessionRecord) -> Dict[str, Any]:
    s = r.summary
    return {
        "record": "session",
        "schema_version": r.schema_version,
        "host_label": r.host_label,
        "source": r.source.value,
        "source_label": r.source_label,
        "native_id": r.native_id,
        "collected_at": _t(r.collected_at),
        "privacy_level": r.privacy_level.value,
        "salt_epoch": r.salt_epoch,
        "started_at": _t(r.started_at),
        "ended_at": _t(r.ended_at),
        "repository": r.repository,
        "branch_hash": r.branch_hash,
        "role": r.role.value,
        "parent": _ref(r.parent),
        "continues": _ref(r.continues),
        "provider_ref": _ref(r.provider_ref),
        "segments": r.segments,
        "end_reason": r.end_reason,
        "errors": r.errors,
        "cost_usd": r.cost_usd,
        "tokens": {"input": r.tokens.input, "output": r.tokens.output,
                   "cache_read": r.tokens.cache_read, "cache_write": r.tokens.cache_write},
        "pr_refs": list(r.pr_refs),
        "commit_shas": list(r.commit_shas),
        "gh_posts": [{"at": _t(p.at), "pr": p.pr, "refs": list(p.refs)} for p in r.gh_posts],
        "events": [_encode_event(e) for e in r.events],
        "turns": [_encode_turn(t, r.schema_version) for t in r.turns],
        "summary": {
            "assignment_responder": None if s.assignment_responder is None else s.assignment_responder.value,
            "interventions": dict(s.interventions),
            "asks": dict(s.asks),
            "permission_requests": dict(s.permission_requests),
            "turns": s.turns,
            "tool_calls": s.tool_calls,
            "active_seconds": s.active_seconds,
        },
    }


def _decode_session(d: Dict[str, Any]) -> SessionRecord:
    s = d["summary"]
    tok = d["tokens"]
    return SessionRecord(
        host_label=d["host_label"],
        source=SourceKind(d["source"]),
        source_label=d["source_label"],
        native_id=d["native_id"],
        collected_at=parse_time(d["collected_at"]),
        privacy_level=PrivacyLevel(d["privacy_level"]),
        salt_epoch=d["salt_epoch"],
        started_at=parse_time(d["started_at"]),
        ended_at=parse_time(d["ended_at"]),
        repository=d["repository"],
        branch_hash=d["branch_hash"],
        role=SessionRole(d["role"]),
        parent=_pref(d["parent"]),
        continues=_pref(d["continues"]),
        provider_ref=_pref(d["provider_ref"]),
        segments=int(d["segments"]),
        end_reason=d["end_reason"],
        errors=int(d["errors"]),
        cost_usd=d["cost_usd"],
        tokens=Tokens(tok["input"], tok["output"], tok["cache_read"], tok["cache_write"]),
        pr_refs=tuple(d["pr_refs"]),
        commit_shas=tuple(d["commit_shas"]),
        gh_posts=tuple(GhPost(parse_time(p["at"]), p["pr"], tuple(p["refs"])) for p in d["gh_posts"]),
        events=tuple(_decode_event(e) for e in d["events"]),
        turns=tuple(_decode_turn(t, d["schema_version"]) for t in d["turns"]),
        summary=SessionSummary(
            assignment_responder=None if s["assignment_responder"] is None else Responder(s["assignment_responder"]),
            interventions=dict(s["interventions"]),
            asks=dict(s["asks"]),
            permission_requests=dict(s["permission_requests"]),
            turns=int(s["turns"]),
            tool_calls=int(s["tool_calls"]),
            active_seconds=float(s["active_seconds"]),
        ),
        schema_version=d["schema_version"],
    )


def _encode_pr(r: PrRecord) -> Dict[str, Any]:
    return {
        "record": "pr",
        "schema_version": r.schema_version,
        "host_label": r.host_label,
        "source": SourceKind.GITHUB.value,
        "native_id": r.native_id,
        "repository": r.repository,
        "number": r.number,
        "collected_at": _t(r.collected_at),
        "state": r.state.value,
        "created_at": _t(r.created_at),
        "closed_at": _t(r.closed_at),
        "merged_at": _t(r.merged_at),
        "head_branch_hash": r.head_branch_hash,
        "head_sha": r.head_sha,
        "comments": [{"comment_id": c.comment_id, "kind": c.kind.value, "created_at": _t(c.created_at),
                      "review_state": c.review_state, "author_is_bot": c.author_is_bot,
                      "is_bugbot": c.is_bugbot, "has_agent_marker": c.has_agent_marker,
                      "agent_id": c.agent_id} for c in r.comments],
        "findings": [{"bug_id": f.bug_id, "severity": f.severity.value, "created_at": _t(f.created_at),
                      "outcome": f.outcome.value, "fixed_at": _t(f.fixed_at)} for f in r.findings],
    }


def _decode_pr(d: Dict[str, Any]) -> PrRecord:
    return PrRecord(
        host_label=d["host_label"],
        repository=d["repository"],
        number=int(d["number"]),
        collected_at=parse_time(d["collected_at"]),
        state=PrState(d["state"]),
        created_at=parse_time(d["created_at"]),
        closed_at=_pt(d["closed_at"]),
        merged_at=_pt(d["merged_at"]),
        head_branch_hash=d["head_branch_hash"],
        head_sha=d["head_sha"],
        comments=tuple(Comment(c["comment_id"], CommentKind(c["kind"]), parse_time(c["created_at"]),
                               c["review_state"], bool(c["author_is_bot"]), bool(c["is_bugbot"]),
                               bool(c["has_agent_marker"]), c["agent_id"]) for c in d["comments"]),
        findings=tuple(Finding(f["bug_id"], Severity(f["severity"]), parse_time(f["created_at"]),
                               FindingOutcome(f["outcome"]), _pt(f["fixed_at"])) for f in d["findings"]),
        schema_version=d["schema_version"],
    )


def _encode_run(r: RunRecord) -> Dict[str, Any]:
    return {
        "record": "run",
        "schema_version": r.schema_version,
        "host_label": r.host_label,
        "collected_at": _t(r.collected_at),
        "since": _t(r.since),
        "sources": [{"kind": s.kind.value, "label": s.label, "status": s.status.value, "error": s.error}
                    for s in r.sources],
    }


def _decode_run(d: Dict[str, Any]) -> RunRecord:
    return RunRecord(
        host_label=d["host_label"],
        collected_at=parse_time(d["collected_at"]),
        since=parse_time(d["since"]),
        sources=tuple(SourceRun(SourceKind(s["kind"]), s["label"], SourceStatus(s["status"]), s["error"])
                      for s in d["sources"]),
        schema_version=d["schema_version"],
    )


def encode(record: Record) -> Dict[str, Any]:
    if isinstance(record, SessionRecord):
        return _encode_session(record)
    if isinstance(record, PrRecord):
        return _encode_pr(record)
    if isinstance(record, RunRecord):
        return _encode_run(record)
    raise TypeError(f"not a record: {record!r}")


_DECODERS = {"session": _decode_session, "pr": _decode_pr, "run": _decode_run}


def decode(data: Dict[str, Any]) -> Record:
    version = data.get("schema_version")
    if version not in KNOWN_SCHEMA_VERSIONS:
        raise UnknownSchemaVersion(version)
    kind = data.get("record")
    if kind not in _DECODERS:
        raise ValueError(f"unknown record type {kind!r}")
    record = _DECODERS[kind](data)
    if version == 1 and isinstance(record, SessionRecord) and any(
            isinstance(e, Ask) and e.text_hash is None for e in record.events):
        raise ValueError("schema_version 1 has no ask without a text hash")
    return record


def encode_all(records: List[Record]) -> List[Dict[str, Any]]:
    return [encode(r) for r in records]
