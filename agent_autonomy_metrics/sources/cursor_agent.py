"""Cursor agent transcripts: `~/.cursor/projects/*/agent-transcripts/**/*.jsonl`.

A deliberately minimal reader (docs/extraction.md). Cursor documents no
transcript format, so it uses only fields that public community samples show:
a line is `{"role", "message": {"content": [text | tool_use blocks]}}`. There
are no per-line timestamps, no tokens, no tool results and nothing about who
typed or approved anything, so every responder and every role is `unknown`
(ADR-0009, ADR-0010). The format is ASSUMED, not verified against real data.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from ..collect import CollectContext, CollectedSession, SourceResult
from ..config import SourceConfig
from ..model import Responder, SessionRef, SessionRole, SourceKind, Turn
from ..privacy import Hasher
from .common import long_path, modified_since, pr_refs_in, read_json_lines, to_utc
from .inputs import InputLog

_TIMESTAMP_RE = re.compile(r"<timestamp>(.*?)</timestamp>", re.DOTALL)
_MONTHS = {name[:3]: number for number, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"), start=1)}
_TAG_RE = re.compile(r"^(?:[A-Za-z]+,\s*)?([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4}),?\s+(\d{1,2}):(\d{2})\s*([AaPp][Mm])$")


def tag_time(text: str) -> Optional[datetime]:
    """The `<timestamp>` tag in user text, such as `Thursday, Jul 23, 2026, 11:20 PM`.

    Parsed with English names directly, not `strptime`, whose month, weekday
    and AM/PM names follow the process locale. It carries no zone, so it is
    read as UTC.
    """
    match = _TIMESTAMP_RE.search(text)
    if match is None:
        return None
    value = " ".join(match.group(1).split())
    parts = _TAG_RE.match(value)
    if parts is None:
        return to_utc(value)
    month = _MONTHS.get(parts.group(1).lower()[:3])
    hour, minute = int(parts.group(4)), int(parts.group(5))
    if month is None or not 1 <= hour <= 12:
        return None
    hour = hour % 12 + (12 if parts.group(6).lower() == "pm" else 0)
    try:
        return datetime(int(parts.group(3)), month, int(parts.group(2)), hour, minute, tzinfo=timezone.utc)
    except ValueError:
        return None


def _blocks(line: Dict[str, Any]) -> List[Dict[str, Any]]:
    message = line.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _user_text(line: Dict[str, Any]) -> str:
    return "\n".join(str(b.get("text", "")) for b in _blocks(line) if b.get("type") == "text")


def read_transcript(path: Path, salt: Hasher) -> Optional[CollectedSession]:
    lines = [line for _, line in read_json_lines(path) if line.get("role") in ("user", "assistant")]
    try:
        mtime = datetime.fromtimestamp(os.stat(long_path(str(path))).st_mtime, timezone.utc)
    except OSError:
        return None
    stamps = [t for t in (tag_time(_user_text(l)) for l in lines if l["role"] == "user") if t is not None]
    started = min(stamps) if stamps else mtime
    ended = max([mtime, started] + stamps)
    log = InputLog(salt)
    at = started  # the latest time the transcript has shown so far; unstamped lines take it
    turns: List[Turn] = []
    turn_at: Optional[datetime] = None
    tools = 0
    pr_refs: List[str] = []
    for line in lines:
        blocks = _blocks(line)
        pr_refs.extend(pr_refs_in(json.dumps(blocks)))
        if line["role"] == "assistant":
            for block in blocks:
                if block.get("type") == "tool_use":
                    log.drop_agent_text()
                    tools += 1
                elif block.get("type") == "text" and block.get("text"):
                    log.agent_text(str(block["text"]), at)
            continue
        text = _user_text(line)
        if not text.strip():
            continue
        if turn_at is not None:
            turns.append(Turn(turn_at, turn_at, tools))  # no timestamps inside a turn: its length is unknown
        at = max(at, tag_time(text) or at)
        log.user_input(at, Responder.UNKNOWN)
        turn_at, tools = at, 0
    if turn_at is None:
        return None
    turns.append(Turn(turn_at, turn_at, tools))
    log.stop()
    native_id, parent = path.stem, None
    if path.parent.name == "subagents":
        conversation = path.parent.parent.name
        native_id, parent = f"{conversation}/{path.stem}", SessionRef(SourceKind.CURSOR_AGENT, conversation)
    return CollectedSession(
        source=SourceKind.CURSOR_AGENT, native_id=native_id, started_at=started, ended_at=ended,
        role=SessionRole.UNKNOWN, parent=parent, pr_refs=tuple(pr_refs), events=tuple(log.events),
        turns=tuple(turns))


def transcript_files(root: Path) -> Iterator[Path]:
    if root.is_dir():
        yield from sorted(root.glob("*/agent-transcripts/**/*.jsonl"))


def read(source: SourceConfig, ctx: CollectContext) -> SourceResult:
    root = source.path
    if root is None or not root.is_dir():
        raise FileNotFoundError("Cursor projects directory not found")
    sessions = []
    for path in transcript_files(root):
        if not modified_since(path, ctx.since):
            continue
        session = read_transcript(path, ctx.salt)
        if session is not None and session.ended_at >= ctx.since:
            sessions.append(session)
    return SourceResult(sessions=tuple(sessions))
