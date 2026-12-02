import json
import sqlite3
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from hypothesis import given, strategies as st

from agent_autonomy_metrics.collect import CollectContext, CollectedSession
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
)
from agent_autonomy_metrics.records import encode
from agent_autonomy_metrics.sources import hermes
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase, source_golden

FIXTURE_DIR = FIXTURES / "hermes"
T0 = 1795165200  # 2026-11-20 09:00:00 UTC, the fixture's time base
NOW = datetime(2026, 11, 29, 4, tzinfo=timezone.utc)
SINCE = datetime(2026, 11, 1, tzinfo=timezone.utc)
ORCH_PREFIX = "ORCH-TEST:"  # synthetic; real prefixes live only in a host's config (ADR-0043)


def at(offset: float) -> datetime:
    return datetime.fromtimestamp(T0 + offset, timezone.utc)


def build_db(path: Path, script: str) -> Path:
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(script)
        conn.commit()
    finally:
        conn.close()
    return path


class HermesCase(TempDirTestCase):
    def fixture_db(self, name: str, folder: str = "") -> Path:
        return build_db(self.tmp / f"{folder}{name}.db", (FIXTURE_DIR / f"{name}.sql").read_text(encoding="utf-8"))

    def source(self, db: Path, label: str = "default") -> dict:
        return {"kind": "hermes", "label": label, "path": str(db), "orchestrator_prefixes": [ORCH_PREFIX]}

    def read_sessions(self, db: Path, label: str = "default", since: datetime = SINCE) -> Dict[str, CollectedSession]:
        config = self.make_config(sources=[self.source(db, label)])
        ctx = CollectContext(since, NOW, FIXED_SALT, config.host_label, config.sqlite)
        return {s.native_id: s for s in hermes.read(config.sources[0], ctx).sessions}


class HermesGoldenTest(HermesCase):
    def test_default_profile_matches_golden(self):
        db = self.fixture_db("default")
        records = {r.native_id: r for r in source_golden(self, hermes.read, self.source(db), "hermes/default.json")}
        self.assertEqual({"h-cli-1", "h-sub-1", "h-cli-2", "h-odd-1", "h-compact-1", "h-rot-1", "h-rot-sub",
                          "h-cron-1", "h-cron-empty-1", "h-cron-empty-2", "h-tg-1", "h-local-1", "h-desk-1", "h-orch-1"}, set(records),
                         "h-old-1 is outside the window and h-rot-2 is folded into h-rot-1")
        self.assertEqual({"default"}, {r.source_label for r in records.values()})

    def test_default_profile_counts_only_matches_golden(self):
        source_golden(self, hermes.read, self.source(self.fixture_db("default")), "hermes/default-counts-only.json",
                      privacy_level="counts-only")

    def test_older_schema_matches_golden(self):
        db = self.fixture_db("legacy")
        records = source_golden(self, hermes.read, self.source(db, "legacy"), "hermes/legacy.json")
        self.assertEqual(["l-cli-1"], [r.native_id for r in records])

    def test_profile_with_other_column_order_matches_golden(self):
        db = self.fixture_db("work")
        source_golden(self, hermes.read, self.source(db, "work"), "hermes/work.json")

    def test_columns_are_selected_by_name_not_position(self):
        default = {r.native_id: encode(r) for r in source_golden(
            self, hermes.read, self.source(self.fixture_db("default")), "hermes/default.json")}
        work = {r.native_id: encode(r) for r in source_golden(
            self, hermes.read, self.source(self.fixture_db("work"), "default"), "hermes/work-as-default.json")}
        self.assertEqual({"h-cli-1", "h-sub-1", "h-rot-1"}, set(work))
        for native_id, record in work.items():
            self.assertEqual(default[native_id], record)


class HermesExtractionTest(HermesCase):
    """The extraction rules of docs/extraction.md, one by one, on the default fixture."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import tempfile
        cls._dir = tempfile.TemporaryDirectory()
        db = build_db(Path(cls._dir.name) / "default.db", (FIXTURE_DIR / "default.sql").read_text(encoding="utf-8"))
        legacy = build_db(Path(cls._dir.name) / "legacy.db", (FIXTURE_DIR / "legacy.sql").read_text(encoding="utf-8"))

        def read(path, label):
            from agent_autonomy_metrics.config import parse_config
            config = parse_config({"config_version": 1, "host_label": "workstation-a", "isolated": True,
                                   "destination_dir": cls._dir.name + "/out", "state_dir": cls._dir.name + "/st",
                                   "sources": [{"kind": "hermes", "label": label, "path": str(path),
                                                "orchestrator_prefixes": [ORCH_PREFIX]}]})
            ctx = CollectContext(SINCE, NOW, FIXED_SALT, config.host_label, config.sqlite)
            return {s.native_id: s for s in hermes.read(config.sources[0], ctx).sessions}

        cls.all = read(db, "default")
        cls.legacy = read(legacy, "legacy")

    @classmethod
    def tearDownClass(cls):
        cls._dir.cleanup()

    def of(self, native_id, cls):
        return [e for e in self.all[native_id].events if isinstance(e, cls)]

    def test_window_keeps_sessions_with_activity_since_the_start_and_drops_older_ones(self):
        self.assertNotIn("h-old-1", self.all)
        self.assertEqual(at(0), self.all["h-cli-1"].started_at)
        self.assertEqual(at(1200), self.all["h-cli-1"].ended_at)

    def test_first_user_message_is_the_assignment_and_follows_the_surface(self):
        self.assertEqual([Assignment(at(1), Responder.HUMAN)], self.of("h-cli-1", Assignment))

    def test_interventions_in_order(self):
        got = [(e.at, e.kind, e.responder) for e in self.of("h-cli-1", Intervention)]
        self.assertEqual([
            (at(60), InterventionKind.ANSWER, Responder.HUMAN),         # clarify answered
            (at(720), InterventionKind.INTERRUPT, Responder.UNKNOWN),   # [Command interrupted]: initiator not shown
            (at(800), InterventionKind.ANSWER, Responder.HUMAN),        # after the plain-text ask
            (at(1000), InterventionKind.FOLLOW_UP, Responder.HUMAN),
        ], got)

    def test_clarify_is_a_structured_ask_answered_per_its_result(self):
        structured = [a for a in self.of("h-cli-1", Ask) if a.ask_type is AskType.STRUCTURED]
        answered, skipped = structured
        self.assertEqual(FIXED_SALT.hash_text("Which framework?\x1fReact\x1fVue"), answered.text_hash)
        self.assertEqual((at(5), Responder.HUMAN, at(60)), (answered.at, answered.responder, answered.answered_at))
        self.assertIsNone(answered.classifier_version)
        self.assertEqual((at(680), Responder.UNKNOWN, None), (skipped.at, skipped.responder, skipped.answered_at))

    def test_plain_text_ask_is_the_last_assistant_message_before_the_stop(self):
        [plain] = [a for a in self.of("h-cli-1", Ask) if a.ask_type is AskType.PLAIN_TEXT]
        text = "The command was interrupted. Should I also add a password reset link?"
        self.assertEqual((at(725), FIXED_SALT.hash_text(text), 1, Responder.HUMAN, at(800)),
                         (plain.at, plain.text_hash, plain.classifier_version, plain.responder, plain.answered_at))

    def test_permission_requests_from_approval_text(self):
        got = [(p.at, p.tool, p.outcome, p.responder, p.decided_at) for p in self.of("h-cli-1", PermissionRequest)]
        self.assertEqual([
            (at(65), "terminal", PermissionOutcome.APPROVED, Responder.HUMAN, at(67)),
            (at(70), "terminal", PermissionOutcome.DENIED, Responder.HUMAN, at(72)),
            (at(75), "terminal", PermissionOutcome.UNKNOWN, Responder.UNKNOWN, at(677)),   # timed out
        ], got)

    def test_linking_and_attribution_evidence(self):
        s = self.all["h-cli-1"]
        self.assertEqual(("example-org/example-repo#12",), tuple(sorted(set(s.pr_refs))))
        self.assertEqual(("1a2b3c4",), s.commit_shas)
        [post] = s.gh_posts
        self.assertEqual(("example-org/example-repo#12", ("issue_comment:555001",), at(805)), (post.pr, post.refs, post.at))

    def test_cost_prefers_actual_over_estimated_and_tokens_come_from_the_columns(self):
        s = self.all["h-cli-1"]
        self.assertAlmostEqual(0.05, s.cost_usd)
        self.assertEqual((1200, 340, 5000, 200), (s.tokens.input, s.tokens.output, s.tokens.cache_read,
                                                  s.tokens.cache_write))
        self.assertAlmostEqual(0.002, self.all["h-sub-1"].cost_usd)
        self.assertIsNone(self.all["h-cron-1"].cost_usd)

    def test_repository_branch_end_reason_and_errors(self):
        s = self.all["h-cli-1"]
        self.assertEqual(("/home/user/src/app", "feat/login", "cli_close", 0), (s.cwd, s.branch, s.end_reason, s.errors))
        self.assertEqual("/home/user/src/parser", self.all["h-compact-1"].cwd, "no git_repo_root: falls back to cwd")

    def test_turns_end_at_the_last_agent_row_and_count_tool_result_rows(self):
        turns = [(t.started_at, t.ended_at, t.tool_calls) for t in self.all["h-cli-1"].turns]
        self.assertEqual([
            (at(1), at(5), 1),        # ends at the clarify ask: the wait for the human is not agent time
            (at(60), at(725), 5),     # the answer starts a turn: approval, denial, timeout, skipped clarify, interrupt
            (at(800), at(815), 2),    # after the plain-text ask: gh post and commit
            (at(1000), at(1010), 0),
        ], turns)

    def test_deferred_tool_name_is_recovered_from_the_assistant_call(self):
        [perm] = self.of("h-sub-1", PermissionRequest)
        self.assertEqual(("terminal", PermissionOutcome.APPROVED, Responder.HUMAN), (perm.tool, perm.outcome,
                                                                                   perm.responder))
        self.assertEqual(2, sum(t.tool_calls for t in self.all["h-sub-1"].turns), "counted from tool-result rows")

    def test_subagent_source_is_a_delegate_assigned_by_its_orchestrator(self):
        s = self.all["h-sub-1"]
        self.assertEqual(SessionRole.DELEGATE, s.role)
        self.assertEqual(SessionRef(SourceKind.HERMES, "h-cli-1", "default"), s.parent)
        self.assertIsNone(s.continues)
        self.assertEqual([Assignment(at(20), Responder.ORCHESTRATOR)], self.of("h-sub-1", Assignment))

    def test_child_with_the_parents_interactive_source_is_a_continuation(self):
        s = self.all["h-cli-2"]
        self.assertEqual((SessionRole.ROOT, None, SessionRef(SourceKind.HERMES, "h-cli-1", "default")),
                         (s.role, s.parent, s.continues))
        self.assertEqual([Assignment(at(3001), Responder.HUMAN)], self.of("h-cli-2", Assignment))

    def test_child_with_an_unrecognized_source_is_unknown_and_keeps_its_parent(self):
        s = self.all["h-odd-1"]
        self.assertEqual((SessionRole.UNKNOWN, SessionRef(SourceKind.HERMES, "h-cli-1", "default"), None),
                         (s.role, s.parent, s.continues))
        self.assertEqual([Assignment(at(41), Responder.UNKNOWN)], self.of("h-odd-1", Assignment))

    def test_in_place_compaction_is_a_segment_and_duplicate_message_uids_count_once(self):
        s = self.all["h-compact-1"]
        self.assertEqual(2, s.segments)
        self.assertEqual([Assignment(at(5001), Responder.HUMAN)], self.of("h-compact-1", Assignment))
        self.assertEqual(1, sum(t.tool_calls for t in s.turns))

    def test_rewound_rows_still_happened_and_the_compaction_summary_is_not_an_input(self):
        got = [(e.at, e.kind) for e in self.of("h-compact-1", Intervention)]
        self.assertEqual([(at(5020), InterventionKind.ANSWER),     # answers the plain-text ask
                          (at(5300), InterventionKind.FOLLOW_UP),  # active=0, compacted=0: undone, kept
                          (at(5400), InterventionKind.FOLLOW_UP)], got)

    def test_rotation_compression_child_is_folded_into_its_parent_session(self):
        s = self.all["h-rot-1"]
        self.assertNotIn("h-rot-2", self.all)
        self.assertEqual((SessionRole.ROOT, None, None, 2), (s.role, s.parent, s.continues, s.segments))
        self.assertEqual((at(7000), at(7600), "tui_close"), (s.started_at, s.ended_at, s.end_reason))
        self.assertEqual([Assignment(at(7001), Responder.HUMAN)], self.of("h-rot-1", Assignment))
        [ask] = self.of("h-rot-1", Ask)
        self.assertEqual((at(7100), at(7310), Responder.HUMAN), (ask.at, ask.answered_at, ask.responder))
        self.assertEqual([(at(7310), InterventionKind.ANSWER)], [(e.at, e.kind) for e in self.of("h-rot-1", Intervention)])
        self.assertAlmostEqual(0.03, s.cost_usd)
        self.assertEqual((300, 130), (s.tokens.input, s.tokens.output))

    def test_a_delegate_of_a_folded_row_points_at_the_sessions_first_row(self):
        s = self.all["h-rot-sub"]
        self.assertEqual((SessionRole.DELEGATE, SessionRef(SourceKind.HERMES, "h-rot-1", "default")),
                         (s.role, s.parent))

    def test_responders_follow_the_session_surface(self):
        self.assertEqual([Assignment(at(9001), Responder.AUTOMATED)], self.of("h-cron-1", Assignment))
        self.assertEqual([Assignment(at(9501), Responder.HUMAN)], self.of("h-tg-1", Assignment))
        self.assertEqual([Assignment(at(9601), Responder.UNKNOWN)], self.of("h-local-1", Assignment),
                         "source `local` with no created_source says nothing about who typed")

    def test_hermes_notifications_and_compaction_summaries_are_never_a_person(self):
        got = [(e.at, e.kind, e.responder) for e in self.of("h-desk-1", Intervention)]
        self.assertEqual([(at(10820), InterventionKind.FOLLOW_UP, Responder.AUTOMATED),  # hidden
                          (at(10840), InterventionKind.FOLLOW_UP, Responder.AUTOMATED),  # internal_notification
                          (at(10850), InterventionKind.FOLLOW_UP, Responder.AUTOMATED),  # process_complete
                          (at(10860), InterventionKind.FOLLOW_UP, Responder.AUTOMATED),  # async_delegation_complete
                          (at(10880), InterventionKind.ANSWER, Responder.HUMAN),
                          (at(10895), InterventionKind.STEER, Responder.HUMAN)], got,
                         "the [CONTEXT COMPACTION summary at 10870 is not an input")
        [ask] = self.of("h-desk-1", Ask)
        self.assertEqual((at(10830), Responder.HUMAN, at(10880)), (ask.at, ask.responder, ask.answered_at),
                         "a notification does not answer the plain-text ask; the person does")

    def test_a_steer_does_not_end_the_turn(self):
        last = self.all["h-desk-1"].turns[-1]
        self.assertEqual((at(10880), at(10910), 1), (last.started_at, last.ended_at, last.tool_calls))

    def test_a_configured_orchestrator_prefix_makes_a_row_the_orchestrators(self):
        self.assertEqual([Assignment(at(11801), Responder.ORCHESTRATOR)], self.of("h-orch-1", Assignment),
                         "the brief starts with the prefix after leading whitespace")
        self.assertEqual([(at(11820), Responder.ORCHESTRATOR), (at(11840), Responder.HUMAN)],
                         [(e.at, e.responder) for e in self.of("h-orch-1", Intervention)])

    def test_older_schema_without_uid_or_created_source_still_reads(self):
        s = self.legacy["l-cli-1"]
        self.assertEqual([Assignment(at(1), Responder.HUMAN)], [e for e in s.events if isinstance(e, Assignment)])
        [perm] = [e for e in s.events if isinstance(e, PermissionRequest)]
        self.assertEqual(("terminal", PermissionOutcome.APPROVED, Responder.HUMAN), (perm.tool, perm.outcome,
                                                                                   perm.responder))
        [ask] = [e for e in s.events if isinstance(e, Ask)]
        self.assertEqual((AskType.PLAIN_TEXT, Responder.HUMAN, at(100)), (ask.ask_type, ask.responder, ask.answered_at))
        self.assertEqual(("main", "/home/user/src/legacy"), (s.branch, s.cwd))
        self.assertAlmostEqual(0.001, s.cost_usd)


# --- properties -----------------------------------------------------------

SESSION_COLUMNS = ["id", "source", "created_source", "started_at", "ended_at", "title"]
MESSAGE_COLUMNS = ["id", "session_id", "role", "content", "timestamp", "message_uid", "active", "compacted",
                   "tool_name"]
BASE_SESSION = {"id": "p-1", "source": "cli", "created_source": "cli", "started_at": T0, "ended_at": T0 + 100,
                "title": "invented"}
BASE_MESSAGES = [
    {"id": 1, "session_id": "p-1", "role": "user", "content": "Do the task", "timestamp": T0 + 1,
     "message_uid": "u1", "active": 1, "compacted": 0, "tool_name": None},
    {"id": 2, "session_id": "p-1", "role": "assistant", "content": "Should I continue?", "timestamp": T0 + 5,
     "message_uid": "a1", "active": 1, "compacted": 0, "tool_name": None},
    {"id": 3, "session_id": "p-1", "role": "user", "content": "Yes", "timestamp": T0 + 20,
     "message_uid": "u2", "active": 1, "compacted": 0, "tool_name": None},
    {"id": 4, "session_id": "p-1", "role": "tool", "content": "{}", "timestamp": T0 + 25,
     "message_uid": "t1", "active": 1, "compacted": 0, "tool_name": "terminal"},
    {"id": 5, "session_id": "p-1", "role": "assistant", "content": "Done.", "timestamp": T0 + 30,
     "message_uid": "a2", "active": 1, "compacted": 0, "tool_name": None},
]


def make_db(path: Path, session_cols: List[str], message_cols: List[str], messages: List[dict]) -> Path:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(f"CREATE TABLE sessions ({', '.join(session_cols)})")
        conn.execute(f"CREATE TABLE messages ({', '.join(message_cols)})")
        conn.execute(f"INSERT INTO sessions ({', '.join(session_cols)}) VALUES ({', '.join('?' * len(session_cols))})",
                     [BASE_SESSION.get(c) for c in session_cols])
        for m in messages:
            conn.execute(f"INSERT INTO messages ({', '.join(message_cols)}) VALUES ({', '.join('?' * len(message_cols))})",
                         [m.get(c) for c in message_cols])
        conn.commit()
    finally:
        conn.close()
    return path


class HermesPropertyTest(HermesCase):
    def collect(self, db: Path):
        sessions = self.read_sessions(db)
        self.assertEqual({"p-1"}, set(sessions))
        return sessions["p-1"]

    @given(st.permutations(SESSION_COLUMNS), st.permutations(MESSAGE_COLUMNS))
    def test_column_order_does_not_change_the_session(self, session_cols, message_cols):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            canonical = make_db(Path(tmp) / "a.db", SESSION_COLUMNS, MESSAGE_COLUMNS, BASE_MESSAGES)
            shuffled = make_db(Path(tmp) / "b.db", list(session_cols), list(message_cols), BASE_MESSAGES)
            self.tmp = Path(tmp)
            self.assertEqual(self.collect(canonical), self.collect(shuffled))

    @given(st.lists(st.sampled_from(range(len(BASE_MESSAGES))), unique=True), st.booleans())
    def test_archived_copies_of_a_message_uid_never_change_the_session(self, picks, archive_first):
        import tempfile
        copies = []
        for n, index in enumerate(picks):
            copy = dict(BASE_MESSAGES[index])
            copy.update({"id": 100 + n, "active": 0, "compacted": 1})
            copies.append(copy)
        with tempfile.TemporaryDirectory() as tmp:
            plain = make_db(Path(tmp) / "a.db", SESSION_COLUMNS, MESSAGE_COLUMNS, BASE_MESSAGES)
            rows = (copies + BASE_MESSAGES) if archive_first else (BASE_MESSAGES + copies)
            duplicated = make_db(Path(tmp) / "b.db", SESSION_COLUMNS, MESSAGE_COLUMNS, rows)
            self.tmp = Path(tmp)
            base, dup = self.collect(plain), self.collect(duplicated)
            self.assertEqual(base.events, dup.events)
            self.assertEqual(base.turns, dup.turns)

    @given(st.lists(st.tuples(st.integers(0, 30), st.sampled_from(
        sorted(hermes.NOTIFICATION_DISPLAY_KINDS) + ["compaction", "steer"])), max_size=6))
    def test_hermes_own_rows_never_add_or_change_a_persons_input(self, inserted):
        import tempfile
        columns = MESSAGE_COLUMNS + ["display_kind", "_compressed_summary"]
        extra = []
        for n, (offset, kind) in enumerate(inserted):
            row = {"id": 200 + n, "session_id": "p-1", "role": "user", "content": "[synthetic]",
                   "timestamp": T0 + (max(offset, 1) if kind == "steer" else offset), "message_uid": f"x{n}",
                   "active": 1, "compacted": 0}
            if kind == "compaction":
                row.update(content="[CONTEXT COMPACTION] synthetic", _compressed_summary=n % 2)
            else:
                row["display_kind"] = kind
            extra.append(row)
        with tempfile.TemporaryDirectory() as tmp:
            self.tmp = Path(tmp)
            base = self.collect(make_db(Path(tmp) / "a.db", SESSION_COLUMNS, columns, BASE_MESSAGES))
            got = self.collect(make_db(Path(tmp) / "b.db", SESSION_COLUMNS, columns, BASE_MESSAGES + extra))

        def persons(session):
            return [e for e in session.events if getattr(e, "responder", None) is Responder.HUMAN
                    and getattr(e, "kind", None) is not InterventionKind.STEER]
        self.assertEqual(persons(base), persons(got))
        steers = [e for e in got.events if isinstance(e, Intervention) and e.kind is InterventionKind.STEER]
        self.assertEqual(sum(k == "steer" for _, k in inserted), len(steers))
        self.assertTrue(all(e.responder is Responder.HUMAN for e in steers))
        notified = [e for e in got.events if isinstance(e, Intervention) and e.responder is Responder.AUTOMATED]
        self.assertEqual(sum(k in hermes.NOTIFICATION_DISPLAY_KINDS and o >= 1 for o, k in inserted), len(notified),
                         "a notification ahead of the first prompt (at T0 + 1) is not an input at all")

    @given(st.lists(st.sampled_from(sorted(hermes.NOTIFICATION_DISPLAY_KINDS)), min_size=1, max_size=4))
    def test_a_persons_answer_answers_every_ask_the_agent_made_while_hermes_woke_it(self, kinds):
        import tempfile
        columns = MESSAGE_COLUMNS + ["display_kind"]
        rows = [dict(BASE_MESSAGES[0]), dict(BASE_MESSAGES[1])]  # the task, then "Should I continue?"
        for n, kind in enumerate(kinds):
            rows.append({"id": 10 + 2 * n, "session_id": "p-1", "role": "user", "content": "[synthetic]",
                         "timestamp": T0 + 6 + 2 * n, "message_uid": f"n{n}", "display_kind": kind})
            rows.append({"id": 11 + 2 * n, "session_id": "p-1", "role": "assistant",
                         "content": f"Should I continue with step {n}?", "timestamp": T0 + 7 + 2 * n,
                         "message_uid": f"q{n}"})
        rows.append(dict(BASE_MESSAGES[2], timestamp=T0 + 60))  # the person's "Yes"
        with tempfile.TemporaryDirectory() as tmp:
            self.tmp = Path(tmp)
            session = self.collect(make_db(Path(tmp) / "a.db", SESSION_COLUMNS, columns, rows))
        asks = [e for e in session.events if isinstance(e, Ask)]
        self.assertEqual(len(kinds) + 1, len(asks))
        self.assertEqual({(Responder.HUMAN, at(60))}, {(a.responder, a.answered_at) for a in asks})

    @given(st.lists(st.sampled_from(sorted(hermes.NOTIFICATION_DISPLAY_KINDS)), min_size=1, max_size=3))
    def test_a_session_of_only_notifications_records_nothing(self, kinds):
        import tempfile
        rows = [{"id": n + 1, "session_id": "p-1", "role": "user", "content": "[synthetic]", "timestamp": T0 + n,
                 "message_uid": f"k{n}", "display_kind": kind} for n, kind in enumerate(kinds)]
        with tempfile.TemporaryDirectory() as tmp:
            self.tmp = Path(tmp)
            session = self.collect(make_db(Path(tmp) / "a.db", SESSION_COLUMNS, MESSAGE_COLUMNS + ["display_kind"],
                                           rows))
        self.assertEqual(((), ()), (session.events, session.turns), "so its tree is empty (docs/metrics.md)")

    @given(st.sampled_from(sorted(hermes.NOTIFICATION_DISPLAY_KINDS)), st.booleans())
    def test_a_kickoff_notification_is_the_assignment_only_when_the_agent_acts_on_it(self, kind, acted):
        import tempfile
        columns = MESSAGE_COLUMNS + ["display_kind"]
        rows = [{"id": 1, "session_id": "p-1", "role": "user", "content": "[synthetic]", "timestamp": T0,
                 "message_uid": "k", "display_kind": kind}]
        if acted:
            rows.append({"id": 2, "session_id": "p-1", "role": "assistant", "content": "Should I start?",
                         "timestamp": T0 + 5, "message_uid": "a"})
        rows.append({"id": 3, "session_id": "p-1", "role": "user", "content": "Yes, start.",
                     "timestamp": T0 + 20, "message_uid": "u"})
        with tempfile.TemporaryDirectory() as tmp:
            self.tmp = Path(tmp)
            session = self.collect(make_db(Path(tmp) / "a.db", SESSION_COLUMNS, columns, rows))
        inputs = [(e.at, type(e).__name__, getattr(e, "kind", None), e.responder) for e in session.events
                  if isinstance(e, (Assignment, Intervention))]
        if acted:
            self.assertEqual([(at(0), "Assignment", None, Responder.AUTOMATED),
                              (at(20), "Intervention", InterventionKind.ANSWER, Responder.HUMAN)], inputs)
            [ask] = [e for e in session.events if isinstance(e, Ask)]
            self.assertEqual((Responder.HUMAN, at(20)), (ask.responder, ask.answered_at))
            self.assertEqual((at(0), at(5)), (session.turns[0].started_at, session.turns[0].ended_at),
                             "the agent's work on the kickoff is a turn")
        else:
            self.assertEqual([(at(20), "Assignment", None, Responder.HUMAN)], inputs)
            self.assertEqual([at(20)], [t.started_at for t in session.turns], "no empty kickoff turn")

    @given(st.lists(st.text("ab: ", min_size=1, max_size=4).filter(str.strip), max_size=3),
           st.lists(st.text("ab: x", max_size=8), min_size=1, max_size=6))
    def test_a_row_is_the_orchestrators_exactly_when_it_starts_with_a_configured_prefix(self, prefixes, texts):
        import tempfile
        rows = [{"id": i + 1, "session_id": "p-1", "role": "user", "content": text, "timestamp": T0 + 10 * i,
                 "message_uid": f"u{i}", "active": 1, "compacted": 0} for i, text in enumerate(texts)]
        with tempfile.TemporaryDirectory() as tmp:
            db = make_db(Path(tmp) / "a.db", SESSION_COLUMNS, MESSAGE_COLUMNS, rows)
            config = self.make_config(sources=[{"kind": "hermes", "label": "default", "path": str(db),
                                                "orchestrator_prefixes": prefixes}])
            ctx = CollectContext(SINCE, NOW, FIXED_SALT, config.host_label, config.sqlite)
            [session] = hermes.read(config.sources[0], ctx).sessions
        inputs = [e for e in session.events if isinstance(e, (Assignment, Intervention))]
        expected = [Responder.ORCHESTRATOR if any(t.lstrip().startswith(p) for p in prefixes) else Responder.HUMAN
                    for t in texts]
        self.assertEqual(expected, [e.responder for e in inputs])

    @given(st.booleans(), st.booleans())
    def test_the_orchestrator_prefix_also_names_who_steered_and_who_answered_an_ask(self, prefixed, steer):
        import tempfile
        columns = MESSAGE_COLUMNS + ["display_kind"]
        reply = dict(BASE_MESSAGES[2], content=("ORCH-TEST: " if prefixed else "") + "Yes",
                     display_kind="steer" if steer else None)
        rows = [BASE_MESSAGES[0], BASE_MESSAGES[1], reply]
        with tempfile.TemporaryDirectory() as tmp:
            db = make_db(Path(tmp) / "a.db", SESSION_COLUMNS, columns, rows)
            config = self.make_config(sources=[{"kind": "hermes", "label": "default", "path": str(db),
                                                "orchestrator_prefixes": [ORCH_PREFIX]}])
            ctx = CollectContext(SINCE, NOW, FIXED_SALT, config.host_label, config.sqlite)
            [session] = hermes.read(config.sources[0], ctx).sessions
        who = Responder.ORCHESTRATOR if prefixed else Responder.HUMAN
        [later] = [e for e in session.events if isinstance(e, Intervention)]
        self.assertEqual((InterventionKind.STEER if steer else InterventionKind.ANSWER, who), (later.kind, later.responder))
        if not steer:
            [ask] = [e for e in session.events if isinstance(e, Ask)]
            self.assertEqual((who, at(20)), (ask.responder, ask.answered_at))

    @given(st.floats(min_value=1.7952e9, max_value=1.7960e9, allow_nan=False))
    def test_epoch_float_timestamps_normalize_to_utc(self, seconds):
        import tempfile
        session = dict(BASE_SESSION, started_at=seconds, ended_at=seconds + 10)
        message = dict(BASE_MESSAGES[0], timestamp=seconds + 1)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "a.db"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE sessions (id, source, started_at, ended_at)")
            conn.execute("CREATE TABLE messages (id, session_id, role, content, timestamp)")
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?)", (session["id"], "cli", seconds, seconds + 10))
            conn.execute("INSERT INTO messages VALUES (?,?,?,?,?)", (1, "p-1", "user", message["content"], seconds + 1))
            conn.commit()
            conn.close()
            self.tmp = Path(tmp)
            s = self.collect(db)
        self.assertEqual(datetime.fromtimestamp(seconds, timezone.utc), s.started_at)
        self.assertEqual(datetime.fromtimestamp(seconds + 10, timezone.utc), s.ended_at)
        self.assertEqual(timezone.utc, s.started_at.tzinfo)


if __name__ == "__main__":
    unittest.main()


class RotationSurfaceTest(unittest.TestCase):
    surfaces = st.sampled_from([None, "", "cli", "tui", "desktop"])

    @given(st.sampled_from(["cli", "local", "telegram"]), surfaces, st.sampled_from(["cli", "local", "telegram"]),
           surfaces)
    def test_the_surface_check_is_symmetric(self, source_a, created_a, source_b, created_b):
        a = {"source": source_a, "created_source": created_a}
        b = {"source": source_b, "created_source": created_b}
        self.assertEqual(hermes._same_surface(a, b), hermes._same_surface(b, a))

    def test_a_parent_without_created_source_still_folds_a_child_that_has_one(self):
        self.assertTrue(hermes._same_surface({"source": "local", "created_source": "cli"},
                                             {"source": "local", "created_source": None}))
        self.assertFalse(hermes._same_surface({"source": "local", "created_source": "cli"},
                                              {"source": "local", "created_source": "tui"}))


class InterruptMarkerTest(unittest.TestCase):
    @given(st.sampled_from(["[Command interrupted]", "[Tool execution cancelled — terminal was abandoned: stop]",
                            "Operation interrupted: user pressed Ctrl-C"]),
           st.sampled_from(["output", "error", "message"]))
    def test_an_interrupt_inside_a_json_tool_result_is_still_an_interrupt(self, marker, field):
        import json
        self.assertTrue(hermes.is_interrupt("tool", marker, {}))
        self.assertTrue(hermes.is_interrupt("tool", json.dumps({field: marker, "exit_code": 130}), {}))

    def test_ordinary_text_mentioning_cancellation_is_not_an_interrupt(self):
        self.assertFalse(hermes.is_interrupt("user", "please explain [Tool execution cancelled messages", {}))
