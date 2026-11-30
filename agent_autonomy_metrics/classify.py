"""Deterministic, versioned classifiers (ADR-0013).

`plain_text_ask` decides whether an assistant message that ends a turn asks
the human for input. The rules are versioned: a change to them bumps
`PLAIN_TEXT_ASK_VERSION`, so history can be reclassified.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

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


def _last_paragraph(text: str) -> Tuple[str, str]:
    """The last paragraph that isn't only code: (its text, its text with code masked out).

    Code blocks are masked with spaces of the same length, so blank lines inside
    code don't split paragraphs and paragraph spans line up with the original.
    """
    masked = _CODE_BLOCK_RE.sub(lambda m: " " * len(m.group(0)), text)
    spans = [(m.start(), m.end()) for m in re.finditer(r"(?:(?!\n\s*\n)[\s\S])+", masked)
             if masked[m.start():m.end()].strip()]
    if not spans:
        return "", ""
    start, end = spans[-1]
    return text[start:end].strip(), masked[start:end].strip()


def plain_text_ask(message: str) -> Optional[PlainTextAsk]:
    """Version 1 rules.

    The message asks when its last paragraph, outside code blocks, ends with
    a question mark or contains a request phrase such as "should I" or
    "let me know whether". The asking part is that last paragraph.
    """
    paragraph, prose = _last_paragraph(message)
    if not prose:
        return None
    stripped = prose.rstrip(" *_`)\"'")
    if stripped.endswith("?") or _ASK_PHRASES.search(prose):
        return PlainTextAsk(paragraph)
    return None
