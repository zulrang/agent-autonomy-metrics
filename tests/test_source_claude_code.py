import shutil
import unittest
from datetime import datetime, timezone

from hypothesis import given
from hypothesis import strategies as st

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
        self.assertEqual({"s-cli-1", "s-cli-1/a1b2", "s-t3-1", "s-t3-2"}, set(records), "s-old is outside the window")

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
        cls.t3_ask = claude_code.read_transcript(path.parent / "s-t3-2.jsonl", FIXED_SALT)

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
                          ("Bash", PermissionOutcome.DENIED, Responder.AUTOMATED),  # permission-rule, top level
                          ("Bash", PermissionOutcome.DENIED, Responder.UNKNOWN),    # automode-blocked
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

    def test_a_t3_driven_structured_ask_answered_at_the_prompt_is_human(self):
        self.assertEqual(Responder.UNKNOWN, self.kinds(self.t3_ask, Assignment)[0].responder)
        [ask] = self.kinds(self.t3_ask, Ask)
        [answer] = self.kinds(self.t3_ask, Intervention)
        self.assertEqual((AskType.STRUCTURED, Responder.HUMAN), (ask.ask_type, ask.responder))
        self.assertEqual((InterventionKind.ANSWER, Responder.HUMAN), (answer.kind, answer.responder))

    def test_turns_exclude_waits_for_the_human(self):
        first = self.s.turns[0]
        self.assertEqual((datetime(2026, 11, 20, 9, 0, 1, tzinfo=timezone.utc),
                          datetime(2026, 11, 20, 9, 0, 20, tzinfo=timezone.utc), 3),
                         (first.started_at, first.ended_at, first.tool_calls))


class WindowsLongPathTest(unittest.TestCase):
    def test_long_windows_paths_get_the_extended_prefix(self):
        long = "C:\\Users\\user\\.claude\\projects\\" + "x" * 260 + ".jsonl"
        self.assertEqual("\\\\?\\" + long, long_path(long, "win32"))
        self.assertEqual("\\\\?\\UNC\\server\\share\\" + "y" * 260,
                         long_path("\\\\server\\share\\" + "y" * 260, "win32"))
        self.assertEqual(long, long_path(long, "linux"))
        self.assertEqual("C:\\short.jsonl", long_path("C:\\short.jsonl", "win32"))


def _write(path, lines):
    import json
    path.write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
    return path


def _line(kind, minute, content, **extra):
    line = {"type": kind, "timestamp": f"2026-11-20T09:{minute:02d}:00.000Z", "sessionId": "s-x",
            "entrypoint": "cli", "message": {"role": kind, "content": content}}
    line.update(extra)
    return line


class ClaudeCodeRobustnessTest(TempDirTestCase):
    def test_an_unanswered_tool_call_does_not_turn_later_prompts_into_steers(self):
        path = _write(self.tmp / "s-x.jsonl", [
            _line("user", 0, "start", promptSource="typed"),
            _line("assistant", 1, [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "x"}}]),
            _line("assistant", 2, [{"type": "text", "text": "The process restarted."}]),
            _line("user", 30, "next", promptSource="typed"),
            _line("assistant", 31, [{"type": "text", "text": "ok"}]),
            _line("user", 45, "and then", promptSource="typed"),
        ])
        s = claude_code.read_transcript(path, FIXED_SALT)
        kinds = [e.kind for e in s.events if isinstance(e, Intervention)]
        self.assertEqual([InterventionKind.FOLLOW_UP, InterventionKind.FOLLOW_UP], kinds)
        self.assertEqual(3, len(s.turns))

    def test_a_structured_ask_still_waiting_at_the_end_is_kept_unanswered(self):
        path = _write(self.tmp / "s-x.jsonl", [
            _line("user", 0, "start", promptSource="typed"),
            _line("assistant", 1, [{"type": "tool_use", "id": "q1", "name": "AskUserQuestion",
                                    "input": {"questions": [{"question": "Which one?", "options": [{"label": "A"}]}]}}]),
        ])
        s = claude_code.read_transcript(path, FIXED_SALT)
        [ask] = [e for e in s.events if isinstance(e, Ask)]
        self.assertEqual((AskType.STRUCTURED, Responder.UNKNOWN, None), (ask.ask_type, ask.responder, ask.answered_at))

    def test_fields_of_the_wrong_type_count_as_missing(self):
        path = _write(self.tmp / "s-x.jsonl", [
            _line("user", 0, "see https://github.com/example-org/r/pull/0 and https://github.com/example-org/r/pull/012", promptSource="typed",
                  sessionId=12345, cwd=["a"], gitBranch=7, agentId={"x": 1}),
            _line("assistant", 1, "plain string message"),
        ])
        s = claude_code.read_transcript(path, FIXED_SALT)
        self.assertEqual(("s-x", None, None, ()), (s.native_id, s.cwd, s.branch, s.pr_refs))

    def test_permission_decision_time_is_unknown_not_the_tool_result_time(self):
        record = ClaudeCodeExtractionTest
        record.setUpClass()
        self.assertTrue(all(p.decided_at is None for p in record.s.events if isinstance(p, PermissionRequest)))


DECISION_SOURCES = {"config": Responder.AUTOMATED, "user_temporary": Responder.HUMAN,
                    "user_permanent": Responder.HUMAN, "user_reject": Responder.HUMAN,
                    "user_abort": Responder.HUMAN}
DENIAL_KINDS = {"permission-rule": Responder.AUTOMATED, "automode-blocked": Responder.UNKNOWN,
                "user_reject": Responder.HUMAN, "user_abort": Responder.HUMAN}


class PermissionEvidenceTest(TempDirTestCase):
    @given(st.none() | st.sampled_from(sorted(DECISION_SOURCES)) | st.text(max_size=12),
           st.none() | st.sampled_from(sorted(DENIAL_KINDS)) | st.text(min_size=1, max_size=12),
           st.sampled_from(["top", "dict", "string"]))
    def test_a_tool_result_line_is_one_permission_request_with_the_responder_its_fields_name(
            self, source, denial, placement):
        extra = {}
        if source is not None:
            extra["permissionDecision"] = {"decision": "allow", "source": source}
        if denial is not None and placement == "top":
            extra.update(toolDenialKind=denial, toolUseResult="Error: denied.")
        elif denial is not None and placement == "dict":
            extra["toolUseResult"] = {"toolDenialKind": denial}
        elif denial is not None:
            extra["toolUseResult"] = denial  # a plain string result says nothing about a denial
        path = _write(self.tmp / "s-x.jsonl", [
            _line("user", 0, "start", promptSource="typed"),
            _line("assistant", 1, [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "x"}}]),
            _line("user", 2, [{"type": "tool_result", "tool_use_id": "t1", "content": "out"}], **extra),
        ])
        got = [(p.outcome, p.responder) for p in claude_code.read_transcript(path, FIXED_SALT).events
               if isinstance(p, PermissionRequest)]
        if source is not None:
            expected = [(PermissionOutcome.APPROVED, DECISION_SOURCES.get(source, Responder.UNKNOWN))]
        elif denial is not None and placement != "string":
            expected = [(PermissionOutcome.DENIED, DENIAL_KINDS.get(denial, Responder.UNKNOWN))]
        else:
            expected = []
        self.assertEqual(expected, got)

    @given(st.none() | st.sampled_from(["cli", "t3-code", "sdk-py"]) | st.text(max_size=8),
           st.none() | st.sampled_from(sorted(DECISION_SOURCES)) | st.text(max_size=12))
    def test_a_structured_ask_is_human_when_the_cli_or_a_user_decision_source_says_so(self, entrypoint, source):
        extra = {"permissionDecision": {"decision": "allow", "source": source}} if source is not None else {}
        path = _write(self.tmp / "s-x.jsonl", [
            _line("user", 0, "start", promptSource="sdk", entrypoint=entrypoint),
            _line("assistant", 1, [{"type": "tool_use", "id": "q1", "name": "AskUserQuestion",
                                    "input": {"questions": [{"question": "Which one?"}]}}], entrypoint=entrypoint),
            _line("user", 2, [{"type": "tool_result", "tool_use_id": "q1", "content": "A"}], entrypoint=entrypoint,
                  **extra),
        ])
        events = claude_code.read_transcript(path, FIXED_SALT).events
        human = entrypoint == "cli" or DECISION_SOURCES.get(source) is Responder.HUMAN
        expected = Responder.HUMAN if human else Responder.UNKNOWN
        self.assertEqual([expected], [e.responder for e in events if isinstance(e, Ask)])
        self.assertEqual([(InterventionKind.ANSWER, expected)],
                         [(e.kind, e.responder) for e in events if isinstance(e, Intervention)])
        self.assertEqual([], [e for e in events if isinstance(e, PermissionRequest)], "an answer is not a permission")


class ReadonlyUriTest(unittest.TestCase):
    def test_special_characters_in_paths_are_quoted(self):
        from pathlib import Path
        from agent_autonomy_metrics.sources.common import readonly_uri
        uri = readonly_uri(Path("/data/proj#1/a?b/state.db"))
        self.assertTrue(uri.startswith("file:/"))
        self.assertIn("proj%231/a%3Fb/state.db?mode=ro", uri)


JSON_VALUES = st.recursive(st.none() | st.booleans() | st.integers() | st.text(max_size=5),
                           lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner,
                                                                                        max_size=3), max_leaves=8)


class StructuredAskTextTest(unittest.TestCase):
    @given(JSON_VALUES)
    def test_any_tool_input_hashes_without_error(self, tool_input):
        self.assertIsInstance(claude_code.structured_ask_text({"questions": [{"question": "q", "options": tool_input}]}),
                              str)
        self.assertIsInstance(claude_code.structured_ask_text(tool_input), str)

    def test_a_string_options_field_is_not_split_into_characters(self):
        self.assertEqual("q", claude_code.structured_ask_text({"questions": [{"question": "q", "options": "AB"}]}))
