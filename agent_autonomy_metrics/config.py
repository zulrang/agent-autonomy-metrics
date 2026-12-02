"""Config schema v1 (ADR-0030, ADR-0036, ADR-0039, ADR-0045): parse JSON into validated dataclasses.

A bad config fails at load time with a message naming the bad field.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from .model import HOST_LABEL_RE, PrivacyLevel, SourceKind

CONFIG_VERSION = 1
APP_DIR_NAME = "agent-autonomy-metrics"
_OWNER_RE = re.compile(r"^[A-Za-z0-9-]+(/[A-Za-z0-9_.-]+)?$")
_SOURCE_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")

# Built-in default paths, the same relative to the home directory on every OS.
# Hermes profiles and the T3 Code state directory have no verified default, so
# their config entries must name a path.
DEFAULT_PATHS = {
    SourceKind.CLAUDE_CODE: "~/.claude/projects",
    SourceKind.CODEX: "~/.codex/sessions",
    SourceKind.CURSOR_AGENT: "~/.cursor/projects",
}


class ConfigError(ValueError):
    """A config that cannot be used. The message names the bad field."""


class HostKind(str, Enum):
    """What a host does with its batches, derived from `isolated` and `pull`."""

    CENTRAL = "central"
    ISOLATED = "isolated"
    MEMBER = "member"


@dataclass(frozen=True)
class SourceConfig:
    kind: SourceKind
    label: Optional[str]
    enabled: bool
    path: Optional[Path]
    owners: Tuple[str, ...]
    # Hermes only: a `user` row starting with one of these came from an orchestrating agent (ADR-0043).
    orchestrator_prefixes: Tuple[str, ...]

    @property
    def display(self) -> str:
        return self.kind.value if self.label is None else f"{self.kind.value}:{self.label}"


@dataclass(frozen=True)
class PullTarget:
    host_label: str
    ssh_target: str
    remote_destination_dir: str
    expected_sources: Tuple[SourceKind, ...]


@dataclass(frozen=True)
class SqliteOptions:
    copy_fallback: bool = True
    allow_immutable: bool = False


@dataclass(frozen=True)
class LabelingConfig:
    """Stop-reason labeling by a model on this machine (ADR-0045). Off unless `enabled`."""

    enabled: bool = False
    endpoint: str = "http://127.0.0.1:11434/v1"
    model: str = "qwen3:4b"
    exclude_source_labels: Tuple[str, ...] = ()
    max_trees_per_run: int = 25
    timeout_seconds: int = 300


@dataclass(frozen=True)
class Config:
    host_label: str
    isolated: bool
    privacy_level: PrivacyLevel
    backfill_days: int
    lookback_days: int
    destination_dir: Path
    state_dir: Path
    sources: Tuple[SourceConfig, ...]
    sqlite: SqliteOptions
    pull: Tuple[PullTarget, ...]
    labeling: LabelingConfig = LabelingConfig()

    @property
    def host_kind(self) -> HostKind:
        if self.isolated:
            return HostKind.ISOLATED
        return HostKind.CENTRAL if self.pull else HostKind.MEMBER

    @property
    def enabled_sources(self) -> Tuple[SourceConfig, ...]:
        return tuple(s for s in self.sources if s.enabled)


# --- parsing helpers ----------------------------------------------------


class _Object:
    """A JSON object being parsed. Tracks the field path for error messages."""

    def __init__(self, data: Any, where: str) -> None:
        if not isinstance(data, dict):
            raise ConfigError(f"{where or 'config'}: expected a JSON object")
        self.data = data
        self.where = where

    def name(self, key: str) -> str:
        return f"{self.where}.{key}" if self.where else key

    def reject_unknown(self, allowed: Tuple[str, ...]) -> None:
        for key in self.data:
            if key == "_comment":
                continue
            if key not in allowed:
                raise ConfigError(f"{self.name(key)}: unknown key")

    def get(self, key: str, kind: type, default: Any = ..., *, nullable: bool = False) -> Any:
        if key not in self.data:
            if default is ...:
                raise ConfigError(f"{self.name(key)}: required")
            return default
        value = self.data[key]
        if value is None and nullable:
            return None
        if kind is int and isinstance(value, bool):
            raise ConfigError(f"{self.name(key)}: expected an integer")
        if not isinstance(value, kind):
            raise ConfigError(f"{self.name(key)}: expected {kind.__name__}")
        return value


def _expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path)))


def _days(obj: _Object, key: str, default: int) -> int:
    value = obj.get(key, int, default)
    if not 1 <= value <= 366:
        raise ConfigError(f"{obj.name(key)}: must be between 1 and 366")
    return value


def _source(raw: Any, where: str) -> SourceConfig:
    obj = _Object(raw, where)
    obj.reject_unknown(("kind", "label", "enabled", "path", "owners", "orchestrator_prefixes"))
    kind_name = obj.get("kind", str)
    try:
        kind = SourceKind(kind_name)
    except ValueError:
        raise ConfigError(f"{obj.name('kind')}: unknown source kind {kind_name!r}") from None
    label = obj.get("label", str, None)
    if label is not None and not _SOURCE_LABEL_RE.match(label):
        raise ConfigError(f"{obj.name('label')}: use letters, digits, '.', '_' or '-'")
    path = obj.get("path", str, None)
    if kind is SourceKind.GITHUB:
        if path is not None:
            raise ConfigError(f"{obj.name('path')}: the github source has no path")
        owners = obj.get("owners", list, [])
        for i, owner in enumerate(owners):
            if not isinstance(owner, str) or not _OWNER_RE.match(owner):
                raise ConfigError(f"{obj.name('owners')}[{i}]: expected 'owner' or 'owner/repo'")
    else:
        if "owners" in obj.data:
            raise ConfigError(f"{obj.name('owners')}: only the github source has owners")
        owners = []
        if path is None:
            if kind not in DEFAULT_PATHS:
                raise ConfigError(f"{obj.name('path')}: required for {kind.value} sources")
            path = DEFAULT_PATHS[kind]
    prefixes = obj.get("orchestrator_prefixes", list, [])
    if prefixes and kind is not SourceKind.HERMES:
        raise ConfigError(f"{obj.name('orchestrator_prefixes')}: only hermes sources have orchestrator prefixes")
    for i, prefix in enumerate(prefixes):
        if not isinstance(prefix, str) or not prefix.strip():
            raise ConfigError(f"{obj.name('orchestrator_prefixes')}[{i}]: expected non-empty text")
    enabled = obj.get("enabled", bool, True)
    if kind is SourceKind.GITHUB and enabled and not owners:
        raise ConfigError(f"{obj.name('owners')}: an enabled github source needs an allowlist (ADR-0031)")
    return SourceConfig(kind, label, enabled, None if path is None else _expand(path), tuple(owners),
                        tuple(prefixes))


def _pull_target(raw: Any, where: str) -> PullTarget:
    obj = _Object(raw, where)
    obj.reject_unknown(("host_label", "ssh_target", "remote_destination_dir", "expected_sources"))
    label = obj.get("host_label", str)
    if not HOST_LABEL_RE.match(label):
        raise ConfigError(f"{obj.name('host_label')}: use letters, digits, '.', '_' or '-'")
    target = obj.get("ssh_target", str)
    if not target or target.startswith("-") or any(c.isspace() for c in target):
        raise ConfigError(f"{obj.name('ssh_target')}: expected an SSH host such as 'workstation-a.example'")
    remote = obj.get("remote_destination_dir", str)
    if not remote:
        raise ConfigError(f"{obj.name('remote_destination_dir')}: required")
    expected = []
    for i, name in enumerate(obj.get("expected_sources", list)):
        try:
            expected.append(SourceKind(name))
        except ValueError:
            raise ConfigError(f"{obj.name('expected_sources')}[{i}]: unknown source kind {name!r}") from None
    return PullTarget(label, target, remote, tuple(expected))


def is_loopback_host(host: str) -> bool:
    """`localhost` or a loopback IP literal. Any other name could resolve off the machine."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _endpoint(obj: _Object) -> str:
    url = obj.get("endpoint", str, LabelingConfig.endpoint)
    where = obj.name("endpoint")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        parts.port  # raises on a malformed port
    except ValueError:
        raise ConfigError(f"{where}: not a valid URL") from None
    if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError(f"{where}: expected a plain http(s) URL such as 'http://127.0.0.1:11434/v1'")
    if not is_loopback_host(host):
        raise ConfigError(f"{where}: must be a loopback address (127.0.0.1, ::1 or localhost); "
                          "session text never leaves this machine (ADR-0045)")
    return url.rstrip("/")


def _labeling(raw: Any) -> LabelingConfig:
    obj = _Object(raw, "labeling")
    obj.reject_unknown(("enabled", "endpoint", "model", "exclude_source_labels", "max_trees_per_run",
                        "timeout_seconds"))
    model = obj.get("model", str, LabelingConfig.model)
    if not model.strip():
        raise ConfigError("labeling.model: expected a model name")
    excluded = obj.get("exclude_source_labels", list, [])
    for i, label in enumerate(excluded):
        if not isinstance(label, str) or not _SOURCE_LABEL_RE.match(label):
            raise ConfigError(f"labeling.exclude_source_labels[{i}]: expected a source label")
    max_trees = obj.get("max_trees_per_run", int, LabelingConfig.max_trees_per_run)
    if not 1 <= max_trees <= 10000:
        raise ConfigError("labeling.max_trees_per_run: must be between 1 and 10000")
    timeout = obj.get("timeout_seconds", int, LabelingConfig.timeout_seconds)
    if not 1 <= timeout <= 3600:
        raise ConfigError("labeling.timeout_seconds: must be between 1 and 3600")
    return LabelingConfig(obj.get("enabled", bool, False), _endpoint(obj), model, tuple(excluded), max_trees,
                          timeout)


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def parse_config(data: Any) -> Config:
    obj = _Object(data, "")
    obj.reject_unknown(("config_version", "host_label", "isolated", "privacy_level", "backfill_days",
                        "lookback_days", "destination_dir", "state_dir", "sources", "sqlite", "pull", "labeling"))
    version = obj.get("config_version", int)
    if version != CONFIG_VERSION:
        raise ConfigError(f"config_version: this collector reads version {CONFIG_VERSION}, not {version}")
    host_label = obj.get("host_label", str)
    if not HOST_LABEL_RE.match(host_label):
        raise ConfigError("host_label: use letters, digits, '.', '_' or '-' (a generic name, not the hostname)")
    isolated = obj.get("isolated", bool)
    level_name = obj.get("privacy_level", str, PrivacyLevel.METADATA.value)
    try:
        privacy_level = PrivacyLevel(level_name)
    except ValueError:
        raise ConfigError(f"privacy_level: expected 'metadata' or 'counts-only', not {level_name!r}") from None
    backfill_days = _days(obj, "backfill_days", 30)
    lookback_days = _days(obj, "lookback_days", 3)
    destination_dir = _expand(obj.get("destination_dir", str))
    state_dir = _expand(obj.get("state_dir", str))
    if _is_within(state_dir, destination_dir):
        raise ConfigError("state_dir: must not be inside destination_dir, or the salt could be pulled")

    sources = tuple(_source(raw, f"sources[{i}]") for i, raw in enumerate(obj.get("sources", list)))
    _check_source_labels(sources)

    sqlite_obj = _Object(obj.get("sqlite", dict, {}), "sqlite")
    sqlite_obj.reject_unknown(("copy_fallback", "allow_immutable"))
    sqlite = SqliteOptions(sqlite_obj.get("copy_fallback", bool, True), sqlite_obj.get("allow_immutable", bool, False))

    pull_raw = obj.get("pull", list, None)
    if pull_raw is not None and not pull_raw:
        raise ConfigError("pull: must list at least one host, or be left out")
    if pull_raw is not None and isolated:
        raise ConfigError("pull: an isolated host's data never leaves it, so it has no pull section (ADR-0006)")
    pull = tuple(_pull_target(raw, f"pull[{i}]") for i, raw in enumerate(pull_raw or []))
    labels = [p.host_label for p in pull]
    if len(set(labels)) != len(labels) or host_label in labels:
        raise ConfigError("pull: each host_label must appear once and differ from this host's own label")

    labeling = _labeling(obj.get("labeling", dict, {}))
    config = Config(host_label, isolated, privacy_level, backfill_days, lookback_days, destination_dir,
                    state_dir, sources, sqlite, pull, labeling)
    if labeling.enabled and config.host_kind is not HostKind.CENTRAL:
        raise ConfigError("labeling.enabled: only the central host labels stop reasons (ADR-0045)")
    if config.host_kind is HostKind.MEMBER and any(
            s.kind is SourceKind.GITHUB and s.enabled for s in sources):
        raise ConfigError("sources: only the central host or an isolated host reads GitHub (ADR-0017)")
    return config


def _check_source_labels(sources: Tuple[SourceConfig, ...]) -> None:
    by_kind: Dict[SourceKind, List[SourceConfig]] = {}
    for s in sources:
        by_kind.setdefault(s.kind, []).append(s)
    for kind, group in by_kind.items():
        if len(group) > 1:
            labels = [s.label for s in group]
            if None in labels:
                raise ConfigError(f"sources: kind {kind.value!r} appears more than once, so each needs a label")
            if len(set(labels)) != len(labels):
                raise ConfigError(f"sources: kind {kind.value!r} has a repeated label")
    if len(by_kind.get(SourceKind.GITHUB, [])) > 1:
        raise ConfigError("sources: a host has at most one github source")


def default_config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_DIR_NAME / "config.json"


def load_config(path: Optional[Path]) -> Config:
    path = path or default_config_path()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config {path}: {exc.strerror}") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"config {path} is not valid JSON (line {exc.lineno}): {exc.msg}") from None
    return parse_config(data)
