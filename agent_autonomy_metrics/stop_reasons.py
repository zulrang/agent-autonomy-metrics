"""Why a human-assigned Session tree stopped: the pure core of stop-reason labeling (ADR-0045).

The session's own harness answers the question, in a fork of the session it
already holds. This module owns what aam asks (a fixed prompt that carries no
session text), how a reply becomes a label, and which trees are due.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# Bump when the prompt or the reply parsing changes, so labels made under different rules are not mixed.
LABELER_VERSION = 1

# Opens every prompt aam sends. A transcript whose prompt starts with it is a labeler session, which the
# collectors drop whole, so a fork that a harness persisted anyway never counts as work.
LABELER_MARKER = "[aam-stop-label]"


class StopReason(str, Enum):
    DONE = "done"
    BLOCKED_ON_HUMAN = "blocked_on_human"
    BLOCKED_ON_CREDENTIAL = "blocked_on_credential"
    GAVE_UP = "gave_up"
    WRONG_DIRECTION = "wrong_direction"
    TOOL_FAILURE = "tool_failure"
    OTHER = "other"


LABELS_TEXT = """done - the work is finished and was reported complete.
blocked_on_human - the agent stopped to wait for a person's decision, answer, approval or review.
blocked_on_credential - the agent needs a login, token, password, key or access that only a person can provide.
gave_up - the agent stopped without finishing and without asking for anything specific.
wrong_direction - the work went the wrong way: the user corrected, redirected or stopped it.
tool_failure - a tool, command, build, network or service error stopped the work.
other - none of the above."""


def is_labeler_prompt(text: str) -> bool:
    return text.lstrip().startswith(LABELER_MARKER)


def resume_prompt() -> str:
    """Sent into a fork of the session itself: the model already has the whole conversation, so no text is sent."""
    return (f"{LABELER_MARKER} v{LABELER_VERSION}. This is an automated measurement, not a task. Do not use "
            "tools and do not continue the work. Why did the work in this conversation stop at the end of the "
            "agent's (your) last turn before this message? Answer with exactly one label and nothing else:\n"
            + LABELS_TEXT)


class Speaker(str, Enum):
    AGENT = "agent"
    USER = "user"


@dataclass(frozen=True)
class Utterance:
    speaker: Speaker
    text: str


def eval_prompt(utterances: Sequence[Utterance]) -> str:
    """For the synthetic evaluation set, which has no real session to fork: the conversation is in the prompt."""
    lines = "\n\n".join(f"{u.speaker.value.upper()}: {u.text}" for u in utterances)
    return (f"{LABELER_MARKER} v{LABELER_VERSION}. This is an automated measurement, not a task. Do not use "
            "tools. Below is a conversation between a user and an AI coding agent. Why did the agent's work stop "
            "at the end of the conversation? Answer with exactly one label and nothing else:\n" + LABELS_TEXT
            + "\n\nCONVERSATION\n\n" + lines)


_THINK_RE = re.compile(r"<think>.*?(</think>|\Z)", re.DOTALL | re.IGNORECASE)
_LABELS = {r.value: r for r in StopReason}


def parse_reply(reply: str) -> Optional[StopReason]:
    """The label a model replied with, or None when the reply is not exactly one label.
    A reasoning block, a `label:` prefix, surrounding quotes, backticks and a final period are tolerated."""
    text = _THINK_RE.sub("", reply).strip().lower()
    if text.startswith("label:"):
        text = text[len("label:"):]
    return _LABELS.get(text.strip().strip("`'\".").strip())


# --- which trees are due ---------------------------------------------------------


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


@dataclass(frozen=True)
class Window:
    """A tree is due when its last activity is no earlier than `active_after` and no later than `idle_since`."""

    active_after: datetime
    idle_since: datetime

    def __post_init__(self) -> None:
        if self.active_after > self.idle_since:
            raise ValueError("the window opens after it closes")


def tree_stops(rows: Iterable[SessionRow], host_label: str, sources: Collection[str],
               excluded_labels: Collection[str], labeled_at: Mapping[str, datetime],
               window: Window) -> List[TreeStop]:
    """Trees to label now, newest stop first. A tree qualifies when a human assigned its root, it was
    collected on this host (the session lives here), its stop is in a source enabled for labeling, no
    record joined into it has an excluded source label, its last activity falls inside `window`, and it
    has no label at this LABELER_VERSION made after that activity (a tree that went on is labeled again)."""
    trees: Dict[str, List[SessionRow]] = {}
    for row in rows:
        trees.setdefault(row.tree_key, []).append(row)
    stops = []
    for tree_key, members in trees.items():
        root = next((r for r in members if r.key == tree_key), None)
        if root is None or root.assignment_responder != "human" or root.host_label != host_label:
            continue
        if any(label in excluded_labels for r in members for label in (r.source_label, *r.contributing_labels)):
            continue
        last = max(r.ended_at for r in members)
        if not window.active_after <= last <= window.idle_since:
            continue
        if tree_key in labeled_at and labeled_at[tree_key] >= last:
            continue
        # The root is top level even when it has a parent: the merge roots a parent-link cycle there.
        top = max((r for r in members if r.parent_key is None or r is root), key=lambda r: (r.ended_at, r.key))
        if top.source in sources:
            stops.append(TreeStop(tree_key, top.ended_at, top.source, top.source_label, top.native_id))
    stops.sort(key=lambda s: (s.ended_at, s.tree_key), reverse=True)
    return stops
