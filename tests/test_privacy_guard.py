"""Privacy guard (ADR-0008, ADR-0033).

Scans every file in the repository, docs and ADRs included, and fails on
personal-data patterns. Everything is allowlist-based, so the guard itself
never has to name the data it keeps out.
"""
from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path
from typing import Iterable, List, Tuple

ROOT = Path(__file__).resolve().parent.parent

GENERIC_USERS = {"user", "username", "you", "me", "example", "alice", "bob", "runner", "dev"}
GENERIC_HOST_RE = re.compile(r"^(workstation|laptop|central|example|host)(-[a-z0-9]+)?$")
GENERIC_LOGINS = {"example-user", "example-org", "example-reviewer", "octocat", "cursor", "cursor[bot]",
                  "actions", "apps", "orgs"}
GENERIC_EMAIL_DOMAIN_RE = re.compile(r"(^|\.)example\.(com|org|net)$|\.example$|^noreply\.github\.com$|"
                                     r"^users\.noreply\.github\.com$")

HOME_PATTERNS = (
    re.compile(r"/home/([A-Za-z0-9._-]+)"),
    re.compile(r"/Users/([A-Za-z0-9._-]+)"),
    re.compile(r"[A-Za-z]:(?:\\\\|\\|/)+Users(?:\\\\|\\|/)+([A-Za-z0-9._-]+)", re.IGNORECASE),
)
HOSTNAME_RE = re.compile(r"\b([a-z0-9][a-z0-9-]*)\.(?:local|lan|localdomain|internal|home\.arpa|ts\.net)\b",
                         re.IGNORECASE)
GITHUB_URL_RE = re.compile(r"github\.com[/:]([A-Za-z0-9-]+)")
LOGIN_FIELD_RE = re.compile(r'"login"\s*:\s*"([^"]*)"')
EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
TOKEN_RE = re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")
BINARY_DB_SUFFIXES = {".sqlite", ".sqlite3", ".db", ".vscdb"}


def scan_text(text: str) -> List[str]:
    """Every personal-data match in `text`, as human-readable problems."""
    problems = []
    for pattern in HOME_PATTERNS:
        for m in pattern.finditer(text):
            if m.group(1) not in GENERIC_USERS:
                problems.append(f"home path with non-generic user name: {m.group(0)!r}")
    for m in HOSTNAME_RE.finditer(text):
        if not GENERIC_HOST_RE.match(m.group(1).lower()):
            problems.append(f"non-generic hostname: {m.group(0)!r}")
    for pattern in (GITHUB_URL_RE, LOGIN_FIELD_RE):
        for m in pattern.finditer(text):
            if m.group(1) not in GENERIC_LOGINS:
                problems.append(f"GitHub login outside the example allowlist: {m.group(0)!r}")
    for m in EMAIL_RE.finditer(text):
        local, domain = m.group(1), m.group(2).lower()
        if not (GENERIC_EMAIL_DOMAIN_RE.search(domain) or (local == "git" and domain == "github.com")):
            problems.append(f"email address: {m.group(0)!r}")
    for m in TOKEN_RE.finditer(text):
        problems.append(f"token-shaped string: {m.group(0)[:8]}...")
    return problems


def repository_files() -> List[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=str(ROOT), check=True, capture_output=True).stdout
        names = [n for n in out.decode("utf-8").split("\0") if n]
    except (OSError, subprocess.CalledProcessError):
        names = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
                 if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts]
    return [ROOT / n for n in sorted(names) if (ROOT / n).is_file()]


def scan_repository(files: Iterable[Path]) -> List[Tuple[str, str]]:
    found = []
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        if path.suffix.lower() in BINARY_DB_SUFFIXES:
            found.append((rel, "binary database file; fixtures are .sql scripts (ADR-0033)"))
            continue
        text = path.read_bytes().decode("utf-8", errors="replace")
        found.extend((rel, problem) for problem in scan_text(text))
    return found


class PrivacyGuardTest(unittest.TestCase):
    def test_repository_has_no_personal_data(self):
        problems = scan_repository(repository_files())
        self.assertEqual([], problems, "\n".join(f"{f}: {p}" for f, p in problems))

    def test_guard_scans_docs_adrs_and_tests(self):
        names = {p.relative_to(ROOT).as_posix() for p in repository_files()}
        self.assertIn("GLOSSARY.md", names)
        self.assertTrue(any(n.startswith("docs/adr/") for n in names))
        self.assertIn("tests/test_privacy_guard.py", names)


class GuardCatchesPersonalDataTest(unittest.TestCase):
    """The guard's own patterns, checked against strings built at runtime so
    that this file never contains a match itself."""

    def assertCaught(self, text):
        self.assertTrue(scan_text(text), f"guard missed {text!r}")

    def assertAllowed(self, text):
        self.assertEqual([], scan_text(text))

    def test_home_paths(self):
        name = "j" + "doe"
        self.assertCaught("/ho" + "me/" + name + "/.claude/projects")
        self.assertCaught("/Us" + "ers/" + name + "/Library")
        self.assertCaught("C:" + "\\" + "Users" + "\\" + name + "\\.codex")
        self.assertCaught('"C:' + "\\\\" + "Users" + "\\\\" + name + '\\\\.codex"')
        self.assertAllowed("/ho" + "me/user/.claude/projects and C:" + "\\" + "Users" + "\\" + "user")

    def test_hostnames(self):
        self.assertCaught("ssh " + "rogers-mbp" + ".local")
        self.assertCaught("nas" + ".lan")
        self.assertAllowed("workstation-a" + ".local and central" + ".lan")

    def test_github_logins(self):
        self.assertCaught("https://" + "github.com/" + "somebody" + "/repo")
        self.assertCaught('{"lo' + 'gin": "' + "somebody" + '"}')
        self.assertAllowed("https://" + "github.com/" + "example-org" + '/x {"login": "cursor[bot]"}')

    def test_emails_and_tokens(self):
        self.assertCaught("mail " + "someone" + "@" + "gmail" + ".com")
        self.assertCaught("gh" + "o_" + "A" * 36)
        self.assertAllowed("a" + "@" + "example.com and git" + "@" + "github.com:example-org/x.git")


class LabelingKeepsTextOutTest(unittest.TestCase):
    """Stop-reason labeling (ADR-0045) asks each session's own harness, in an unsaved fork, why it stopped.
    Run it end to end with a fake harness and prove that aam never sends session text anywhere, that no
    text or reply reaches a batch, either store, the report or the terminal, and that a labeler fork a
    harness saved anyway never becomes a Session."""

    def test_no_session_text_is_sent_or_written_and_labeler_forks_never_count(self):
        import contextlib
        import io
        import json
        import sqlite3
        import tempfile
        from datetime import datetime, timedelta, timezone
        from unittest import mock

        from agent_autonomy_metrics import cli
        from agent_autonomy_metrics.stop_reasons import resume_prompt
        from tests.fake_harness import FakeHarness, write_claude_session

        agent, user, reply = "AGENT-SENTINEL-71f3", "USER-SENTINEL-c2a9", "REPLY-SENTINEL-5be0"
        start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=30)
        harness = FakeHarness(lambda argv: f"<think>{reply}</think>blocked_on_human")
        with tempfile.TemporaryDirectory() as name:
            tmp = Path(name)
            (tmp / "work").mkdir()
            write_claude_session(tmp / "src", "s-1", start, [f"Waiting on {agent}. Should I go on?", f"{user} yes"],
                                 cwd=tmp / "work")
            write_claude_session(tmp / "src", "s-2", start, [f"Stopped. {agent} done."], cwd=tmp / "work")
            # A fork the harness saved despite --no-session-persistence: the parent's history, then aam's prompt.
            write_claude_session(tmp / "src", "s-fork", start, [f"Stopped. {agent} done.", resume_prompt(),
                                                                "blocked_on_human"], cwd=tmp / "work")
            config = tmp / "config.json"
            config.write_text(json.dumps({
                "config_version": 1, "host_label": "central-a", "isolated": False,
                "destination_dir": str(tmp / "out"), "state_dir": str(tmp / "state"),
                "sources": [{"kind": "claude_code", "path": str(tmp / "src")}],
                "pull": [{"host_label": "workstation-a", "ssh_target": "workstation-a.example",
                          "remote_destination_dir": "~/out", "expected_sources": ["claude_code"]}],
                "labeling": {"enabled": True, "min_idle_minutes": 5}}), encoding="utf-8")
            terminal = io.StringIO()
            with contextlib.redirect_stdout(terminal), contextlib.redirect_stderr(terminal), \
                    mock.patch.object(cli, "RUNNER", harness):
                for command in ("label", "report"):
                    self.assertEqual(0, cli.main(["--config", str(config), command]), terminal.getvalue())
            self.assertEqual(2, len(harness.calls), "both real sessions were asked; the saved fork was not")
            sent = json.dumps([c["argv"] for c in harness.calls])
            for sentinel in (agent, user):
                self.assertNotIn(sentinel, sent, "aam sends a fixed prompt; the harness already has the session")
            db = sqlite3.connect(str(tmp / "state" / "merged.sqlite"))
            try:
                natives = sorted(r[0] for r in db.execute("SELECT native_id FROM sessions"))
            finally:
                db.close()
            self.assertEqual(["s-1", "s-2"], natives, "a labeler fork is never a Session, so never in a metric")
            written = sorted(p for d in (tmp / "out", tmp / "state") for p in d.rglob("*") if p.is_file())
            names = {p.relative_to(tmp).as_posix() for p in written}
            self.assertTrue({"state/merged.sqlite", "state/labels.sqlite", "state/report/report.html"} <= names)
            self.assertTrue(any(n.startswith("out/central-a/") for n in names), "a batch was written")
            for path in written:
                data = path.read_bytes()
                for sentinel in (agent, user, reply):
                    for encoding in ("utf-8", "utf-16-le"):
                        self.assertNotIn(sentinel.encode(encoding), data, f"{sentinel} in {path.relative_to(tmp)}")
            for sentinel in (agent, user, reply):
                self.assertNotIn(sentinel, terminal.getvalue())
            self.assertIn("Why Session trees stop", (tmp / "state" / "report" / "report.html").read_text("utf-8"))
