import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.model import (
    Ask,
    AskType,
    Assignment,
    Intervention,
    InterventionKind,
    Responder,
    SessionRole,
)
from agent_autonomy_metrics.sources import codex
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase, source_golden

BASIC = FIXTURES / "codex" / "basic" / "sessions"
DAY = BASIC / "2026" / "11" / "20"
ROOT_ID = "0190aaaa-0000-7000-8000-000000000001"
SUB_ID = "0190aaaa-0000-7000-8000-000000000002"
PAG_ID = "0190aaaa-0000-7000-8000-000000000003"
OLD_ID = "0190aaaa-0000-7000-8000-000000000004"


def rollout(native_id):
    [path] = DAY.glob(f"*{native_id}.jsonl")
    return codex.read_rollout(path, FIXED_SALT)


def utc(h, m, s=0):
    return datetime(2026, 11, 20, h, m, s, tzinfo=timezone.utc)


class CodexGoldenTest(TempDirTestCase):
    def test_basic_fixture_matches_golden(self):
        records = source_golden(self, codex.read, {"kind": "codex", "path": str(BASIC)}, "codex/basic.json")
        self.assertEqual({ROOT_ID, SUB_ID, PAG_ID, OLD_ID}, {r.native_id for r in records},
                         "the October rollout is outside the window")

    def test_counts_only_matches_golden(self):
        source_golden(self, codex.read, {"kind": "codex", "path": str(BASIC)}, "codex/basic-counts-only.json",
                      privacy_level="counts-only")


class CodexExtractionTest(unittest.TestCase):
    """The extraction rules of docs/extraction.md, one by one."""

    @classmethod
    def setUpClass(cls):
        cls.s = rollout(ROOT_ID)
        cls.sub = rollout(SUB_ID)
        cls.pag = rollout(PAG_ID)
        cls.old = rollout(OLD_ID)

    def kinds(self, session, cls):
        return [e for e in session.events if isinstance(e, cls)]

    def test_native_id_branch_and_repository_come_from_session_meta(self):
        self.assertEqual((ROOT_ID, "feat/login", "https://github.com/example-org/example-repo.git",
                          "/home/user/src/app"), (self.s.native_id, self.s.branch, self.s.remote_url, self.s.cwd))

    def test_cli_source_is_a_root_and_every_responder_is_unknown(self):
        self.assertEqual(SessionRole.ROOT, self.s.role)
        responders = {e.responder for e in self.s.events if hasattr(e, "responder")}
        self.assertEqual({Responder.UNKNOWN}, responders)

    def test_only_typed_inputs_count_not_injected_context(self):
        self.assertEqual([Assignment(utc(9, 0, 1), Responder.UNKNOWN)], self.kinds(self.s, Assignment))

    def test_interventions_in_order(self):
        self.assertEqual([(InterventionKind.ANSWER, utc(9, 1)), (InterventionKind.INTERRUPT, utc(9, 1, 25)),
                          (InterventionKind.FOLLOW_UP, utc(9, 2, 30))],
                         [(e.kind, e.at) for e in self.kinds(self.s, Intervention)])

    def test_plain_text_ask_is_the_last_message_before_the_stop_and_is_answered(self):
        [ask] = self.kinds(self.s, Ask)
        self.assertEqual((AskType.PLAIN_TEXT, 1, utc(9, 0, 20), utc(9, 1)),
                         (ask.ask_type, ask.classifier_version, ask.at, ask.answered_at))
        self.assertEqual(FIXED_SALT.hash_text("Should I also add a password reset link?"), ask.text_hash)

    def test_no_permission_requests_are_emitted(self):
        self.assertEqual([], [e for e in self.s.events if type(e).__name__ == "PermissionRequest"])

    def test_turns_come_from_the_markers_with_their_tool_calls(self):
        self.assertEqual([(utc(9, 0, 1), utc(9, 0, 20), 2), (utc(9, 1), utc(9, 1, 25), 2),
                          (utc(9, 2, 30), utc(9, 2, 50), 1)],
                         [(t.started_at, t.ended_at, t.tool_calls) for t in self.s.turns])

    def test_tokens_are_the_last_cumulative_total_with_cached_input_split_out(self):
        t = self.s.tokens
        self.assertEqual((1500, 700, 3500, 80), (t.input, t.output, t.cache_read, t.cache_write))

    def test_a_compaction_seen_as_a_line_and_an_event_is_one_segment(self):
        self.assertEqual(2, self.s.segments)

    def test_shell_calls_give_commit_shas_and_github_posts(self):
        self.assertEqual(("1a2b3c4",), self.s.commit_shas)
        [post] = self.s.gh_posts
        self.assertEqual(("example-org/example-repo#12", ("issue_comment:555001",), utc(9, 1, 10)), (post.pr, post.refs, post.at))
        self.assertEqual({"example-org/example-repo#12"}, set(self.s.pr_refs))

    def test_thread_spawn_subagent_names_its_parent(self):
        self.assertEqual((SessionRole.SUBAGENT, ROOT_ID), (self.sub.role, self.sub.parent.native_id))
        self.assertEqual(SUB_ID, self.sub.native_id)
        self.assertEqual([Assignment(utc(9, 0, 31), Responder.UNKNOWN)], self.kinds(self.sub, Assignment))

    def test_paginated_history_reads_inputs_and_asks_from_item_completed(self):
        self.assertEqual([(InterventionKind.ANSWER, Responder.UNKNOWN)],
                         [(e.kind, e.responder) for e in self.kinds(self.pag, Intervention)])
        self.assertEqual(1, len(self.kinds(self.pag, Ask)))
        self.assertEqual((SessionRole.ROOT, 1), (self.pag.role, self.pag.turns[0].tool_calls))

    def test_older_rollouts_fall_back_to_response_items_and_input_based_turns(self):
        self.assertEqual(SessionRole.UNKNOWN, self.old.role, "no source field")
        self.assertEqual([(utc(11, 0, 1), utc(11, 0, 10), 1), (utc(11, 0, 40), utc(11, 0, 50), 0)],
                         [(t.started_at, t.ended_at, t.tool_calls) for t in self.old.turns])
        self.assertEqual([InterventionKind.FOLLOW_UP], [e.kind for e in self.kinds(self.old, Intervention)])


class CodexRoleTest(unittest.TestCase):
    def test_roles_from_session_source(self):
        spawn = {"subagent": {"thread_spawn": {"parent_thread_id": "p-1"}}}
        cases = [("cli", SessionRole.ROOT), ("vscode", SessionRole.ROOT), ("exec", SessionRole.ROOT),
                 (spawn, SessionRole.SUBAGENT), ({"subagent": "review"}, SessionRole.UNKNOWN),
                 ("unknown", SessionRole.UNKNOWN), (None, SessionRole.UNKNOWN), ({"custom": "x"}, SessionRole.UNKNOWN)]
        for source, role in cases:
            self.assertEqual(role, codex._role(source, {})[0], source)

    def test_another_subagent_kind_with_a_known_parent_is_a_subagent(self):
        role, parent = codex._role({"subagent": "review"}, {"parent_thread_id": "p-2"})
        self.assertEqual((SessionRole.SUBAGENT, "p-2"), (role, parent.native_id))


class CodexCompactionPropertyTest(unittest.TestCase):
    @given(st.integers(0, 4), st.integers(0, 4))
    def test_segments_never_double_count_one_compaction(self, lines, events):
        meta = {"timestamp": "2026-11-20T09:00:00.000Z", "type": "session_meta", "payload": {"id": "x1", "source": "cli"}}
        said = {"timestamp": "2026-11-20T09:00:01.000Z", "type": "event_msg",
                "payload": {"type": "user_message", "message": "go"}}
        at = "2026-11-20T09:00:02.000Z"
        rows = [meta, said] + [{"timestamp": at, "type": "compacted", "payload": {}}] * lines \
            + [{"timestamp": at, "type": "event_msg", "payload": {"type": "context_compacted"}}] * events
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rollout-x1.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            self.assertEqual(1 + max(lines, events), codex.read_rollout(path, FIXED_SALT).segments)


class CodexTimestampTest(unittest.TestCase):
    @given(st.integers(1_700_000_000, 1_900_000_000))
    def test_epoch_second_payload_times_match_their_iso_form(self, seconds):
        iso = datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.assertEqual(codex.to_utc(iso), codex.to_utc(seconds))


def _meta(native_id, minute):
    return {"timestamp": f"2026-11-20T12:{minute:02d}:00.000Z", "type": "session_meta",
            "payload": {"id": native_id, "timestamp": f"2026-11-20T12:{minute:02d}:00.000Z", "cwd": "/home/user/x",
                        "source": "cli"}}


def _event(minute, payload):
    return {"timestamp": f"2026-11-20T12:{minute:02d}:00.000Z", "type": "event_msg", "payload": payload}


def _write(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")


class BugbotRegressionTest(TempDirTestCase):
    def test_an_interrupted_last_message_can_still_be_a_plain_text_ask(self):
        path = self.tmp / "rollout-2026-11-20T12-00-00-0190bbbb-0000-7000-8000-000000000001.jsonl"
        _write(path, [_meta("0190bbbb-0000-7000-8000-000000000001", 0),
                      _event(1, {"type": "user_message", "message": "start"}),
                      _event(2, {"type": "agent_message", "message": "Should I delete the cache?"}),
                      _event(3, {"type": "turn_aborted", "reason": "interrupted"}),
                      _event(4, {"type": "user_message", "message": "yes"})])
        s = codex.read_rollout(path, FIXED_SALT)
        self.assertEqual([AskType.PLAIN_TEXT], [e.ask_type for e in s.events if isinstance(e, Ask)])
        self.assertEqual([InterventionKind.INTERRUPT, InterventionKind.ANSWER],
                         [e.kind for e in s.events if isinstance(e, Intervention)])

    def test_a_revert_copy_never_replaces_the_original_rollout(self):
        from agent_autonomy_metrics.config import SqliteOptions
        from agent_autonomy_metrics.collect import CollectContext
        from agent_autonomy_metrics.config import parse_config
        uid = "0190cccc-0000-7000-8000-000000000001"
        day = self.tmp / "sessions" / "2026" / "11" / "20"
        _write(day / f"rollout-2026-11-20T12-00-00-{uid}.jsonl",
               [_meta(uid, 0), _event(1, {"type": "user_message", "message": "a"}),
                _event(2, {"type": "user_message", "message": "b"})])
        _write(day / f"rollout-2026-11-20T12-00-00-{uid}_0190dddd-0000-7000-8000-000000000009.jsonl",
               [_meta(uid, 0), _event(1, {"type": "user_message", "message": "a"})])
        only_revert = "0190eeee-0000-7000-8000-000000000001"
        _write(day / f"rollout-2026-11-20T13-00-00-{only_revert}_0190ffff-0000-7000-8000-000000000009.jsonl",
               [_meta(only_revert, 5), _event(6, {"type": "user_message", "message": "a"})])
        config = parse_config({"config_version": 1, "host_label": "h", "isolated": True, "destination_dir": "/o",
                               "state_dir": "/s", "sources": [{"kind": "codex", "path": str(self.tmp / "sessions")}]})
        ctx = CollectContext(datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 11, 29, tzinfo=timezone.utc),
                             FIXED_SALT, "h", SqliteOptions())
        sessions = {s.native_id: s for s in codex.read(config.sources[0], ctx).sessions}
        self.assertEqual({uid, only_revert}, set(sessions))
        self.assertEqual(2, len([e for e in sessions[uid].events if isinstance(e, (Assignment, Intervention))]),
                         "the original rollout, not its revert copy")

    def test_only_a_shell_wrapper_is_unwrapped(self):
        self.assertEqual("git -c user.name=x commit -m wip",
                         codex._command_text(["git", "-c", "user.name=x", "commit", "-m", "wip"]))
        self.assertEqual("gh pr comment 3", codex._command_text(["bash", "-lc", "gh pr comment 3"]))
        self.assertEqual("gh pr comment 3", codex._command_text(["/usr/bin/zsh", "-c", "gh pr comment 3"]))
        self.assertEqual("git commit -m wip",
                         codex._command_text(["C:\\Program Files\\Git\\bin\\bash.exe", "-lc", "git commit -m wip"]))
        self.assertEqual("git log", codex._command_text(["/bin/BASH", "-c", "git log"]))
