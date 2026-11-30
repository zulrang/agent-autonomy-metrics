"""Batch files: `<destination_dir>/<host_label>/<date>.jsonl` (ADR-0019, ADR-0037, ADR-0040).

A run on a date that already has a batch replaces that file. Records in the
old file that the new run did not collect again are carried into the new
file, so a short lookback run never erases what an earlier run that day
collected (for example a 30-day backfill).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Iterator, List, Optional, Sequence, Tuple

from .model import Record
from .records import UnknownSchemaVersion, decode, encode

BATCH_NAME_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.jsonl$")
MEMBER_RETENTION_DAYS = 14
RECEIPT_DIR = "pulled"
RECEIPT_SUFFIX = ".ok"


class BatchError(ValueError):
    """A batch line that cannot be read. The message names host, file and line."""


@dataclass(frozen=True)
class BatchLine:
    path: Path
    line: int
    record: Record


def batch_path(destination_dir: Path, host_label: str, day: date) -> Path:
    return destination_dir / host_label / f"{day.isoformat()}.jsonl"


def batch_date(path: Path):
    match = BATCH_NAME_RE.match(path.name)
    if match is None:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def read_batch(path: Path) -> Iterator[BatchLine]:
    """Yield every record in a batch. Any unreadable line raises a `BatchError`
    that names the host, file and line, never another exception type."""
    host = path.parent.name
    try:
        raw_lines = path.read_bytes().split(b"\n")
    except OSError as exc:
        raise BatchError(f"host {host}, file {path}: cannot read ({exc.strerror})") from None
    for number, raw in enumerate(raw_lines, start=1):
        try:
            text = raw.decode("utf-8").strip()
            if not text:
                continue
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            record = decode(data)
        except UnknownSchemaVersion as exc:
            raise BatchError(
                f"host {host}, file {path}, line {number}: record has schema_version {exc.version!r}, "
                "which this version does not know. Upgrade agent-autonomy-metrics on this host.") from None
        except Exception as exc:  # noqa: BLE001 - any damage to a line is reported the same way
            raise BatchError(f"host {host}, file {path}, line {number}: unreadable record "
                             f"({type(exc).__name__}: {exc})") from None
        yield BatchLine(path, number, record)


def write_batch(destination_dir: Path, host_label: str, day: date, records: Sequence[Record]) -> Path:
    """Write one batch atomically, carrying forward records this run did not re-collect."""
    path = batch_path(destination_dir, host_label, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_keys = {r.key for r in records}
    carried: List[Record] = []
    if path.exists():
        carried = [line.record for line in read_batch(path) if line.record.key not in new_keys]
    lines = [json.dumps(encode(r), sort_keys=True, ensure_ascii=False) for r in [*carried, *records]]
    fd, tmp = tempfile.mkstemp(prefix=".batch-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            for line in lines:
                handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path


def batch_files(destination_dir: Path) -> List[Path]:
    """Every batch file under the destination, for every host, in a stable order."""
    if not destination_dir.is_dir():
        return []
    found = []
    for host_dir in sorted(p for p in destination_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        found.extend(sorted(p for p in host_dir.iterdir() if p.is_file() and batch_date(p) is not None))
    return found


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def receipt_path(batch: Path) -> Path:
    """Where the central host leaves its pull receipt for `batch` (ADR-0040)."""
    return batch.parent / RECEIPT_DIR / (batch.name + RECEIPT_SUFFIX)


def receipt_body(sha256: str, pulled_at: str) -> str:
    return json.dumps({"sha256": sha256, "pulled_at": pulled_at}, sort_keys=True) + "\n"


def has_matching_receipt(batch: Path) -> bool:
    """True when a receipt exists and names the checksum of the batch as it is now."""
    receipt = receipt_path(batch)
    try:
        data = json.loads(receipt.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("sha256") == file_sha256(batch)


@dataclass(frozen=True)
class PruneResult:
    confirmed: Tuple[Path, ...]
    unreceipted_overdue: Tuple[Path, ...]

    @property
    def stale_since(self) -> Optional[date]:
        """The date of the oldest batch the central host should have pulled by now."""
        days = [batch_date(p) for p in self.unreceipted_overdue]
        return min(d for d in days if d is not None) if days else None


def overdue_cutoff(today: date, keep_days: int = MEMBER_RETENTION_DAYS) -> date:
    return today - timedelta(days=keep_days)


def review_batches(destination_dir: Path, host_label: str, today: date,
                   keep_days: int = MEMBER_RETENTION_DAYS) -> PruneResult:
    """Sort this host's old batches into prunable and overdue, deleting nothing."""
    host_dir = destination_dir / host_label
    if not host_dir.is_dir():
        return PruneResult((), ())
    cutoff = overdue_cutoff(today, keep_days)
    prunable: List[Path] = []
    overdue: List[Path] = []
    for path in sorted(host_dir.iterdir()):
        day = batch_date(path)
        if not path.is_file() or day is None or day >= cutoff:
            continue
        (prunable if has_matching_receipt(path) else overdue).append(path)
    return PruneResult(tuple(prunable), tuple(overdue))


def prune_batches(destination_dir: Path, host_label: str, today: date,
                  keep_days: int = MEMBER_RETENTION_DAYS) -> PruneResult:
    """Delete this host's batches the central host has pulled and confirmed (ADR-0040).

    A batch is deleted only when a pull receipt matching its checksum exists
    and it is dated more than `keep_days` before today. Age alone never
    deletes: an unreceipted batch stays however old it is, and is reported
    so a broken pull is visible.
    """
    review = review_batches(destination_dir, host_label, today, keep_days)
    for path in review.confirmed:
        path.unlink()
        receipt_path(path).unlink()
    return review
