"""Where stop-reason labels live (ADR-0045).

`<state_dir>/labels.sqlite` owns them, because `merged.sqlite` is rebuilt
from batches on every merge (ADR-0019) and labels are not in batches. Each
merge copies them into `merged.sqlite`, and `label` refreshes that copy after
a run. A row is the tree, the label, who made it (labeler version, harness,
model), when, and the token and cost counts the harness reported: no text,
prompt or reply has a column to go into.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .model import format_time, parse_time
from .stop_reasons import StopReason

LABELS_DB = "labels.sqlite"

STOP_LABELS_TABLE = """
CREATE TABLE IF NOT EXISTS stop_labels (
  tree_key TEXT NOT NULL, labeler_version INTEGER NOT NULL, reason TEXT NOT NULL, harness TEXT NOT NULL,
  model TEXT, labeled_at TEXT NOT NULL, input_tokens INTEGER, cache_read_tokens INTEGER,
  cache_write_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, PRIMARY KEY (tree_key, labeler_version)
);
"""


@dataclass(frozen=True)
class StopLabel:
    tree_key: str
    labeler_version: int
    reason: StopReason
    harness: str
    model: Optional[str]
    labeled_at: datetime
    input_tokens: Optional[int] = None
    cache_read_tokens: Optional[int] = None
    cache_write_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cost_usd: Optional[float] = None

    def row(self):
        return (self.tree_key, self.labeler_version, self.reason.value, self.harness, self.model,
                format_time(self.labeled_at), self.input_tokens, self.cache_read_tokens, self.cache_write_tokens,
                self.output_tokens, self.cost_usd)


_COLUMNS = ("tree_key, labeler_version, reason, harness, model, labeled_at, input_tokens, cache_read_tokens, "
            "cache_write_tokens, output_tokens, cost_usd")
_MARKS = ",".join("?" * 11)


def read_labels(path: Path) -> List[StopLabel]:
    if not path.exists():
        return []
    db = sqlite3.connect(str(path))
    try:
        rows = db.execute(f"SELECT {_COLUMNS} FROM stop_labels ORDER BY tree_key, labeler_version").fetchall()
    finally:
        db.close()
    return [StopLabel(r[0], r[1], StopReason(r[2]), r[3], r[4], parse_time(r[5]), *r[6:]) for r in rows]


def labeled_at(path: Path, labeler_version: int) -> Dict[str, datetime]:
    """When each tree was last labeled at this labeler version."""
    return {label.tree_key: label.labeled_at for label in read_labels(path) if label.labeler_version == labeler_version}


def save_label(path: Path, label: StopLabel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path))
    try:
        db.executescript(STOP_LABELS_TABLE)
        db.execute(f"INSERT OR REPLACE INTO stop_labels ({_COLUMNS}) VALUES ({_MARKS})", label.row())
        db.commit()
    finally:
        db.close()


def copy_labels(db: sqlite3.Connection, labels_path: Path) -> int:
    """Replace the merged store's copy of the labels with the owning store's rows."""
    labels = read_labels(labels_path)
    db.executescript(STOP_LABELS_TABLE)
    db.execute("DELETE FROM stop_labels")
    db.executemany(f"INSERT INTO stop_labels ({_COLUMNS}) VALUES ({_MARKS})", [label.row() for label in labels])
    return len(labels)
