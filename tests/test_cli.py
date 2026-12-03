"""End to end through the real entry point: collect, merge, report and status on synthetic fixtures."""
import json
import subprocess
import sys
from pathlib import Path

from tests.helpers import FIXTURES, TempDirTestCase

ROOT = Path(__file__).resolve().parent.parent


class CliEndToEndTest(TempDirTestCase):
    def run_aam(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "aam.py"), "--config", str(self.config_path), *args],
                              capture_output=True, text=True, cwd=str(self.tmp))

    def test_isolated_host_daily_run_writes_batch_store_and_report(self):
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps({
            "config_version": 1, "host_label": "laptop-a", "isolated": True, "backfill_days": 366,
            "destination_dir": str(self.tmp / "out"), "state_dir": str(self.tmp / "state"),
            "sources": [{"kind": "claude_code", "path": str(FIXTURES / "claude_code" / "basic" / "projects")},
                        {"kind": "hermes", "label": "default", "path": str(self.tmp / "missing.db")}],
        }), encoding="utf-8")
        daily = self.run_aam("run-daily", "--end", "2026-11-29")
        self.assertEqual(1, daily.returncode, "the missing Hermes database fails that source, not the run")
        self.assertIn("claude_code: 5 sessions", daily.stderr)
        self.assertIn("hermes:default: failed", daily.stderr)
        self.assertIn("Human interventions per Session tree", daily.stdout)
        self.assertTrue((self.tmp / "state" / "report" / "report.html").exists())
        self.assertTrue((self.tmp / "state" / "merged.sqlite").exists())
        [batch] = list((self.tmp / "out" / "laptop-a").glob("*.jsonl"))
        text = batch.read_text(encoding="utf-8")
        self.assertNotIn("/home/user", text)
        self.assertNotIn("password reset", text)
        status = self.run_aam("status")
        self.assertEqual(0, status.returncode, status.stdout + status.stderr)
        self.assertIn("keeps every batch", status.stdout)

    def test_a_bad_config_names_the_field_without_a_traceback(self):
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps({"config_version": 1, "host_label": "a", "isolated": True,
                                                "destination_dir": "o", "state_dir": "s", "sorces": []}),
                                    encoding="utf-8")
        result = self.run_aam("collect")
        self.assertEqual(2, result.returncode)
        self.assertEqual("error: sorces: unknown key\n", result.stderr)
