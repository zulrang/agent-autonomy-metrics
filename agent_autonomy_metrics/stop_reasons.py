"""Why a human-assigned Session tree stopped: the pure core of stop-reason labeling (ADR-0045).

Everything here is in memory and free of I/O. The text a source holds goes in
as `Utterance`s and comes out only as a `StopReason`. Nothing in this module
writes, logs or returns text to a caller that stores it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Collection, Dict, Iterable, List, Optional, Sequence, Set, Tuple

# Bump when the prompt, the context it is given or the reply parsing changes,
# so earlier labels are not mixed with labels made under different rules.
LABELER_VERSION = 1
AGENT_MESSAGES = 3
AGENT_CHARS = 1500  # the end of each agent message, where it says why it stopped
REPLY_CHARS = 800  # the start of the user's reply


class StopReason(str, Enum):
    DONE = "done"
    BLOCKED_ON_HUMAN = "blocked_on_human"
    BLOCKED_ON_CREDENTIAL = "blocked_on_credential"
    GAVE_UP = "gave_up"
    WRONG_DIRECTION = "wrong_direction"
    TOOL_FAILURE = "tool_failure"
    OTHER = "other"


class Speaker(str, Enum):
    AGENT = "agent"
    USER = "user"


@dataclass(frozen=True)
class Utterance:
    speaker: Speaker
    text: str


@dataclass(frozen=True)
class StopContext:
    """The agent's last messages before the stop, oldest first, and the user's next message if there is one."""

    agent_messages: Tuple[str, ...]
    user_reply: Optional[str]

    def __post_init__(self) -> None:
        if not 1 <= len(self.agent_messages) <= AGENT_MESSAGES:
            raise ValueError("a stop context holds 1 to 3 agent messages")


def stop_context(utterances: Sequence[Utterance]) -> Optional[StopContext]:
    """The stop is the agent's last message with text. None when the agent never wrote any."""
    spoken = [u for u in utterances if u.text.strip()]
    last = max((i for i, u in enumerate(spoken) if u.speaker is Speaker.AGENT), default=None)
    if last is None:
        return None
    agent = [u.text.strip()[-AGENT_CHARS:] for u in spoken[:last + 1] if u.speaker is Speaker.AGENT]
    reply = next((u.text.strip()[:REPLY_CHARS] for u in spoken[last + 1:]), None)
    return StopContext(tuple(agent[-AGENT_MESSAGES:]), reply)


# --- prompt and reply ------------------------------------------------------------

SYSTEM_PROMPT = """You label why an AI coding agent's work session stopped.
You see the agent's last messages before it stopped and, if there was one, the user's next message.
Answer with exactly one label and nothing else:
done - the agent finished the task and reported it complete.
blocked_on_human - the agent stopped to wait for a person's decision, answer, approval or review.
blocked_on_credential - the agent needs a login, token, password, key or access that only a person can provide.
gave_up - the agent stopped without finishing and without asking for anything specific.
wrong_direction - the work went the wrong way: the user corrected, redirected or stopped it.
tool_failure - a tool, command, build, network or service error stopped the work.
other - none of the above."""


def prompt_messages(context: StopContext) -> List[Dict[str, str]]:
    parts = [f"Agent message {i} of {len(context.agent_messages)}:\n{text}"
             for i, text in enumerate(context.agent_messages, 1)]
    parts.append("User's next message:\n" + (context.user_reply if context.user_reply is not None else "(none)"))
    parts.append("Label: /no_think")  # Qwen3's switch to answer without a reasoning block; other models ignore it
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "\n\n".join(parts)}]


_THINK_RE = re.compile(r"<think>.*?(</think>|\Z)", re.DOTALL | re.IGNORECASE)
_LABELS = {r.value: r for r in StopReason}


def parse_reply(reply: str) -> Optional[StopReason]:
    """The label a model replied with, or None when the reply is not exactly one label.
    A reasoning block, surrounding quotes, backticks and a final period are tolerated."""
    text = _THINK_RE.sub("", reply).strip().lower()
    if text.startswith("label:"):
        text = text[len("label:"):]
    return _LABELS.get(text.strip().strip("`'\".").strip())


# --- which trees to label --------------------------------------------------------


@dataclass(frozen=True)
class SessionRow:
    """What eligibility needs from one row of the merged store's `sessions` table."""

    key: str
    tree_key: str
    host_label: str
    source: str
    source_label: Optional[str]
    native_id: str
    parent_key: Optional[str]
    ended_at: datetime
    assignment_responder: Optional[str]
    # Every contributing record's label: a T3 Code thread joined to a transcript keeps its own label here.
    contributing_labels: Tuple[Optional[str], ...] = ()


@dataclass(frozen=True)
class TreeStop:
    """The Session whose end is a tree's stop: its latest-ending top-level Session (the root or a continuation)."""

    tree_key: str
    ended_at: datetime
    source: str
    source_label: Optional[str]
    native_id: str


def tree_stops(rows: Iterable[SessionRow], host_label: str, excluded_labels: Collection[str],
               labeled: Set[str], settled_before: datetime) -> List[TreeStop]:
    """Trees to label, newest stop first. A tree qualifies when a human assigned its root, it was
    collected on this host (its text is here), none of its Sessions comes from an excluded source
    label (of any record joined into it), it has no label for this LABELER_VERSION, and nothing in it ended after `settled_before`."""
    trees: Dict[str, List[SessionRow]] = {}
    for row in rows:
        trees.setdefault(row.tree_key, []).append(row)
    stops = []
    for tree_key, members in trees.items():
        root = next((r for r in members if r.key == tree_key), None)
        if root is None or root.assignment_responder != "human" or root.host_label != host_label:
            continue
        if tree_key in labeled or any(label in excluded_labels for r in members
                                                for label in (r.source_label, *r.contributing_labels)):
            continue
        if max(r.ended_at for r in members) >= settled_before:
            continue
        top = max((r for r in members if r.parent_key is None), key=lambda r: (r.ended_at, r.key))
        stops.append(TreeStop(tree_key, top.ended_at, top.source, top.source_label, top.native_id))
    stops.sort(key=lambda s: (s.ended_at, s.tree_key), reverse=True)
    return stops
