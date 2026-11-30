"""Deterministic, versioned classifiers (ADR-0013).

`plain_text_ask` decides whether an assistant message that ends a turn asks
the human for input. The rules are versioned: a change to them bumps
`PLAIN_TEXT_ASK_VERSION`, so history can be reclassified.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

PLAIN_TEXT_ASK_VERSION = 1

_CODE_BLOCK_RE = re.compile(r"```.*?(```|\Z)", re.DOTALL)
_ASK_PHRASES = re.compile(
    r"\b(should i|shall i|do you want|would you like|would you prefer|which (one|option|approach) "
    r"(do|would|should)|let me know (whether|which|what|how)|please confirm|can you confirm|"
    r"could you confirm|want me to|ok to proceed|okay to proceed|go ahead\?)",
    re.IGNORECASE)


@dataclass(frozen=True)
class PlainTextAsk:
    """The part of a message that asks. Only its hash and length leave the host."""

    text: str


def _last_paragraph(text: str) -> str:
    without_code = _CODE_BLOCK_RE.sub(" ", text)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", without_code) if p.strip()]
    return paragraphs[-1] if paragraphs else ""


def plain_text_ask(message: str) -> Optional[PlainTextAsk]:
    """Version 1 rules.

    The message asks when its last paragraph, outside code blocks, ends with
    a question mark or contains a request phrase such as "should I" or
    "let me know whether". The asking part is that last paragraph.
    """
    paragraph = _last_paragraph(message)
    if not paragraph:
        return None
    stripped = paragraph.rstrip(" *_`)\"'")
    if stripped.endswith("?") or _ASK_PHRASES.search(paragraph):
        return PlainTextAsk(paragraph)
    return None
