"""Input and plain-text-ask bookkeeping for sources whose responders are all `unknown`.

Used by the Codex and Cursor readers (docs/extraction.md). The first input is
the Assignment. A later input is an `answer` when the agent's last message
before a Stop was a plain-text ask, else a `follow_up`.
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from ..classify import PLAIN_TEXT_ASK_VERSION, plain_text_ask
from ..model import Ask, AskType, Assignment, Event, Intervention, InterventionKind, Responder
from ..privacy import Hasher, normalize_text


class InputLog:
    def __init__(self, salt: Hasher) -> None:
        self.salt = salt
        self.events: List[Event] = []
        self.has_assignment = False
        self._last_text: Optional[str] = None
        self._last_text_at: Optional[datetime] = None
        self._ask_open = False

    def agent_text(self, text: str, at: datetime) -> None:
        self._last_text, self._last_text_at = text, at

    def drop_agent_text(self) -> None:
        """The agent kept working after the text, so it was not the last message before a Stop."""
        self._last_text = None

    def stop(self) -> None:
        """The agent stopped: its last message may be a plain-text ask."""
        if self._last_text is not None and self._last_text_at is not None:
            ask = plain_text_ask(self._last_text)
            if ask is not None:
                self.events.append(Ask(self._last_text_at, AskType.PLAIN_TEXT, self.salt.hash_text(ask.text),
                                       len(normalize_text(ask.text)), PLAIN_TEXT_ASK_VERSION, Responder.UNKNOWN, None))
                self._ask_open = True
        self._last_text = None

    def interrupt(self, at: datetime, responder: Responder) -> None:
        """An interrupt is a Stop, so the agent's last message before it may be an ask."""
        self.stop()
        self.events.append(Intervention(at, InterventionKind.INTERRUPT, responder))

    def user_input(self, at: datetime, responder: Responder) -> None:
        if not self.has_assignment:
            self.has_assignment = True
            self.events.append(Assignment(at, responder))
            return
        self.stop()
        kind = InterventionKind.FOLLOW_UP
        if self._ask_open:
            kind = InterventionKind.ANSWER
            self._answer_open_ask(at, responder)
        self.events.append(Intervention(at, kind, responder))

    def _answer_open_ask(self, at: datetime, responder: Responder) -> None:
        self._ask_open = False
        for i in range(len(self.events) - 1, -1, -1):
            event = self.events[i]
            if isinstance(event, Ask) and event.ask_type is AskType.PLAIN_TEXT and event.answered_at is None:
                self.events[i] = Ask(event.at, event.ask_type, event.text_hash, event.length,
                                     event.classifier_version, responder, at)
                return
