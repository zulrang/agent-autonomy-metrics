import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.collect import CollectContext, to_record
from agent_autonomy_metrics.config import parse_config
from agent_autonomy_metrics.model import (
    Ask,
    AskType,
    Assignment,
    Intervention,
    InterventionKind,
    PermissionOutcome,
    PermissionRequest,
    Responder,
    SessionRef,
    SessionRole,
    SourceKind,
    utc,
)
from agent_autonomy_metrics.privacy import normalize_text
from agent_autonomy_metrics.sessions import combine
from agent_autonomy_metrics.sources import claude_code, t3_code
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase, source_golden

T3 = FIXTURES / "t3_code"
CLAUDE = FIXTURES / "claude_code" / "basic" / "projects"
NOW = datetime(2026, 11, 29, 4, tzinfo=timezone.utc)
SINCE = datetime(2026, 11, 1, tzinfo=timezone.utc)


def build_database(path: Path, script: Path) -> Path:
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(script.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    return path


def of(session, cls):
    return [e for e in session.events if isinstance(e, cls)]


class T3CodeCase(TempDirTestCase):
    def read_fixture(self, name: str = "basic"):
        db = build_database(self.tmp / f"{name}.sqlite", T3 / f"{name}.sql")
        config = self.make_config(sources=[{"kind": "t3_code", "path": str(db)}], isolated=True)
        ctx = CollectContext(SINCE, NOW, FIXED_SALT, config.host_label, config.sqlite)
        return {s.native_id: s for s in t3_code.read(config.sources[0], ctx).sessions}


class T3CodeGoldenTest(T3CodeCase):
    def test_basic_fixture_matches_golden(self):
        db = build_database(self.tmp / "basic.sqlite", T3 / "basic.sql")
        records = {r.native_id: r for r in source_golden(
            self, t3_code.read, {"kind": "t3_code", "path": str(db)}, "t3_code/basic.json")}
        self.assertEqual({"thread-a", "thread-b", "thread-c", "thread-d", "thread-e", "thread-g"}, set(records),
                         "thread-f is outside the window")

    def test_counts_only_matches_golden(self):
        db = build_database(self.tmp / "basic.sqlite", T3 / "basic.sql")
        source_golden(self, t3_code.read, {"kind": "t3_code", "path": str(db)}, "t3_code/basic-counts-only.json",
                      privacy_level="counts-only")

    def test_older_migration_level_still_reads(self):
        """No project, turn, request or timestamp columns and tables, as on a host that has not migrated."""
        db = build_database(self.tmp / "older.sqlite", T3 / "older_migration.sql")
        records = {r.native_id: r for r in source_golden(
            self, t3_code.read, {"kind": "t3_code", "path": str(db)}, "t3_code/older-migration.json")}
        self.assertEqual({"thread-o"}, set(records))


class T3CodeExtractionTest(T3CodeCase):
    """The extraction rules of docs/extraction.md, one by one, on the basic fixture."""

    @classmethod
    def setUpClass(cls):
        cls._dir = tempfile.TemporaryDirectory()
        db = build_database(Path(cls._dir.name) / "basic.sqlite", T3 / "basic.sql")
        config = parse_config({"config_version": 1, "host_label": "workstation-a", "isolated": True,
                               "destination_dir": cls._dir.name + "/out", "state_dir": cls._dir.name + "/state",
                               "sources": [{"kind": "t3_code", "path": str(db)}]})
        ctx = CollectContext(SINCE, NOW, FIXED_SALT, config.host_label, config.sqlite)
        cls.s = {s.native_id: s for s in t3_code.read(config.sources[0], ctx).sessions}

    @classmethod
    def tearDownClass(cls):
        cls._dir.cleanup()

    def test_one_thread_is_one_session_and_threads_outside_the_window_are_skipped(self):
        self.assertNotIn("thread-f", self.s)
        self.assertEqual(SourceKind.T3_CODE, self.s["thread-a"].source)

    def test_claude_code_native_id_is_the_join_key_and_other_drivers_do_not_join(self):
        self.assertEqual(SessionRef(SourceKind.CLAUDE_CODE, "s-t3-1"), self.s["thread-a"].provider_ref)
        self.assertIsNone(self.s["thread-b"].provider_ref)  # Codex: unverified, ADR-0009
        self.assertIsNone(self.s["thread-c"].provider_ref)

    def test_first_input_is_the_assignment_and_created_by_gives_the_responder(self):
        self.assertEqual([Assignment(utc(2026, 11, 21, 10), Responder.HUMAN)], of(self.s["thread-a"], Assignment))
        self.assertEqual(Responder.ORCHESTRATOR, of(self.s["thread-c"], Assignment)[0].responder)
        self.assertEqual(Responder.AUTOMATED, of(self.s["thread-g"], Assignment)[0].responder)

    def test_steer_then_answer_then_queued_follow_up(self):
        got = [(e.at.strftime("%H:%M:%S"), e.kind, e.responder) for e in of(self.s["thread-a"], Intervention)]
        self.assertEqual([("10:00:05", InterventionKind.STEER, Responder.HUMAN),
                          ("10:30:00", InterventionKind.ANSWER, Responder.HUMAN),   # after the "open a PR?" ask
                          ("10:31:00", InterventionKind.FOLLOW_UP, Responder.HUMAN)], got)

    def test_interrupt_requests_name_who_stopped_the_run_and_creation_source_backs_up_created_by(self):
        got = [(e.at.strftime("%H:%M"), e.kind, e.responder) for e in of(self.s["thread-d"], Intervention)]
        self.assertEqual([("12:10", InterventionKind.INTERRUPT, Responder.HUMAN),
                          ("12:15", InterventionKind.INTERRUPT, Responder.ORCHESTRATOR),  # its result item is skipped
                          ("12:20", InterventionKind.FOLLOW_UP, Responder.HUMAN),  # creationSource mobile
                          ("12:26", InterventionKind.ANSWER, Responder.UNKNOWN)], got)  # the user_input request

    def test_plain_text_ask_is_classified_hashed_and_answered(self):
        [ask] = of(self.s["thread-a"], Ask)
        self.assertEqual((AskType.PLAIN_TEXT, 1, Responder.HUMAN, utc(2026, 11, 21, 10, 30)),
                         (ask.ask_type, ask.classifier_version, ask.responder, ask.answered_at))
        text = "Do you want me to open a PR?"
        self.assertEqual((FIXED_SALT.hash_text(text), len(normalize_text(text))), (ask.text_hash, ask.length))

    def test_unknown_created_by_is_unknown_and_a_trailing_ask_stays_unanswered(self):
        g = self.s["thread-g"]
        self.assertEqual((InterventionKind.FOLLOW_UP, Responder.UNKNOWN),
                         (of(g, Intervention)[0].kind, of(g, Intervention)[0].responder))
        [ask] = of(g, Ask)
        self.assertEqual((Responder.UNKNOWN, None), (ask.responder, ask.answered_at))

    def test_user_input_request_is_a_structured_ask_answered_at_resolution(self):
        b = self.s["thread-b"]
        [ask] = of(b, Ask)
        self.assertEqual((AskType.STRUCTURED, None, Responder.UNKNOWN, utc(2026, 11, 22, 9, 6)),
                         (ask.ask_type, ask.classifier_version, ask.responder, ask.answered_at))
        self.assertEqual(FIXED_SALT.hash_text("q-scope"), ask.text_hash, "the answer text is never hashed")
        self.assertEqual([(utc(2026, 11, 22, 9, 6), InterventionKind.ANSWER)],
                         [(e.at, e.kind) for e in of(b, Intervention)])

    def test_a_user_input_ask_with_only_generic_question_ids_has_no_hash(self):
        [ask] = of(self.s["thread-d"], Ask)
        self.assertEqual((None, 0, utc(2026, 11, 21, 12, 26)), (ask.text_hash, ask.length, ask.answered_at))
        [named] = of(self.s["thread-b"], Ask)
        self.assertIsNotNone(named.text_hash, "a named question ID still hashes")

    def test_approval_requests_map_decisions_and_name_the_kind_as_the_tool(self):
        got = [(p.tool, p.outcome, p.responder) for p in of(self.s["thread-b"], PermissionRequest)]
        self.assertEqual([("command", PermissionOutcome.APPROVED, Responder.UNKNOWN),
                          ("file-change", PermissionOutcome.DENIED, Responder.UNKNOWN),
                          ("permission", PermissionOutcome.UNKNOWN, Responder.UNKNOWN),   # cancel
                          ("command", PermissionOutcome.APPROVED, Responder.UNKNOWN)],    # acceptForSession
                         got, "auth_refresh is not a permission request")
        self.assertEqual(utc(2026, 11, 22, 9, 2, 30), of(self.s["thread-b"], PermissionRequest)[0].decided_at)

    def test_idle_compaction_is_a_segment_not_an_input(self):
        b = self.s["thread-b"]
        self.assertEqual(2, b.segments)
        self.assertEqual(1, len(of(b, Assignment)))

    def test_turns_carry_tool_calls_and_per_turn_tokens(self):
        [turn] = self.s["thread-b"].turns
        self.assertEqual((utc(2026, 11, 22, 9), utc(2026, 11, 22, 9, 8), 3, 1000, 200),
                         (turn.started_at, turn.ended_at, turn.tool_calls, turn.input_tokens, turn.output_tokens))
        self.assertEqual((1000, 200, 300, 0), tuple(getattr(self.s["thread-b"].tokens, f)
                                                    for f in ("input", "output", "cache_read", "cache_write")))
        self.assertEqual([2, 0], [t.tool_calls for t in self.s["thread-a"].turns])
        self.assertEqual([None, None], [t.input_tokens for t in self.s["thread-a"].turns])

    def test_roles_and_parents(self):
        s = self.s
        self.assertEqual((SessionRole.ROOT, None, None), (s["thread-a"].role, s["thread-a"].parent, s["thread-a"].continues))
        self.assertEqual((SessionRole.DELEGATE, SessionRef(SourceKind.T3_CODE, "thread-b")),
                         (s["thread-c"].role, s["thread-c"].parent))
        self.assertEqual((SessionRole.ROOT, None, SessionRef(SourceKind.T3_CODE, "thread-a")),
                         (s["thread-d"].role, s["thread-d"].parent, s["thread-d"].continues))
        self.assertEqual((SessionRole.SUBAGENT, SessionRef(SourceKind.T3_CODE, "thread-b")),
                         (s["thread-e"].role, s["thread-e"].parent))

    def test_pull_requests_and_branch_come_from_the_thread_payload(self):
        self.assertEqual(("example-org/example-repo#31",), tuple(sorted(set(self.s["thread-a"].pr_refs))))
        self.assertEqual("fix/typo", self.s["thread-a"].branch)

    def test_the_project_root_is_the_working_directory_and_never_the_worktree_path(self):
        self.assertEqual("/home/user/src/app", self.s["thread-a"].cwd)


class RoleRulesTest(unittest.TestCase):
    def role(self, **payload):
        return t3_code.role_and_links(payload)[0]

    def test_unrecognised_relationships_and_unparented_subagents_are_unknown(self):
        self.assertEqual(SessionRole.UNKNOWN, self.role(lineage={"relationshipToParent": "side_chat",
                                                                 "parentThreadId": "x"}))
        self.assertEqual(SessionRole.UNKNOWN, self.role(lineage={"relationshipToParent": "subagent"}))
        self.assertEqual((SessionRole.UNKNOWN, SessionRef(SourceKind.T3_CODE, "x"), None),
                         t3_code.role_and_links({"lineage": {"relationshipToParent": "weird", "parentThreadId": "x"}}))

    def test_a_linked_environment_parent_makes_an_agent_started_thread_a_delegate(self):
        role, parent, _ = t3_code.role_and_links(
            {"createdBy": "agent", "delegatedFrom": {"environmentId": "e", "threadId": "up"}})
        self.assertEqual((SessionRole.DELEGATE, SessionRef(SourceKind.T3_CODE, "up")), (role, parent))

    def test_no_lineage_is_a_root(self):
        self.assertEqual(SessionRole.ROOT, self.role())


class PermissionAndAskRulesTest(unittest.TestCase):
    def test_decisions(self):
        outcome = t3_code.permission_outcome
        self.assertEqual(PermissionOutcome.APPROVED, outcome("resolved", "acceptAlways"))
        self.assertEqual(PermissionOutcome.DENIED, outcome("resolved", "decline"))
        self.assertEqual(PermissionOutcome.UNKNOWN, outcome("resolved", "cancel"))
        self.assertEqual(PermissionOutcome.UNKNOWN, outcome("pending", None))
        self.assertEqual(PermissionOutcome.UNKNOWN, outcome("expired", "accept"))

    def test_user_input_text_prefers_questions_with_options_then_answer_keys(self):
        with_questions = t3_code.user_input_text(
            {"questions": [{"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]}],
             "answers": {"q": "A"}})
        self.assertEqual(claude_code.structured_ask_text(
            {"questions": [{"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]}]}), with_questions)
        self.assertEqual("a\x1eb", t3_code.user_input_text({"answers": {"b": "secret", "a": "secret"}}))
        self.assertIsNone(t3_code.user_input_text({}), "nothing names the question")


class ColumnOrderTest(T3CodeCase):
    def test_columns_are_read_by_name_not_position(self):
        db = self.tmp / "reordered.sqlite"
        conn = sqlite3.connect(str(db))
        conn.executescript(
            "CREATE TABLE orchestration_v2_projection_threads "
            "(payload_json TEXT, updated_at TEXT, created_at TEXT, project_id TEXT, thread_id TEXT);"
            "INSERT INTO orchestration_v2_projection_threads VALUES "
            "('{\"branch\":\"b1\",\"createdBy\":\"user\"}','2026-11-10T08:10:00.000Z','2026-11-10T08:00:00.000Z','p','t1');")
        conn.commit()
        conn.close()
        config = self.make_config(sources=[{"kind": "t3_code", "path": str(db)}], isolated=True)
        ctx = CollectContext(SINCE, NOW, FIXED_SALT, config.host_label, config.sqlite)
        [session] = t3_code.read(config.sources[0], ctx).sessions
        self.assertEqual(("t1", "b1", utc(2026, 11, 10, 8), utc(2026, 11, 10, 8, 10)),
                         (session.native_id, session.branch, session.started_at, session.ended_at))


class JoinTest(T3CodeCase):
    def test_a_joined_session_keeps_each_contributing_records_source_label(self):
        t3 = self.read_fixture()["thread-a"]
        transcript = claude_code.read_transcript(CLAUDE / "-home-user-src-app" / "s-t3-1.jsonl", FIXED_SALT)
        config = self.make_config(isolated=True)
        records = [to_record(t3, source_label="household", config=config, salt=FIXED_SALT, collected_at=NOW),
                   to_record(transcript, source_label=None, config=config, salt=FIXED_SALT, collected_at=NOW)]
        [session] = [s for s in combine(records) if "s-t3-1" in s.key]
        self.assertEqual((None, "household"), session.source_labels, "stop-reason exclusion reads both (ADR-0045)")

    def test_a_claude_code_thread_and_its_transcript_are_one_session(self):
        t3 = self.read_fixture()["thread-a"]
        transcript = claude_code.read_transcript(CLAUDE / "-home-user-src-app" / "s-t3-1.jsonl", FIXED_SALT)
        config = self.make_config(isolated=True)
        records = [to_record(s, source_label=None, config=config, salt=FIXED_SALT, collected_at=NOW)
                   for s in (t3, transcript)]
        sessions = [s for s in combine(records) if "thread-a" in s.key or "s-t3-1" in s.key]
        [session] = sessions
        self.assertEqual((SourceKind.CLAUDE_CODE, SourceKind.T3_CODE), session.sources)
        self.assertEqual("workstation-a/claude_code//s-t3-1", session.key)
        s = session.summary
        self.assertEqual(Responder.HUMAN, s.assignment_responder, "the transcript alone says unknown")
        self.assertEqual({"steer.human": 1, "answer.human": 1, "follow_up.human": 1}, s.interventions)
        self.assertEqual({"plain_text.human": 1}, s.asks, "T3 Code's answer says who answered the transcript's plain-text ask")
        self.assertEqual(("example-org/example-repo#31",), session.pr_refs)


@st.composite
def conversations(draw):
    base = utc(2026, 11, 5)
    at = lambda s: base + timedelta(seconds=s)
    seconds = sorted(draw(st.sets(st.integers(1, 10_000), min_size=1, max_size=8)))
    intents = st.sampled_from([None, "turn_start", "queued_turn", "steer", "promoted_queued_to_steer"])
    inputs = [t3_code._Input(at(s), draw(intents),
                             draw(st.sampled_from(list(Responder)))) for s in seconds]
    texts = st.sampled_from(["Done.", "Should I continue?", "Which option do you prefer?", "ok"])
    said_at = sorted(draw(st.sets(st.integers(1, 10_000), max_size=6)))
    said = [t3_code._Said(at(s), draw(texts)) for s in said_at]
    return inputs, said


class ConversationInvariantsTest(unittest.TestCase):
    @given(conversations(), st.lists(st.integers(0, 10_000), max_size=3))
    def test_one_assignment_one_intervention_per_later_input_and_answers_follow_asks(self, case, stops):
        inputs, said = case
        interrupts = [utc(2026, 11, 5) + timedelta(seconds=n) for n in stops]  # the same base as conversations()
        events = t3_code.conversation_events(inputs, said, interrupts, FIXED_SALT)
        for answer in (e for e in of_events(events, Intervention) if e.kind is InterventionKind.ANSWER):
            [ask] = [a for a in of_events(events, Ask) if a.answered_at == answer.at]
            self.assertFalse(any(ask.at <= t <= answer.at for t in interrupts),
                             "an input after an interrupt never answers the ask before it")
        self.assertEqual(1, len(of_events(events, Assignment)))
        self.assertEqual(len(inputs) - 1, len(of_events(events, Intervention)))
        answers = [e for e in of_events(events, Intervention) if e.kind is InterventionKind.ANSWER]
        answered = [a for a in of_events(events, Ask) if a.answered_at is not None]
        self.assertEqual(sorted(e.at for e in answers), sorted(a.answered_at for a in answered))
        for event in events:
            self.assertEqual(timezone.utc, event.at.tzinfo)

    @given(st.dictionaries(st.sampled_from(["createdBy", "scheduledTaskId", "x"]),
                           st.one_of(st.none(), st.text(max_size=5), st.integers())))
    def test_input_responder_total(self, payload):
        self.assertIsInstance(t3_code.input_responder(payload), Responder)


    @given(st.booleans(), st.sampled_from(["user", "agent", "system", "bot", None]),
           st.sampled_from(["web", "mobile", "mcp", "provider", "server", "cli", None]))
    def test_a_schedule_then_created_by_then_creation_source_names_the_responder(self, scheduled, by, source):
        payload = {k: v for k, v in (("scheduledTaskId", "task-1" if scheduled else None), ("createdBy", by),
                                     ("creationSource", source)) if v is not None}
        created_by = {"user": Responder.HUMAN, "agent": Responder.ORCHESTRATOR, "system": Responder.AUTOMATED}
        creation = {"web": Responder.HUMAN, "mobile": Responder.HUMAN, "mcp": Responder.ORCHESTRATOR,
                    "provider": Responder.ORCHESTRATOR}
        expected = (Responder.AUTOMATED if scheduled else created_by.get(by)
                    or creation.get(source, Responder.UNKNOWN))
        self.assertEqual(expected, t3_code.input_responder(payload))

    @given(st.lists(st.tuples(st.sampled_from(["run_interrupt_request", "run_interrupt_result", "user_message"]),
                              st.sampled_from(["Stopped by user", "Stopped by an agent: x", "Stopped", ""])
                              .flatmap(lambda p: st.text(max_size=6).map(lambda t: p + t))), max_size=6))
    def test_each_interrupt_request_is_one_interrupt_by_whoever_its_message_names(self, items):
        # Odd items carry their own `createdAt`, half an hour after the row's `updated_at`; it wins.
        rows = [{"type": kind, "updated_at": f"2026-11-21T12:{i:02d}:00.000Z",
                 "payload_json": __import__("json").dumps(
                     {"message": message, **({"createdAt": f"2026-11-21T12:{i + 30:02d}:00.000Z"} if i % 2 else {})})}
                for i, (kind, message) in enumerate(items)]
        got = [(e.at.minute, e.responder) for e in t3_code.interrupt_events(rows)]
        expected = [(i + 30 if i % 2 else i,
                     Responder.HUMAN if m.startswith("Stopped by user") else Responder.ORCHESTRATOR
                     if m.startswith("Stopped by an agent") else Responder.UNKNOWN)
                    for i, (kind, m) in enumerate(items) if kind == "run_interrupt_request"]
        self.assertEqual(expected, got)

    @given(st.lists(st.from_regex(r"\Aq[0-9]{1,3}(_other)?\Z"), max_size=4),
           st.lists(st.from_regex(r"\A[a-z][a-z0-9_-]{0,8}\Z").filter(
               lambda k: not __import__("re").fullmatch(r"q[0-9]+(_other)?", k)), max_size=2))
    def test_only_an_ask_named_by_something_besides_generic_ids_has_a_hash(self, generic, named):
        payload = {"kind": "user_input", "status": "resolved", "createdAt": "2026-11-20T09:00:00.000Z",
                   "resolvedAt": "2026-11-20T09:01:00.000Z", "answers": {k: "x" for k in generic + named}}
        [ask] = of_events(t3_code.request_events([{"payload_json": __import__("json").dumps(payload)}],
                                                 FIXED_SALT), Ask)
        self.assertEqual(bool(named), ask.text_hash is not None)
        with_questions = dict(payload, questions=[{"id": "q1", "question": "Which?", "options": []}])
        [ask] = of_events(t3_code.request_events([{"payload_json": __import__("json").dumps(with_questions)}],
                                                 FIXED_SALT), Ask)
        self.assertIsNotNone(ask.text_hash, "question text always hashes, whatever the IDs")

def of_events(events, cls):
    return [e for e in events if isinstance(e, cls)]



class BugbotRegressionTest(unittest.TestCase):
    def test_a_subagent_without_a_creation_source_is_not_counted_as_an_agent_start(self):
        role, parent, _ = t3_code.role_and_links({"createdBy": "agent",
                                                  "lineage": {"parentThreadId": "p", "relationshipToParent": "subagent"}})
        self.assertEqual((SessionRole.SUBAGENT, "p"), (role, parent.native_id))

    def test_compaction_housekeeping_is_never_an_input_even_through_the_fallback(self):
        import json
        compact = {"createdBy": "agent", "creationSource": "server", "createdAt": "2026-11-20T09:00:00.000Z"}
        idle = {"idleCompaction": True, "createdBy": "user", "createdAt": "2026-11-20T09:01:00.000Z"}
        human = {"createdBy": "user", "createdAt": "2026-11-20T09:02:00.000Z"}
        rows = lambda payloads: [{"payload_json": json.dumps(p)} for p in payloads]
        items = [{"payload_json": json.dumps(dict(p, messageId=str(i))), "ordinal": i}
                 for i, p in enumerate([compact, idle])]
        self.assertEqual([], t3_code._inputs(items, {}, rows([compact, idle])),
                         "when every turn item is housekeeping, the message fallback must not bring them back")
        inputs = t3_code._inputs([], {}, rows([compact, idle, human]))
        self.assertEqual([Responder.HUMAN], [i.responder for i in inputs])

    def test_request_status_falls_back_to_the_payload_like_kind_and_times(self):
        import json
        payload = {"kind": "user_input", "status": "resolved", "createdAt": "2026-11-20T09:00:00.000Z",
                   "resolvedAt": "2026-11-20T09:05:00.000Z"}
        approval = {"kind": "command", "status": "resolved", "decision": "accept",
                    "createdAt": "2026-11-20T09:10:00.000Z", "resolvedAt": "2026-11-20T09:11:00.000Z"}
        events = t3_code.request_events([{"payload_json": json.dumps(payload)},
                                         {"payload_json": json.dumps(approval)}], FIXED_SALT)
        [ask] = [e for e in events if isinstance(e, Ask)]
        [permission] = [e for e in events if isinstance(e, PermissionRequest)]
        self.assertIsNotNone(ask.answered_at)
        self.assertEqual(PermissionOutcome.APPROVED, permission.outcome)


if __name__ == "__main__":
    unittest.main()
