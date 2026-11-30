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
