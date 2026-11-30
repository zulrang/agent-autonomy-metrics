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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
from urllib.parse import quote

from ..config import SqliteOptions
from ..model import GhPost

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
