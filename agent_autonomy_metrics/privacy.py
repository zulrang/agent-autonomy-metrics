"""Salt, keyed hashes and repository identity (ADR-0012, ADR-0029, ADR-0035, ADR-0039).

Text never leaves this module: callers pass text in and get a keyed hash out.
"""
from __future__ import annotations

import configparser
import hashlib
import hmac
import os
import re
import secrets
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

from .config import Config, HostKind

SALT_FILE = "salt"
_SALT_RE = re.compile(r"^[0-9a-f]{64}$")


class SaltMissing(RuntimeError):
    """A member host has no shared salt yet. The message says how to fix it."""


class Hasher(Protocol):
    """What a source reader may do with the salt: hash, never read it."""

    @property
    def epoch(self) -> str: ...

    def hash_text(self, text: str) -> str: ...

    def hash_branch(self, branch: str) -> str: ...

    def hash_path(self, path: str) -> str: ...


@dataclass(frozen=True)
class Salt:
    """The installation's hashing key. Never written outside `state_dir`."""

    secret: bytes

    def __repr__(self) -> str:
        return "Salt(<hidden>)"

    @property
    def epoch(self) -> str:
        """Names the recurrence epoch without revealing the salt."""
        return hashlib.sha256(b"agent-autonomy-metrics/epoch\0" + self.secret).hexdigest()[:8]

    def hash_text(self, text: str) -> str:
        return keyed_hash(self, "text", normalize_text(text))

    def hash_branch(self, branch: str) -> str:
        return keyed_hash(self, "branch", branch.strip())

    def hash_path(self, path: str) -> str:
        return keyed_hash(self, "path", path)


def keyed_hash(salt: Salt, domain: str, value: str) -> str:
    message = domain.encode("utf-8") + b"\0" + value.encode("utf-8")
    return hmac.new(salt.secret, message, hashlib.sha256).hexdigest()[:16]


def normalize_text(text: str) -> str:
    """Normalize text so trivially different spellings hash alike."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.split())


def _read_salt(path: Path) -> Salt:
    """Read a salt, tolerating the encodings a hand copy on Windows can produce."""
    raw = path.read_bytes()
    text = ""
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = raw.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
        if _SALT_RE.match(text):
            break
    if not _SALT_RE.match(text):
        raise SaltMissing(f"{path} is not a salt file (expected 64 hex characters). "
                          "Copy it again from the central host as a plain file, for example with scp.")
    return Salt(bytes.fromhex(text))


def load_salt(config: Config, *, create: bool) -> Salt:
    """Load the salt from `state_dir`.

    A central or isolated host generates one on first use when `create` is
    set. A member host never does: it must use the central host's salt, or
    cross-host matching would silently break (ADR-0035).
    """
    path = config.state_dir / SALT_FILE
    if path.exists():
        return _read_salt(path)
    if config.host_kind is HostKind.MEMBER:
        raise SaltMissing(
            f"no salt at {path}. This host shares the central host's salt: copy the salt file from the "
            "central host's state_dir into this host's state_dir by hand (see docs/setup.md), then run again.")
    if not create:
        raise SaltMissing(f"no salt at {path}. Run `collect` once to create it.")
    config.state_dir.mkdir(parents=True, exist_ok=True)
    value = secrets.token_hex(32)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(value + "\n")
    return Salt(bytes.fromhex(value))


# --- repository identity (ADR-0029) -------------------------------------

_SEGMENT = r"([A-Za-z0-9_.-]+)"
_NETWORK_URL_RE = re.compile(
    r"^(?:https?|ssh|git|git\+ssh|ssh\+git)://(?:[^@/\s]+@)?[^/\s]+/+" + _SEGMENT + "/" + _SEGMENT + r"/?$")
_SCP_LIKE_RE = re.compile(r"^(?:[^@/\s]+@)?[^:/\\\s]{2,}:(?!/)" + _SEGMENT + "/" + _SEGMENT + r"/?$")


def owner_name_from_remote(url: str) -> Optional[str]:
    """`owner/name` from a network git remote, dropping host, scheme and credentials.

    Only `<scheme>://[user@]host/owner/name` and scp-like `[user@]host:owner/name`
    qualify. Local paths, `file://` URLs, drive letters and remotes whose path
    isn't exactly two segments return None, so the caller falls back to a
    keyed hash: a path could hold a user name (ADR-0029).
    """
    text = url.strip()
    match = _NETWORK_URL_RE.match(text) or _SCP_LIKE_RE.match(text)
    if match is None:
        return None
    owner, name = match.group(1), match.group(2)
    if name.endswith(".git"):
        name = name[:-4]
    if not name or owner in (".", "..") or name in (".", ".."):
        return None
    return f"{owner}/{name}"


def _git_dir(start: Path) -> Optional[Path]:
    for directory in (start, *start.parents):
        dot_git = directory / ".git"
        if dot_git.is_dir():
            return dot_git
        if dot_git.is_file():
            text = dot_git.read_text(encoding="utf-8", errors="replace").strip()
            if text.startswith("gitdir:"):
                git_dir = Path(text[len("gitdir:"):].strip())
                return git_dir if git_dir.is_absolute() else (directory / git_dir)
    return None


def _common_dir(git_dir: Path) -> Path:
    common = git_dir / "commondir"
    if common.is_file():
        target = Path(common.read_text(encoding="utf-8").strip())
        return target if target.is_absolute() else (git_dir / target)
    return git_dir


def remote_url_for(cwd: Path) -> Optional[str]:
    """The `origin` remote (or the only remote) of the git checkout holding `cwd`."""
    try:
        git_dir = _git_dir(cwd)
        if git_dir is None:
            return None
        parser = configparser.RawConfigParser(strict=False)
        parser.read(str(_common_dir(git_dir) / "config"), encoding="utf-8")
    except (OSError, configparser.Error):
        return None
    remotes = {}
    for section in parser.sections():
        match = re.match(r'^remote "(.+)"$', section)
        if match and parser.has_option(section, "url"):
            remotes[match.group(1)] = parser.get(section, "url")
    if "origin" in remotes:
        return remotes["origin"]
    if len(remotes) == 1:
        return next(iter(remotes.values()))
    return None


def repository_identity(salt: Salt, *, cwd: Optional[str], remote_url: Optional[str] = None) -> Optional[str]:
    """`owner/name` when a remote is known, else `h:<keyed hash of the path>`. Never a path."""
    if remote_url is None and cwd and Path(cwd).is_absolute():
        remote_url = remote_url_for(Path(cwd))
    if remote_url:
        name = owner_name_from_remote(remote_url)
        if name is not None:
            return name
    if cwd:
        return "h:" + salt.hash_path(cwd)
    return None
