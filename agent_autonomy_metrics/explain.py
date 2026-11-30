"""`explain <hash>`: find the ask text behind a keyed hash, on this host only (ADR-0028).

It re-reads this host's own sources with this host's salt and prints any
matching ask text to the terminal. It never writes the text anywhere: not to
the destination, the state directory, or a log.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable, List, Mapping

from .collect import CollectContext, SourceReader
from .config import Config, SqliteOptions
from .model import SourceKind
from .privacy import Salt, load_salt

EXPLAIN_LOOKBACK_DAYS = 3650


class RecordingSalt:
    """Hashes exactly like the host's salt, and remembers the text whose hash
    matches the one being explained. It lives only in memory."""

    def __init__(self, salt: Salt, wanted: str) -> None:
        self._salt = salt
        self.wanted = wanted
        self.matches: List[str] = []

    @property
    def epoch(self) -> str:
        return self._salt.epoch

    def hash_text(self, text: str) -> str:
        digest = self._salt.hash_text(text)
        if digest == self.wanted and text not in self.matches:
            self.matches.append(text)
        return digest

    def hash_branch(self, branch: str) -> str:
        return self._salt.hash_branch(branch)

    def hash_path(self, path: str) -> str:
        return self._salt.hash_path(path)


def explain(config: Config, text_hash: str, readers: Mapping[SourceKind, SourceReader],
            log: Callable[[str], None]) -> List[str]:
    salt = RecordingSalt(load_salt(config, create=False), text_hash.strip().lower())
    now = datetime.now(timezone.utc)
    # No copy fallback: a copy of a conversation database would be the text written to disk (ADR-0028).
    sqlite = SqliteOptions(copy_fallback=False, allow_immutable=config.sqlite.allow_immutable)
    ctx = CollectContext(now - timedelta(days=EXPLAIN_LOOKBACK_DAYS), now, salt, config.host_label, sqlite)
    for source in config.enabled_sources:
        reader = readers.get(source.kind)
        if reader is None or source.kind is SourceKind.GITHUB:
            continue
        try:
            reader(source, ctx)
        except Exception as exc:  # noqa: BLE001 - one unreadable source must not hide the others
            log(f"{source.display}: could not read ({type(exc).__name__})")
    return salt.matches
