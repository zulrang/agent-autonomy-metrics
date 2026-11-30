"""Shared test helpers: temporary configs and a fixed salt."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_autonomy_metrics.config import Config, parse_config
from agent_autonomy_metrics.privacy import Salt

FIXED_SALT = Salt(bytes(range(32)))
FIXTURES = Path(__file__).resolve().parent / "fixtures"
GOLDEN = Path(__file__).resolve().parent / "golden"


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def make_config(self, **overrides) -> Config:
        data = {
            "config_version": 1,
            "host_label": "workstation-a",
            "isolated": False,
            "destination_dir": str(self.tmp / "out"),
            "state_dir": str(self.tmp / "state"),
            "sources": [],
        }
        data.update(overrides)
        return parse_config(data)

    def write_salt(self, config: Config, salt: Salt = FIXED_SALT) -> None:
        config.state_dir.mkdir(parents=True, exist_ok=True)
        (config.state_dir / "salt").write_text(salt.secret.hex() + "\n", encoding="ascii")


def assert_golden(test: unittest.TestCase, name: str, actual: str) -> None:
    """Compare `actual` with tests/golden/<name>. Set AAM_UPDATE_GOLDEN=1 to rewrite it."""
    import os

    path = GOLDEN / name
    if os.environ.get("AAM_UPDATE_GOLDEN") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(actual.encode("utf-8"))
    expected = path.read_bytes().decode("utf-8").replace("\r\n", "\n") if path.exists() else None
    test.assertIsNotNone(expected, f"missing golden file {path}; run with AAM_UPDATE_GOLDEN=1")
    test.maxDiff = None
    test.assertEqual(expected, actual)


def dump_database(db_path: Path) -> str:
    """Every table of a merged store as stable, normalized JSON."""
    import json
    import sqlite3

    db = sqlite3.connect(str(db_path))
    try:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        out = {}
        for table in tables:
            cursor = db.execute(f"SELECT * FROM {table}")
            cols = [d[0] for d in cursor.description]
            rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
            out[table] = sorted(rows, key=lambda r: json.dumps(r, sort_keys=True))
    finally:
        db.close()
    return json.dumps(out, indent=1, sort_keys=True) + "\n"


def source_golden(test: TempDirTestCase, reader, source: dict, golden_name: str,
                  since=None, now=None, privacy_level: str = "metadata") -> list:
    """Run one source reader over a fixture and compare its records with a golden file.

    The records are what `collect` would write: hashed with FIXED_SALT and
    stamped with a fixed collection time.
    """
    import json
    from datetime import datetime, timezone

    from agent_autonomy_metrics.collect import CollectContext, to_record
    from agent_autonomy_metrics.records import encode

    now = now or datetime(2026, 11, 29, 4, tzinfo=timezone.utc)
    since = since or datetime(2026, 11, 1, tzinfo=timezone.utc)
    config = test.make_config(sources=[source], privacy_level=privacy_level, isolated=True)
    src = config.sources[0]
    result = reader(src, CollectContext(since, now, FIXED_SALT, config.host_label, config.sqlite))
    records = [to_record(s, source_label=src.label, config=config, salt=FIXED_SALT, collected_at=now)
               for s in result.sessions]
    records.extend(result.prs)
    lines = sorted((encode(r) for r in records), key=lambda d: d["native_id"])
    assert_golden(test, golden_name, json.dumps(lines, indent=1, sort_keys=True) + "\n")
    return records
