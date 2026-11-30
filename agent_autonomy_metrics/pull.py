"""The central host pulls each member host's batch files over SSH (ADR-0020, ADR-0036).

`scp` is used because it also works against the Windows OpenSSH server,
whose remote shell is `cmd.exe`. Pulled files are checked before they are
moved into place: a file whose records name another host is refused. After
a batch is stored durably, the puller writes a receipt back to the host,
which is the only thing that lets the host delete that batch (ADR-0040).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from .batch import (
    RECEIPT_DIR,
    RECEIPT_SUFFIX,
    BatchError,
    batch_date,
    file_sha256,
    read_batch,
    receipt_body,
)
from .config import Config, PullTarget
from .model import format_time

Runner = Callable[[Sequence[str]], int]

# A member that accepts the connection and then hangs must not stall the
# other hosts' pulls or the merge.
SSH_OPTIONS = ["-o", "ConnectTimeout=30", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
SCP_TIMEOUT_SECONDS = 1800


@dataclass(frozen=True)
class PullResult:
    host_label: str
    copied: Tuple[str, ...]
    error: str = ""


def remote_path(target: PullTarget) -> str:
    """The remote batch directory. A leading `~/` is dropped: scp and sftp resolve
    relative paths against the login home on every OS, `cmd.exe` included."""
    base = target.remote_destination_dir.replace("\\", "/").rstrip("/")
    if base == "~":
        base = "."
    elif base.startswith("~/"):
        base = base[2:]
    return f"{base}/{target.host_label}"


def scp_pull_command(target: PullTarget, local_dir: Path) -> List[str]:
    return ["scp", "-B", "-q", *SSH_OPTIONS, "-r", f"{target.ssh_target}:{remote_path(target)}", str(local_dir)]


def scp_receipt_command(target: PullTarget, receipts_dir: Path) -> List[str]:
    """Copies the local `pulled/` directory into the host's batch directory,
    adding to any receipts already there."""
    return ["scp", "-B", "-q", *SSH_OPTIONS, "-r", str(receipts_dir), f"{target.ssh_target}:{remote_path(target)}"]


def run_command(argv: Sequence[str]) -> int:
    try:
        return subprocess.run(list(argv), check=False, timeout=SCP_TIMEOUT_SECONDS).returncode
    except subprocess.TimeoutExpired:
        return 124


def _validate(path: Path, host_label: str) -> None:
    for line in read_batch(path):
        if line.record.host_label != host_label:
            raise BatchError(f"{path.name}: holds records for host {line.record.host_label!r}, "
                             f"expected {host_label!r}")


def _fsync_file(path: Path) -> None:
    with path.open("rb+") as handle:
        os.fsync(handle.fileno())


def _fsync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _store_durably(staged: Path, dest: Path) -> str:
    """Move a verified batch into the central store and return the checksum
    of the stored copy, read back from disk."""
    expected = file_sha256(staged)
    _fsync_file(staged)
    os.replace(str(staged), str(dest))
    _fsync_dir(dest.parent)
    stored = file_sha256(dest)
    if stored != expected:
        raise BatchError(f"{dest.name}: stored copy does not match the pulled copy")
    return stored


def pull_one(config: Config, target: PullTarget, runner: Runner = run_command, *,
             now: Optional[datetime] = None) -> PullResult:
    """Pull one host's batches, then write receipts back for every batch stored (ADR-0040)."""
    now = now or datetime.now(timezone.utc)
    staging_root = Path(tempfile.mkdtemp(prefix=".pull-", dir=str(config.destination_dir)))
    try:
        code = runner(scp_pull_command(target, staging_root))
        if code != 0:
            return PullResult(target.host_label, (), f"scp exited with status {code}")
        staged = staging_root / target.host_label
        if not staged.is_dir():
            return PullResult(target.host_label, (), "no batch directory on the remote host")
        dest = config.destination_dir / target.host_label
        dest.mkdir(parents=True, exist_ok=True)
        receipts = staging_root / ".receipts" / RECEIPT_DIR
        receipts.mkdir(parents=True)
        copied: List[str] = []
        error = ""
        for path in sorted(staged.iterdir()):
            if not path.is_file() or batch_date(path) is None:
                continue
            try:
                _validate(path, target.host_label)
                checksum = _store_durably(path, dest / path.name)
            except BatchError as exc:
                error = str(exc)
                continue
            (receipts / (path.name + RECEIPT_SUFFIX)).write_text(
                receipt_body(checksum, format_time(now)), encoding="utf-8")
            copied.append(path.name)
        if copied:
            code = runner(scp_receipt_command(target, receipts))
            if code != 0:
                error = error or f"batches pulled, but writing receipts failed (scp status {code})"
        return PullResult(target.host_label, tuple(copied), error)
    finally:
        shutil.rmtree(str(staging_root), ignore_errors=True)


def pull_all(config: Config, runner: Runner = run_command) -> List[PullResult]:
    """Pull every host. One host's failure never stops the others."""
    config.destination_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for target in config.pull:
        try:
            results.append(pull_one(config, target, runner))
        except Exception as exc:  # noqa: BLE001 - isolate each host
            results.append(PullResult(target.host_label, (), f"{type(exc).__name__}: {exc}"))
    return results
