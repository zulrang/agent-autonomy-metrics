"""Helpers every source reader shares: file access, timestamps, and evidence scanning."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple
from urllib.parse import quote

from ..config import SqliteOptions
from ..model import GhPost, Waits

WINDOWS_MAX_PATH = 260

# --- files ----------------------------------------------------------------


def long_path(path: str, platform: str = sys.platform) -> str:
    """On Windows, prefix long absolute paths with `\\\\?\\` so `open()` works
    even when long paths are disabled (docs/sources.md)."""
    if platform != "win32" or path.startswith("\\\\?\\") or len(path) < WINDOWS_MAX_PATH:
        return path
    normalized = path.replace("/", "\\")
    if normalized.startswith("\\\\"):
        return "\\\\?\\UNC\\" + normalized[2:]
    return "\\\\?\\" + normalized


def read_json_lines(path: Path) -> Iterator[Tuple[int, Dict[str, Any]]]:
    """Yield (line number, object) for each JSON object line. Lines that are
    not JSON objects are skipped, and CRLF endings parse like LF."""
    with open(long_path(str(path)), "r", encoding="utf-8", errors="replace", newline="") as handle:
        for number, raw in enumerate(handle, start=1):
            text = raw.strip()
            if not text:
                continue
            try:
                value = json.loads(text)
            except ValueError:
                continue
            if isinstance(value, dict):
                yield number, value


def modified_since(path: Path, since: datetime) -> bool:
    try:
        mtime = os.stat(long_path(str(path))).st_mtime
    except OSError:
        return False
    return datetime.fromtimestamp(mtime, timezone.utc) >= since


# --- timestamps -----------------------------------------------------------


def to_utc(value: Any) -> Optional[datetime]:
    """Normalize ISO-8601 text, epoch seconds, or epoch milliseconds to UTC."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            seconds = value / 1000.0 if value > 1e11 else float(value)
            return datetime.fromtimestamp(seconds, timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None  # NaN, infinity, or outside what this platform's clock can represent
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if re.fullmatch(r"-?\d+(\.\d+)?", text):
            return to_utc(float(text))
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        match = re.fullmatch(r"(.*T\d\d:\d\d:\d\d)\.(\d+)(.*)", text)
        if match:
            text = f"{match.group(1)}.{(match.group(2) + '000000')[:6]}{match.group(3)}"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


# --- turn wait timing (ADR-0046) --------------------------------------------


class WaitClock:
    """Splits one turn's wall-clock time into inference waits and tool waits.

    A source's fold drives it with the turn's events in line order. It does no I/O.

    - Inference is time from an input to the model (the turn's start, a tool batch's end, a
      notification, a steer) to the model's next output or tool call. The clock is **live** from an
      input until a reply is marked final. Output that arrives while it is not live, with no input
      asking for it (a delivery appended long after a finished reply), adds nothing.
    - Later lines of the reply that just ended (the same `message`) still count, because a harness
      may write one reply as several lines.
    - Tool calls that overlap form one batch. The batch's wall-clock span, from the first call
      issued to the last result returned, is one tool wait, so overlapping calls count once.
    - A batch marked `timed=False` (a delegation to a subagent, a question for a person, a result
      a person held open) adds nothing, because its time is not the tools' time.
    - An unfinished batch at the end of the turn adds nothing.

    A time earlier than one already seen is moved up to it, so out-of-order lines can never make
    a span negative.
    """

    def __init__(self, at: datetime) -> None:
        self.begin(at)

    def begin(self, at: datetime) -> None:
        self._begin = self._last = self._mark = at
        self._open: Set[str] = set()
        self._batch_start = at
        self._excluded = False
        self._live = True
        self._ended: Optional[str] = None
        self._spans: List[Tuple[datetime, datetime, bool]] = []  # (start, end, is_tool)

    def _tick(self, at: datetime) -> datetime:
        self._last = max(self._last, at)
        return self._last

    @property
    def awaiting_model(self) -> bool:
        """True from an input until a reply is final, or while calls are open."""
        return self._live or bool(self._open)

    def _asked(self, message: Optional[str]) -> bool:
        return self._live or (message is not None and message == self._ended)

    def _inference_until(self, at: datetime) -> None:
        if at > self._mark:
            self._spans.append((self._mark, at, False))
        self._mark = at

    def input(self, at: datetime) -> None:
        """Something was sent to the model: a notification, a steer, a prompt."""
        at = self._tick(at)
        if not self._live and not self._open:
            self._mark = at  # already awaiting the model: the wait began earlier and goes on
        self._live, self._ended = True, None

    def output(self, at: datetime, message: Optional[str] = None, final: bool = False) -> None:
        at = self._tick(at)
        if self._open:
            return
        if self._asked(message):
            self._inference_until(at)
        if final:
            self._live, self._ended = False, message

    def call_issued(self, at: datetime, call_id: str, timed: bool = True, message: Optional[str] = None) -> None:
        at = self._tick(at)
        if not self._open:
            if self._asked(message):
                self._inference_until(at)
            self._batch_start, self._excluded = at, False
        self._open.add(call_id)
        self._excluded = self._excluded or not timed

    def call_returned(self, at: datetime, call_id: str, timed: bool = True) -> None:
        if call_id not in self._open:
            return
        at = self._tick(at)
        self._open.discard(call_id)
        self._excluded = self._excluded or not timed
        if not self._open:
            if not self._excluded:
                self._spans.append((self._batch_start, at, True))
            self._mark = at
            self._live, self._ended = True, None

    def abandon(self, at: datetime) -> None:
        """The open calls will never return (an interrupt, a killed process). Their time is nobody's."""
        at = self._tick(at)
        self._open.clear()
        self._mark = at
        self._live, self._ended = False, None

    def waits(self, until: Optional[datetime] = None) -> Waits:
        """The totals so far, rounded down to whole milliseconds. Records keep times to the millisecond,
        and rounding each total down keeps their sum inside the turn however its ends are cut.
        `until` drops anything after it, so a turn whose recorded end falls before its last event
        still holds its waits."""
        total = {False: timedelta(0), True: timedelta(0)}
        for start, end, is_tool in self._spans:
            end = end if until is None else min(end, until)
            if end > start:
                total[is_tool] += end - start
        millisecond = timedelta(milliseconds=1)
        return Waits((total[False] // millisecond) / 1000, (total[True] // millisecond) / 1000)


# --- SQLite -----------------------------------------------------------------


def readonly_uri(path: Path, immutable: bool = False) -> str:
    """A read-only SQLite URI. The path is percent-quoted, so `#` or `?` in a
    directory name can't cut it short, and a Windows drive gets its leading slash."""
    posix = Path(path).resolve().as_posix()
    if not posix.startswith("/"):
        posix = "/" + posix
    return "file:" + quote(posix, safe="/:") + "?mode=ro" + ("&immutable=1" if immutable else "")


@contextmanager
def open_sqlite_readonly(path: Path, options: SqliteOptions) -> Iterator[sqlite3.Connection]:
    """Open a source database read-only (docs/sources.md).

    Tries `mode=ro`; if that fails and `copy_fallback` is set, copies the
    database and its `-wal` file to a temp directory and reads the copy;
    `immutable=1` is tried only when `allow_immutable` is set.
    """
    if not Path(path).is_file():
        raise FileNotFoundError(f"no database at {path}")
    attempts: List[str] = []
    conn = None
    try:
        conn = sqlite3.connect(readonly_uri(path), uri=True)
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    except sqlite3.Error as exc:
        attempts.append(f"mode=ro: {exc}")
        if conn is not None:
            conn.close()
    else:
        try:
            yield conn
        finally:
            conn.close()
        return
    if options.copy_fallback:
        tmp = tempfile.mkdtemp(prefix="aam-sqlite-")
        try:
            copy = Path(tmp) / Path(path).name
            shutil.copy2(str(path), str(copy))
            for suffix in ("-wal", "-shm"):
                side = Path(str(path) + suffix)
                if side.exists():
                    shutil.copy2(str(side), str(copy) + suffix)
            conn = sqlite3.connect(str(copy))
            try:
                yield conn
            finally:
                conn.close()
            return
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if options.allow_immutable:
        conn = sqlite3.connect(readonly_uri(path, immutable=True), uri=True)
        try:
            yield conn
        finally:
            conn.close()
        return
    raise sqlite3.OperationalError("cannot open read-only: " + "; ".join(attempts))


def columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def select_rows(conn: sqlite3.Connection, table: str, wanted: List[str], where: str = "",
                params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
    """Select columns by name. Columns this database lacks come back as None."""
    present = set(columns(conn, table))
    picked = [c for c in wanted if c in present]
    if not picked:
        return []
    cursor = conn.execute(f"SELECT {', '.join(picked)} FROM {table} {where}", params)
    rows = []
    for values in cursor:
        row = dict.fromkeys(wanted)
        row.update(zip(picked, values))
        rows.append(row)
    return rows


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def load_json(text: Any) -> Any:
    if not isinstance(text, (str, bytes)):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


# --- evidence in text -------------------------------------------------------

PR_URL_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([1-9]\d*)(?!\d)")
COMMENT_REF_RE = re.compile(r"#(issuecomment-|discussion_r|pullrequestreview-)(\d+)(?!\d)")
_REF_KIND = {"issuecomment-": "issue_comment", "discussion_r": "review_comment", "pullrequestreview-": "review"}
_GH_POST_RE = re.compile(
    r"\bgh\s+(?:pr\s+(?:comment|review)|issue\s+comment|api\b[^\n]*?(?:/comments|/reviews|/replies|graphql))",
    re.IGNORECASE)
_GH_PR_ARG_RE = re.compile(r"\bgh\s+pr\s+(?:comment|review)\s+(\d+)\b")
_GH_REPO_FLAG_RE = re.compile(r"(?:--repo|-R)[ =]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")
_GH_API_PR_RE = re.compile(r"repos/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/(?:pulls|issues)/(\d+)(?!\d)")
_GIT_COMMAND_RE = re.compile(r"^\s*(?:cd\s+\S+\s*&&\s*)?git\b")
_SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")


def pr_refs_in(text: str) -> List[str]:
    return [f"{m.group(1)}/{m.group(2)}#{m.group(3)}" for m in PR_URL_RE.finditer(text)]


def comment_refs_in(text: str) -> Tuple[str, ...]:
    """Comment and review refs in posting-call output, as `<comment kind>:<id>`."""
    return tuple(dict.fromkeys(f"{_REF_KIND[kind]}:{number}" for kind, number in COMMENT_REF_RE.findall(text)))


def gh_post_from_command(command: str, result_text: str, at: datetime,
                         repository: Optional[str]) -> Optional[GhPost]:
    """A GitHub posting call in a shell command, with the PR it targets and the
    IDs its output returned (ADR-0015 transcript evidence)."""
    if not _GH_POST_RE.search(command):
        return None
    pr = None
    urls = pr_refs_in(command)
    api = _GH_API_PR_RE.search(command)
    number = _GH_PR_ARG_RE.search(command)
    repo_flag = _GH_REPO_FLAG_RE.search(command)
    if urls:
        pr = urls[0]
    elif api:
        pr = f"{api.group(1)}/{api.group(2)}#{api.group(3)}"
    elif number and (repo_flag or (repository and "/" in repository and not repository.startswith("h:"))):
        pr = f"{repo_flag.group(1) if repo_flag else repository}#{number.group(1)}"
    return GhPost(at, pr, comment_refs_in(result_text))


def commit_shas_from(command: str, result_text: str) -> List[str]:
    """Commit SHAs printed by a git command (for head-SHA PR linking)."""
    if not _GIT_COMMAND_RE.match(command):
        return []
    return [sha for sha in _SHA_RE.findall(result_text) if any(c.isalpha() for c in sha)]
