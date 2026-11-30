import shutil
import unittest
from datetime import datetime, timezone

from agent_autonomy_metrics.model import (
    Ask,
    AskType,
    Assignment,
    Intervention,
    InterventionKind,
    PermissionOutcome,
    PermissionRequest,
    Responder,
    SessionRole,
)
from agent_autonomy_metrics.sources import claude_code
from agent_autonomy_metrics.sources.common import long_path
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase, source_golden

BASIC = FIXTURES / "claude_code" / "basic" / "projects"


def by_id(records):
    return {r.native_id: r for r in records}


class ClaudeCodeGoldenTest(TempDirTestCase):
    def test_basic_fixture_matches_golden(self):
        records = by_id(source_golden(self, claude_code.read, {"kind": "claude_code", "path": str(BASIC)},
                                      "claude_code/basic.json"))
        self.assertEqual({"s-cli-1", "s-cli-1/a1b2", "s-t3-1"}, set(records), "s-old is outside the window")

    def test_crlf_transcripts_give_the_same_records(self):
        crlf = self.tmp / "projects"
        shutil.copytree(str(BASIC), str(crlf))
        for path in crlf.rglob("*.jsonl"):
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        source_golden(self, claude_code.read, {"kind": "claude_code", "path": str(crlf)}, "claude_code/basic.json")

    def test_counts_only_matches_golden(self):
        source_golden(self, claude_code.read, {"kind": "claude_code", "path": str(BASIC)},
                      "claude_code/basic-counts-only.json", privacy_level="counts-only")


class ClaudeCodeExtractionTest(unittest.TestCase):
    """The extraction rules of docs/extraction.md, one by one, on the basic fixture."""

    @classmethod
    def setUpClass(cls):
        path = BASIC / "-home-user-src-app" / "s-cli-1.jsonl"
        cls.s = claude_code.read_transcript(path, FIXED_SALT)
        cls.sub = claude_code.read_transcript(path.parent / "s-cli-1" / "subagents" / "agent-a1b2.jsonl", FIXED_SALT)
        cls.t3 = claude_code.read_transcript(path.parent / "s-t3-1.jsonl", FIXED_SALT)

    def kinds(self, session, cls):
        return [e for e in session.events if isinstance(e, cls)]

    def test_typed_prompt_is_a_human_assignment_and_meta_lines_are_not_inputs(self):
        self.assertEqual([Assignment(datetime(2026, 11, 20, 9, 0, 1, tzinfo=timezone.utc), Responder.HUMAN)],
                         self.kinds(self.s, Assignment))

    def test_interventions_in_order(self):
        got = [(e.kind, e.responder) for e in self.kinds(self.s, Intervention)]
        self.assertEqual([
            (InterventionKind.ANSWER, Responder.HUMAN),      # "Yes, add it." after a plain-text ask
            (InterventionKind.ANSWER, Responder.HUMAN),      # AskUserQuestion answered in the CLI
            (InterventionKind.INTERRUPT, Responder.HUMAN),   # [Request interrupted by user]
            (InterventionKind.FOLLOW_UP, Responder.HUMAN),   # after the compaction
            (InterventionKind.STEER, Responder.HUMAN),       # typed while a tool call was running
            (InterventionKind.FOLLOW_UP, Responder.AUTOMATED),  # task notification
        ], got)

    def test_asks_are_hashed_and_answered(self):
        asks = self.kinds(self.s, Ask)
        self.assertEqual([AskType.PLAIN_TEXT, AskType.STRUCTURED], [a.ask_type for a in asks])
        self.assertEqual(FIXED_SALT.hash_text("Should I also add a password reset link?"), asks[0].text_hash)
        self.assertEqual(1, asks[0].classifier_version)
        self.assertTrue(all(a.responder is Responder.HUMAN and a.answered_at for a in asks))

    def test_permission_decisions_and_denials(self):
        got = [(p.tool, p.outcome, p.responder) for p in self.kinds(self.s, PermissionRequest)]
        self.assertEqual([("Bash", PermissionOutcome.APPROVED, Responder.AUTOMATED),
                          ("Bash", PermissionOutcome.APPROVED, Responder.HUMAN),
                          ("Bash", PermissionOutcome.DENIED, Responder.HUMAN)], got)

    def test_linking_and_attribution_evidence(self):
        self.assertEqual(("example-org/example-repo#12",), tuple(sorted(set(self.s.pr_refs))))
        self.assertEqual(("1a2b3c4",), self.s.commit_shas)
        [post] = self.s.gh_posts
        self.assertEqual(("example-org/example-repo#12", ("issue_comment:555001",)), (post.pr, post.refs))

    def test_tokens_dedupe_streamed_message_parts_and_cost_sums(self):
        self.assertEqual((300, 60, 1000, 50), (self.s.tokens.input, self.s.tokens.output, self.s.tokens.cache_read,
                                               self.s.tokens.cache_write))
        self.assertAlmostEqual(0.03, self.s.cost_usd)

    def test_compaction_is_a_segment_not_a_session_and_errors_count(self):
        self.assertEqual((2, 1), (self.s.segments, self.s.errors))

    def test_subagent_is_its_own_session_assigned_by_its_parent(self):
        self.assertEqual(SessionRole.SUBAGENT, self.sub.role)
        self.assertEqual("s-cli-1", self.sub.parent.native_id)
        self.assertEqual(Responder.ORCHESTRATOR, self.kinds(self.sub, Assignment)[0].responder)

    def test_t3_driven_prompts_are_unknown_because_sdk_says_nothing(self):
        self.assertEqual({Responder.UNKNOWN}, {e.responder for e in self.t3.events})
        self.assertEqual("fix/typo", self.t3.branch)

    def test_turns_exclude_waits_for_the_human(self):
        first = self.s.turns[0]
        self.assertEqual((datetime(2026, 11, 20, 9, 0, 1, tzinfo=timezone.utc),
                          datetime(2026, 11, 20, 9, 0, 20, tzinfo=timezone.utc), 1),
                         (first.started_at, first.ended_at, first.tool_calls))


class WindowsLongPathTest(unittest.TestCase):
    def test_long_windows_paths_get_the_extended_prefix(self):
        long = "C:\\Users\\user\\.claude\\projects\\" + "x" * 260 + ".jsonl"
        self.assertEqual("\\\\?\\" + long, long_path(long, "win32"))
        self.assertEqual("\\\\?\\UNC\\server\\share\\" + "y" * 260,
                         long_path("\\\\server\\share\\" + "y" * 260, "win32"))
        self.assertEqual(long, long_path(long, "linux"))
        self.assertEqual("C:\\short.jsonl", long_path("C:\\short.jsonl", "win32"))
