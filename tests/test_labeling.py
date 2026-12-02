import contextlib
import io
import json
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics import cli
from agent_autonomy_metrics.config import ConfigError, LabelingConfig, parse_config
from agent_autonomy_metrics.labelers import (
    ClaudeCodeLabeler,
    CodexLabeler,
    HarnessMissing,
    LabelerError,
    ResumeTarget,
    subprocess_runner,
)
from agent_autonomy_metrics.labeling import EVAL_SET, load_eval_set, run_eval
from agent_autonomy_metrics.model import SourceKind
from agent_autonomy_metrics.stop_reasons import LABELER_VERSION, StopReason, is_labeler_prompt, resume_prompt
from tests.fake_harness import FakeHarness, write_claude_session
from tests.helpers import TempDirTestCase
from tests.test_config import base_config

PULL = [{"host_label": "workstation-b", "ssh_target": "workstation-b.example",
         "remote_destination_dir": "~/out", "expected_sources": ["claude_code"]}]


class LabelingConfigTest(unittest.TestCase):
    def test_labeling_is_off_by_default_and_covers_both_harnesses_once_on(self):
        self.assertEqual(LabelingConfig(), parse_config(base_config()).labeling)
        self.assertFalse(LabelingConfig().enabled)
        self.assertEqual((SourceKind.CLAUDE_CODE, SourceKind.CODEX), LabelingConfig().sources)

    @given(st.booleans(), st.booleans())
    def test_per_source_flags(self, claude, codex):
        labeling = parse_config(base_config(labeling={"sources": {"claude_code": claude, "codex": codex}})).labeling
        self.assertEqual(tuple(k for k, on in ((SourceKind.CLAUDE_CODE, claude), (SourceKind.CODEX, codex)) if on),
                         labeling.sources)

    def test_a_source_without_a_fork_has_no_flag(self):
        for kind in ("hermes", "t3_code", "cursor_agent", "github"):
            with self.assertRaisesRegex(ConfigError, f"labeling.sources.{kind}: no labeler"):
                parse_config(base_config(labeling={"sources": {kind: True}}))

    @given(st.integers(-5, 20000), st.integers(-5, 20000))
    def test_the_window_must_open_before_it_closes(self, min_idle, max_age):
        data = base_config(labeling={"min_idle_minutes": min_idle, "max_age_minutes": max_age})
        if 0 <= min_idle <= max_age <= 10080:
            labeling = parse_config(data).labeling
            self.assertEqual((min_idle, max_age), (labeling.min_idle_minutes, labeling.max_age_minutes))
        else:
            with self.assertRaises(ConfigError):
                parse_config(data)

    def test_only_the_central_host_may_enable_labeling(self):
        with self.assertRaisesRegex(ConfigError, "only the central host"):
            parse_config(base_config(labeling={"enabled": True}))
        self.assertTrue(parse_config(base_config(pull=PULL, labeling={"enabled": True})).labeling.enabled)

    def test_unknown_labeling_keys_and_bad_values_are_errors(self):
        for labeling in ({"endpoint": "http://127.0.0.1/v1"}, {"model": "x"}, {"max_trees_per_run": 0},
                         {"timeout_seconds": True}, {"exclude_source_labels": ["has space"]}, {"enabled": "yes"},
                         {"sources": {"claude_code": "yes"}}):
            with self.assertRaises(ConfigError, msg=labeling):
                parse_config(base_config(labeling=labeling))


TARGET = ResumeTarget("0190aaaa-0000-7000-8000-0000000000aa", Path("/home/user/src/app"), "claude-test-model")


class LabelerCommandLineTest(unittest.TestCase):
    """The flags were checked against the installed CLIs (ADR-0045). These pin the ones the design rests on."""

    def test_claude_code_forks_without_saving_or_tools_and_keeps_the_sessions_model(self):
        argv = ClaudeCodeLabeler().resume_argv(TARGET, resume_prompt())
        for flag in ("-p", "--fork-session", "--no-session-persistence", "--strict-mcp-config",
                     f"--resume={TARGET.session_id}", "--model=claude-test-model", '{"disableAllHooks": true}'):
            self.assertIn(flag, argv)
        self.assertEqual("", argv[argv.index("--tools") + 1], "a measurement must not act")
        self.assertEqual(["--", resume_prompt()], argv[-2:])

    def test_codex_forks_ephemerally_read_only_without_user_config(self):
        argv = CodexLabeler().resume_argv(TARGET, resume_prompt())
        self.assertEqual(["codex", "exec", "fork"], argv[:3])
        for flag in ("--ephemeral", "--json", "--ignore-user-config", 'sandbox_mode="read-only"',
                     'approval_policy="never"', "--model=claude-test-model"):
            self.assertIn(flag, argv)
        self.assertEqual(["--", TARGET.session_id, resume_prompt()], argv[-3:])

    @given(st.text(min_size=1, max_size=20), st.none() | st.text(min_size=1, max_size=20))
    def test_ids_and_models_are_bound_to_their_flag_and_never_read_as_options(self, session_id, model):
        target = ResumeTarget(session_id, Path("."), model)
        claude = ClaudeCodeLabeler().resume_argv(target, "p")
        codex = CodexLabeler().resume_argv(target, "p")
        self.assertIn(f"--resume={session_id}", claude)
        self.assertEqual(session_id, codex[codex.index("--") + 1], "after `--`, so a leading - is not a flag")
        for argv in (claude, codex):
            self.assertEqual(model is not None, f"--model={model}" in argv)
            self.assertNotIn(session_id, argv[:argv.index("--")])

    def test_eval_runs_are_fresh_unsaved_and_tool_free(self):
        argv = ClaudeCodeLabeler().fresh_argv("sonnet", "p")
        self.assertFalse(any(a.startswith("--resume") for a in argv))
        self.assertEqual("", argv[argv.index("--tools") + 1])
        self.assertIn("--no-session-persistence", argv)
        self.assertIn("--ephemeral", CodexLabeler().fresh_argv(None, "p"))


class LabelerOutputTest(unittest.TestCase):
    def test_both_parsers_read_the_reply_and_the_usage(self):
        harness = FakeHarness(lambda argv: "gave_up")
        claude = ClaudeCodeLabeler().parse(harness(["claude"], Path("."), 1).stdout)
        self.assertEqual(("gave_up", "claude-test-model", 9000, 40, 0.0021),
                         (claude.text, claude.model, claude.cache_read_tokens, claude.cache_write_tokens,
                          claude.cost_usd))
        codex = CodexLabeler().parse(harness(["codex"], Path("."), 1).stdout)
        self.assertEqual(("gave_up", 100, 9000, 0), (codex.text, codex.input_tokens, codex.cache_read_tokens,
                                                    codex.cache_write_tokens), "Codex counts cached input in its total")

    @given(st.text(max_size=100), st.text(max_size=100))
    def test_unusable_output_is_a_labeler_error_that_never_quotes_it(self, before, after):
        stdout = before + "SENTINEL-OUTPUT-7c2" + after
        for labeler in (ClaudeCodeLabeler(), CodexLabeler()):
            try:
                labeler.parse(stdout)
            except LabelerError as exc:
                self.assertNotIn("SENTINEL", str(exc))

    def test_an_error_result_is_an_error(self):
        with self.assertRaises(LabelerError):
            ClaudeCodeLabeler().parse(json.dumps({"is_error": True, "result": "limit reached"}))

    def test_a_missing_cli_is_harness_missing(self):
        with self.assertRaises(HarnessMissing):
            subprocess_runner(["aam-no-such-harness-cli"], Path("."), 5)

    def test_a_cli_that_cannot_start_is_an_error_naming_only_the_type(self):
        import sys
        with self.assertRaises(LabelerError) as caught:
            subprocess_runner([sys.executable], Path(__file__).parent / "no-such-dir-SENTINEL", 5)
        self.assertNotIn("SENTINEL", str(caught.exception))

    @given(st.sampled_from(["Infinity", "-Infinity", "NaN", "1e400"]))
    def test_non_finite_usage_is_no_count_not_a_crash(self, value):
        stdout = '{"result": "done", "usage": {"input_tokens": %s}, "total_cost_usd": %s}' % (value, value)
        reply = ClaudeCodeLabeler().parse(stdout)
        self.assertEqual((None, None), (reply.input_tokens, reply.cost_usd))


def _labels(db):
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute("SELECT tree_key, labeler_version, reason, harness, model, cache_read_tokens "
                            "FROM stop_labels ORDER BY tree_key").fetchall()
    finally:
        conn.close()


class LabelCommandTest(TempDirTestCase):
    """`label` end to end through the CLI, with a fake harness in place of the real CLIs."""

    def setUp(self):
        super().setUp()
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.work = self.tmp / "work"
        self.work.mkdir()
        for folder, name, minutes_ago, texts in (
                ("default", "s-done", 40, ["Working on it.", "All done, tests pass."]),
                ("default", "s-ask", 30, ["Found two options. Which one do you want?", "the second"]),
                ("default", "s-busy", 3, ["Still running the tests."]),
                ("default", "s-old", 300, ["Done long ago."]),
                ("household", "s-home", 30, ["Reminder set for dinner."])):
            write_claude_session(self.tmp / folder, name, self.now - timedelta(minutes=minutes_ago), texts,
                                 cwd=self.work)

    def config_path(self, enabled=True):
        data = base_config(
            host_label="central-a", destination_dir=str(self.tmp / "out"), state_dir=str(self.tmp / "state"),
            pull=PULL, sources=[
                {"kind": "claude_code", "label": "default", "path": str(self.tmp / "default")},
                {"kind": "claude_code", "label": "household", "path": str(self.tmp / "household")}],
            labeling={"enabled": enabled, "exclude_source_labels": ["household"]})
        path = self.tmp / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def run_cli(self, harness, *args, enabled=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(cli, "RUNNER", harness):
            status = cli.main(["--config", self.config_path(enabled), *args])
        return status, out.getvalue(), err.getvalue()

    def test_label_collects_then_forks_only_due_sessions_and_stores_only_labels(self):
        harness = FakeHarness(lambda argv: "blocked_on_human" if "--resume=s-ask" in argv else "done")
        status, out, _ = self.run_cli(harness, "label", "--max-age", "1h", "--min-idle", "10m")
        self.assertEqual(0, status, out)
        resumed = sorted(a[len("--resume="):] for c in harness.calls for a in c["argv"] if a.startswith("--resume="))
        self.assertEqual(["s-ask", "s-done"], resumed, "not s-busy (too recent), s-old (too old) or s-home")
        self.assertTrue(all(c["cwd"] == self.work and "--fork-session" in c["argv"] for c in harness.calls))
        self.assertTrue(all(is_labeler_prompt(c["argv"][-1]) for c in harness.calls))
        want = [("central-a/claude_code/default/s-ask", LABELER_VERSION, "blocked_on_human", "claude_code",
                 "claude-test-model", 9000),
                ("central-a/claude_code/default/s-done", LABELER_VERSION, "done", "claude_code",
                 "claude-test-model", 9000)]
        self.assertEqual(want, _labels(self.tmp / "state" / "labels.sqlite"))
        self.assertEqual(want, _labels(self.tmp / "state" / "merged.sqlite"))
        self.assertIn("input tokens: 18000 from cache", out)
        self.assertEqual(0, self.run_cli(harness, "label", "--max-age", "1h")[0])
        self.assertEqual(2, len(harness.calls), "a tree with no activity since its label is not asked again")
        self.run_cli(harness, "merge")
        self.assertEqual(want, _labels(self.tmp / "state" / "merged.sqlite"), "merge copies the labels back in")

    def test_an_invalid_reply_is_other_and_counted(self):
        status, out, _ = self.run_cli(FakeHarness(lambda argv: "I think the agent finished"), "label",
                                      "--max-age", "1h")
        self.assertEqual(0, status)
        self.assertIn("invalid replies (stored as other): 2", out)
        self.assertEqual({"other"}, {r[2] for r in _labels(self.tmp / "state" / "labels.sqlite")})

    def test_a_failing_harness_leaves_the_tree_unlabeled_and_quotes_nothing(self):
        harness = FakeHarness(lambda argv: "SENTINEL-OUTPUT-3e1", returncode=1)
        status, out, err = self.run_cli(harness, "label", "--max-age", "1h")
        self.assertEqual(1, status)
        self.assertIn("harness errors (left unlabeled): 2", out)
        self.assertIn("claude exited with status 1", err)
        self.assertNotIn("SENTINEL-OUTPUT-3e1", out + err)
        self.assertEqual([], _labels(self.tmp / "state" / "merged.sqlite"))

    def test_a_missing_harness_skips_only_its_own_trees(self):
        calls = []

        def missing(argv, cwd, timeout):
            calls.append(argv)
            raise HarnessMissing("claude is not on PATH")
        status, out, _ = self.run_cli(missing, "label", "--max-age", "1h")
        self.assertEqual(1, status)
        self.assertEqual(1, len(calls), "tried once, then its trees are skipped for the rest of the run")
        self.assertIn("skipped, claude not runnable: 2", out)

    def test_label_refuses_when_off(self):
        status, _, err = self.run_cli(FakeHarness(), "label", enabled=False)
        self.assertEqual((2, True), (status, "labeling is off" in err))


class EvalTest(unittest.TestCase):
    def test_a_perfect_harness_scores_every_class_fully_and_runs_fresh(self):
        cases = load_eval_set(EVAL_SET)
        answers = {c.utterances[-1].text: c.expected.value for c in cases}
        harness = FakeHarness(lambda argv: next(v for k, v in answers.items() if k in argv[-1]))
        result = run_eval(cases, ClaudeCodeLabeler(), "claude-test-model", harness, 30)
        self.assertEqual({r: (2, 2) for r in StopReason}, result.per_class)
        self.assertEqual((0, 0), (result.invalid_replies, result.harness_errors))
        self.assertIn("overall                14/14  100%", "\n".join(result.lines()))
        self.assertFalse(any(a.startswith("--resume") for c in harness.calls for a in c["argv"]))

    def test_label_eval_through_the_cli_counts_invalid_replies_as_other(self):
        harness = FakeHarness(lambda argv: "nonsense")
        out = io.StringIO()
        examples = Path(__file__).resolve().parent.parent / "examples" / "config.linux-central.json"
        with contextlib.redirect_stdout(out), mock.patch.object(cli, "RUNNER", harness):
            status = cli.main(["--config", str(examples), "label-eval", "--harness", "codex", "--model", "m"])
        self.assertEqual(0, status)
        self.assertIn("invalid replies: 14", out.getvalue())
        self.assertIn("other                  2/2  100%", out.getvalue())
        self.assertTrue(all(c["argv"][:2] == ["codex", "exec"] for c in harness.calls))


class LabelerForksNeverCountTest(TempDirTestCase):
    """A labeler fork that a harness saved anyway (ADR-0045) is dropped whole by its collector."""

    @given(st.sampled_from(["event", "response"]), st.integers(0, 6))
    def test_a_codex_rollout_holding_the_labeler_prompt_is_not_a_session(self, carrier, at):
        from agent_autonomy_metrics.sources import codex
        from tests.helpers import FIXED_SALT, FIXTURES
        [original] = (FIXTURES / "codex" / "basic" / "sessions").rglob("*0001.jsonl")
        lines = original.read_text(encoding="utf-8").splitlines()
        payload = ({"type": "user_message", "message": resume_prompt()} if carrier == "event" else
                   {"type": "message", "role": "user", "content": [{"type": "input_text", "text": resume_prompt()}]})
        marker = {"timestamp": "2026-11-20T09:30:00.000Z",
                  "type": "event_msg" if carrier == "event" else "response_item", "payload": payload}
        lines.insert(min(1 + at, len(lines)), json.dumps(marker))
        fork = self.tmp / original.name
        fork.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertIsNotNone(codex.read_rollout(original, FIXED_SALT))
        self.assertIsNone(codex.read_rollout(fork, FIXED_SALT))

    @given(st.integers(1, 4))
    def test_a_claude_code_transcript_holding_the_labeler_prompt_is_not_a_session(self, position):
        from agent_autonomy_metrics.sources import claude_code
        from tests.helpers import FIXED_SALT
        texts = ["one", "two", "three", "four"]
        texts.insert(position if position % 2 else position - 1, resume_prompt())  # always a user-side line
        start = datetime(2026, 11, 20, 9, tzinfo=timezone.utc)
        write_claude_session(self.tmp / "p", "fork", start, texts)
        write_claude_session(self.tmp / "p", "plain", start, ["one", "two"])
        folder = self.tmp / "p" / "-home-user-src-app"
        self.assertIsNone(claude_code.read_transcript(folder / "fork.jsonl", FIXED_SALT))
        self.assertIsNotNone(claude_code.read_transcript(folder / "plain.jsonl", FIXED_SALT))


class ResumeTargetTest(TempDirTestCase):
    def test_codex_and_claude_code_name_the_session_its_directory_and_model(self):
        from agent_autonomy_metrics.sources import claude_code, codex
        from tests.helpers import FIXTURES
        config = self.make_config(isolated=True, sources=[
            {"kind": "codex", "path": str(FIXTURES / "codex" / "basic" / "sessions")},
            {"kind": "claude_code", "path": str(self.tmp / "p")}])
        root = "0190aaaa-0000-7000-8000-000000000001"
        self.assertEqual(ResumeTarget(root, Path("/home/user/src/app"), None),
                         codex.resume_target(config.sources[0], root))
        write_claude_session(self.tmp / "p", "s-1", datetime(2026, 11, 20, tzinfo=timezone.utc), ["hi"],
                             cwd="/home/user/src/app", model="claude-test-model")
        transcript = self.tmp / "p" / "-home-user-src-app" / "s-1.jsonl"
        later = dict(json.loads(transcript.read_text(encoding="utf-8").splitlines()[-1]), cwd="/home/user/src/app/sub")
        with transcript.open("a", encoding="utf-8") as f:
            f.write(json.dumps(later) + "\n")  # the session `cd`-ed; Claude Code still files it under its start
        self.assertEqual(ResumeTarget("s-1", Path("/home/user/src/app"), "claude-test-model"),
                         claude_code.resume_target(config.sources[1], "s-1"))
        self.assertIsNone(claude_code.resume_target(config.sources[1], "nope"))
        self.assertIsNone(codex.resume_target(config.sources[0], "nope"))
