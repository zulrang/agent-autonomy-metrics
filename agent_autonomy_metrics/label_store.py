"""Where stop-reason labels live (ADR-0045).

`<state_dir>/labels.sqlite` owns them, because `merged.sqlite` is rebuilt
from batches on every merge (ADR-0019) and labels are not in batches. Each
merge copies them into `merged.sqlite`, and `label` refreshes that copy after
a run. A row is only (tree_key, labeler_version, reason, model, labeled_at):
no text, prompt or model output has a column to go into.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Set

from .model import format_time, parse_time
from .stop_reasons import StopReason

LABELS_DB = "labels.sqlite"

STOP_LABELS_TABLE = """
CREATE TABLE IF NOT EXISTS stop_labels (
  tree_key TEXT NOT NULL, labeler_version INTEGER NOT NULL, reason TEXT NOT NULL, model TEXT NOT NULL,
  labeled_at TEXT NOT NULL, PRIMARY KEY (tree_key, labeler_version)
);
"""


@dataclass(frozen=True)
class StopLabel:
    tree_key: str
    labeler_version: int
    reason: StopReason
    model: str
    labeled_at: datetime

    def row(self):
        return (self.tree_key, self.labeler_version, self.reason.value, self.model, format_time(self.labeled_at))


def read_labels(path: Path) -> List[StopLabel]:
    if not path.exists():
        return []
    db = sqlite3.connect(str(path))
    try:
        rows = db.execute("SELECT tree_key, labeler_version, reason, model, labeled_at FROM stop_labels "
                          "ORDER BY tree_key, labeler_version").fetchall()
    finally:
        db.close()
    return [StopLabel(r[0], r[1], StopReason(r[2]), r[3], parse_time(r[4])) for r in rows]


def labeled_trees(path: Path, labeler_version: int) -> Set[str]:
    return {label.tree_key for label in read_labels(path) if label.labeler_version == labeler_version}


def save_label(path: Path, label: StopLabel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path))
    try:
        db.executescript(STOP_LABELS_TABLE)
        db.execute("INSERT OR REPLACE INTO stop_labels VALUES (?,?,?,?,?)", label.row())
        db.commit()
    finally:
        db.close()


def copy_labels(db: sqlite3.Connection, labels_path: Path) -> int:
    """Replace the merged store's copy of the labels with the owning store's rows."""
    labels = read_labels(labels_path)
    db.executescript(STOP_LABELS_TABLE)
    db.execute("DELETE FROM stop_labels")
    db.executemany("INSERT INTO stop_labels VALUES (?,?,?,?,?)", [label.row() for label in labels])
    return len(labels)
