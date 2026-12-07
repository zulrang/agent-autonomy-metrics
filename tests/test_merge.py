import sqlite3
from datetime import date, timedelta
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from agent_autonomy_metrics.batch import BatchLine, write_batch
from agent_autonomy_metrics.merge import latest_records, merge
from agent_autonomy_metrics.model import (
    Ask,
    AskType,
    Assignment,
    Intervention,
    InterventionKind,
    PermissionOutcome,
    PermissionRequest,
    PrivacyLevel,
    Responder,
    SessionRecord,
    SessionRef,
    SessionRole,
    SourceKind,
    Tokens,
    Turn,
    Waits,
    utc,
)
from agent_autonomy_metrics.sessions import combine, summarize
from tests.helpers import TempDirTestCase, assert_golden, dump_database
from tests.strategies import BASE, session_records
from tests.strategies import events as any_event
from tests.strategies import turns as any_turn

H = "0123456789abcdef"
_ROLES_WITHOUT_PARENT = [SessionRole.ROOT, SessionRole.UNKNOWN]
_ROLES_WITH_PARENT = [SessionRole.DELEGATE, SessionRole.SUBAGENT, SessionRole.UNKNOWN]


def session(native, source=SourceKind.CLAUDE_CODE, *, role=SessionRole.ROOT, parent=None, continues=None,
            provider_ref=None, events=(), turns=(), collected=utc(2026, 11, 2), host="workstation-a", **kw):
    return SessionRecord(
        host_label=host, source=source, source_label=None, native_id=native, collected_at=collected,
        privacy_level=PrivacyLevel.METADATA, salt_epoch="abcd1234", started_at=utc(2026, 11, 1, 9),
        ended_at=utc(2026, 11, 1, 10), repository=kw.get("repository", "example-org/example-repo"),
        branch_hash=kw.get("branch_hash"), role=role, parent=parent, continues=continues,
        provider_ref=provider_ref, segments=1, end_reason=None, errors=0, cost_usd=kw.get("cost_usd"),
        tokens=Tokens(), pr_refs=kw.get("pr_refs", ()), commit_shas=(), gh_posts=(), events=tuple(events),
        turns=tuple(turns), summary=summarize(tuple(events), tuple(turns)))


def ref(native, source=SourceKind.CLAUDE_CODE):
    return SessionRef(source, native)


class LatestWinsTest(TempDirTestCase):
    @given(st.lists(st.tuples(st.integers(0, 3), st.integers(0, 10**6)), min_size=1, max_size=12))
    def test_each_key_keeps_only_its_latest_collected_copy(self, versions):
        lines = []
        for i, (key, seconds) in enumerate(versions):
            record = session(f"s{key}", collected=BASE + timedelta(seconds=seconds), cost_usd=float(i))
            lines.append(BatchLine(Path(f"h/2026-11-0{1 + i % 9}.jsonl"), i + 1, record))
        snapshot = latest_records(lines)
        self.assertEqual(len({k for k, _ in versions}), len(snapshot.sessions))
        for record in snapshot.sessions:
            same = [line.record for line in lines if line.record.native_id == record.native_id]
            self.assertEqual(max(r.collected_at for r in same), record.collected_at)

    def test_newer_copy_replaces_nested_events_whole(self):
        old = session("s1", events=[Assignment(utc(2026, 11, 1, 9), Responder.HUMAN),
                                    Intervention(utc(2026, 11, 1, 9, 5), InterventionKind.STEER, Responder.HUMAN)],
                      collected=utc(2026, 11, 1))
        new = session("s1", events=[Assignment(utc(2026, 11, 1, 9), Responder.HUMAN)], collected=utc(2026, 11, 2))
        write_batch(self.tmp / "out", "workstation-a", date(2026, 11, 2), [new])
        write_batch(self.tmp / "out", "workstation-a", date(2026, 11, 1), [old])
        [merged] = merge(self.tmp / "out", self.tmp / "db.sqlite")
        self.assertEqual(1, len(merged.events))


class CombineTest(TempDirTestCase):
    @settings(max_examples=50)
    @given(st.lists(session_records(host_label="workstation-a"), max_size=8))
    def test_every_tree_root_is_a_session_and_every_session_is_in_one_tree(self, records):
        sessions = combine(records)
        keys = {s.key for s in sessions}
        for s in sessions:
            self.assertIn(s.tree_key, keys)
            root = next(x for x in sessions if x.key == s.tree_key)
            self.assertEqual(root.tree_key, root.key)

    def test_t3_thread_and_claude_transcript_join_into_one_session(self):
        t3_events = [Assignment(utc(2026, 11, 1, 9), Responder.ORCHESTRATOR),
                     Intervention(utc(2026, 11, 1, 9, 30), InterventionKind.STEER, Responder.HUMAN),
                     PermissionRequest(utc(2026, 11, 1, 9, 10), "Bash", PermissionOutcome.APPROVED, Responder.HUMAN,
                                       utc(2026, 11, 1, 9, 11))]
        cc_events = [Assignment(utc(2026, 11, 1, 9), Responder.UNKNOWN),
                     Ask(utc(2026, 11, 1, 9, 20), AskType.PLAIN_TEXT, H, 40, 1, Responder.UNKNOWN, None)]
        thread = session("thread-1", SourceKind.T3_CODE, provider_ref=ref("cc-1"), events=t3_events)
        transcript = session("cc-1", events=cc_events, turns=[Turn(utc(2026, 11, 1, 9), utc(2026, 11, 1, 9, 5), 4)],
                             pr_refs=("example-org/example-repo#7",))
        child = session("cc-2", role=SessionRole.SUBAGENT, parent=ref("cc-1"))
        delegate = session("thread-2", SourceKind.T3_CODE, role=SessionRole.DELEGATE,
                           parent=ref("thread-1", SourceKind.T3_CODE))
        sessions = {s.key: s for s in combine([thread, transcript, child, delegate])}
        self.assertEqual(3, len(sessions))
        joined = sessions["workstation-a/claude_code//cc-1"]
        self.assertEqual((SourceKind.CLAUDE_CODE, SourceKind.T3_CODE), joined.sources)
        self.assertEqual(Responder.ORCHESTRATOR, joined.summary.assignment_responder)
        self.assertEqual({"steer.human": 1}, joined.summary.interventions)
        self.assertEqual({"plain_text.unknown": 1}, joined.summary.asks)
        self.assertEqual(4, joined.summary.tool_calls)
        self.assertTrue(joined.is_orchestrator)
        for key in ("workstation-a/claude_code//cc-2", "workstation-a/t3_code//thread-2"):
            self.assertEqual(joined.key, sessions[key].parent_key)
            self.assertEqual(joined.key, sessions[key].tree_key)

    def test_counts_only_join_keeps_t3_input_counts_and_transcript_turn_counts(self):
        from dataclasses import replace
        t3_events = [Assignment(utc(2026, 11, 1, 9), Responder.HUMAN),
                     Intervention(utc(2026, 11, 1, 9, 30), InterventionKind.STEER, Responder.HUMAN),
                     PermissionRequest(utc(2026, 11, 1, 9, 10), "command", PermissionOutcome.APPROVED,
                                       Responder.HUMAN, None),
                     Ask(utc(2026, 11, 1, 9, 20), AskType.STRUCTURED, H, 5, None, Responder.HUMAN,
                         utc(2026, 11, 1, 9, 21))]
        cc_events = [Assignment(utc(2026, 11, 1, 9), Responder.UNKNOWN),
                     Ask(utc(2026, 11, 1, 9, 25), AskType.PLAIN_TEXT, H, 40, 1, Responder.UNKNOWN, None)]
        cc_turns = [Turn(utc(2026, 11, 1, 9), utc(2026, 11, 1, 9, 5), 4)]
        metadata = combine([session("thread-1", SourceKind.T3_CODE, provider_ref=ref("cc-1"), events=t3_events),
                            session("cc-1", events=cc_events, turns=cc_turns)])[0].summary

        def counts_only(record):
            return replace(record, privacy_level=PrivacyLevel.COUNTS_ONLY, events=(), turns=(), branch_hash=None)

        [joined] = combine([counts_only(session("thread-1", SourceKind.T3_CODE, provider_ref=ref("cc-1"),
                                                events=t3_events)),
                            counts_only(session("cc-1", events=cc_events, turns=cc_turns))])
        self.assertEqual(metadata, joined.summary, "counts-only joins exactly as metadata does")

    @given(st.lists(any_event, max_size=6), st.lists(any_event, max_size=6), st.lists(any_turn(), max_size=3))
    def test_counts_only_join_equals_the_metadata_join_for_any_events(self, t3_events, cc_events, cc_turns):
        from dataclasses import replace

        def pair(counts_only):
            records = [session("thread-1", SourceKind.T3_CODE, provider_ref=ref("cc-1"),
                               events=sorted(t3_events, key=lambda e: e.at)),
                       session("cc-1", events=sorted(cc_events, key=lambda e: e.at), turns=cc_turns)]
            if counts_only:
                records = [replace(r, privacy_level=PrivacyLevel.COUNTS_ONLY, events=(), turns=(),
                                   branch_hash=None) for r in records]
            return combine(records)[0].summary

        metadata, counts = pair(False), pair(True)
        if not (t3_events or cc_events or cc_turns):
            return

        def plain_total(summary):
            return sum(n for k, n in summary.asks.items() if k.startswith("plain_text."))

        # Without events, counts-only can't learn who answered a transcript's plain-text
        # ask from T3 Code's next input, so only its plain-text ask total must agree.
        from dataclasses import replace as swap
        strip = lambda s: swap(s, asks={k: n for k, n in s.asks.items() if not k.startswith("plain_text.")})
        self.assertEqual(strip(metadata), strip(counts))
        self.assertEqual(plain_total(metadata), plain_total(counts))
    def test_join_prefers_the_transcripts_permission_decisions(self):
        t3_perm = PermissionRequest(utc(2026, 11, 1, 9, 10), "command", PermissionOutcome.APPROVED,
                                    Responder.UNKNOWN, utc(2026, 11, 1, 9, 11))
        cc_perm = PermissionRequest(utc(2026, 11, 1, 9, 10), "Bash", PermissionOutcome.APPROVED,
                                    Responder.AUTOMATED, utc(2026, 11, 1, 9, 10))
        thread = session("thread-1", SourceKind.T3_CODE, provider_ref=ref("cc-1"), events=[t3_perm])
        [joined] = combine([thread, session("cc-1", events=[cc_perm])])
        self.assertEqual([cc_perm], [e for e in joined.events if isinstance(e, PermissionRequest)])
        [alone] = combine([thread, session("cc-1")])
        self.assertEqual([t3_perm], [e for e in alone.events if isinstance(e, PermissionRequest)])

    def test_a_plain_text_ask_takes_the_first_t3_input_that_can_resolve_its_stop(self):
        ask = Ask(utc(2026, 11, 1, 9, 10), AskType.PLAIN_TEXT, H, 40, 1, Responder.UNKNOWN, None)

        def joined(*t3_inputs):
            records = [session("thread-1", SourceKind.T3_CODE, provider_ref=ref("cc-1"),
                               events=[Assignment(utc(2026, 11, 1, 9, 10), Responder.ORCHESTRATOR), *t3_inputs]),
                       session("cc-1", events=[ask])]
            [s] = combine(records)
            [a] = [e for e in s.events if isinstance(e, Ask)]
            return a.responder, a.answered_at

        steer = Intervention(utc(2026, 11, 1, 9, 11), InterventionKind.STEER, Responder.ORCHESTRATOR)
        answer = Intervention(utc(2026, 11, 1, 9, 20), InterventionKind.ANSWER, Responder.HUMAN)
        self.assertEqual((Responder.HUMAN, utc(2026, 11, 1, 9, 20)), joined(steer, answer),
                         "a same-time Assignment and a steer resolve no Stop, so the later answer counts")
        interrupt = Intervention(utc(2026, 11, 1, 9, 12), InterventionKind.INTERRUPT, Responder.HUMAN)
        self.assertEqual((Responder.UNKNOWN, None), joined(interrupt, answer),
                         "an interrupt means the agent ran again, so something unrecorded resolved the ask")

    def test_continuation_sits_in_its_parents_tree_as_a_root(self):
        parent = session("h-1", SourceKind.HERMES)
        fork = session("h-2", SourceKind.HERMES, continues=ref("h-1", SourceKind.HERMES))
        sessions = {s.key: s for s in combine([parent, fork])}
        fork_s = sessions["workstation-a/hermes//h-2"]
        self.assertEqual(SessionRole.ROOT, fork_s.role)
        self.assertEqual("workstation-a/hermes//h-1", fork_s.tree_key)
        self.assertFalse(sessions["workstation-a/hermes//h-1"].is_orchestrator)

    @given(st.lists(st.tuples(st.none() | st.integers(0, 7), st.none() | st.integers(0, 7)).flatmap(
        lambda links: st.tuples(st.sampled_from(_ROLES_WITHOUT_PARENT if links[0] is None else _ROLES_WITH_PARENT),
                                st.just(links[0]), st.just(links[1]))), min_size=1, max_size=8))
    def test_a_session_shares_its_tree_with_the_session_it_links_up_to(self, shape):
        """Parent and `continues` links may form any graph, cycles and self-links included.
        Every Session still lands in the same tree as the Session it links up to, and
        each tree's key names a Session that is its own tree's root."""
        n = len(shape)
        link = lambda i: ref(f"s{i % n}") if i is not None else None
        sessions = {s.key: s for s in combine(
            [session(f"s{i}", role=role, parent=link(p), continues=link(c)) for i, (role, p, c) in enumerate(shape)])}
        for s in sessions.values():
            up = s.parent_key or s.continues_key
            if up is not None:
                self.assertEqual(sessions[up].tree_key, s.tree_key)
            self.assertEqual(s.tree_key, sessions[s.tree_key].tree_key)

    def test_a_parent_cycle_is_one_tree_rooted_at_its_smallest_key(self):
        a = session("a", role=SessionRole.SUBAGENT, parent=ref("b"))
        b = session("b", role=SessionRole.SUBAGENT, parent=ref("a"))
        c = session("c", role=SessionRole.SUBAGENT, parent=ref("b"))
        trees = {s.key: s.tree_key for s in combine([a, b, c])}
        self.assertEqual({"workstation-a/claude_code//a"}, set(trees.values()))


class MergeGoldenTest(TempDirTestCase):
    def test_merged_store_matches_golden(self):
        out = self.tmp / "out"
        t3_events = [Assignment(utc(2026, 11, 1, 9), Responder.HUMAN),
                     Ask(utc(2026, 11, 1, 9, 20), AskType.STRUCTURED, H, 55, None, Responder.HUMAN,
                         utc(2026, 11, 1, 9, 25)),
                     Intervention(utc(2026, 11, 1, 9, 25), InterventionKind.ANSWER, Responder.HUMAN)]
        write_batch(out, "workstation-a", date(2026, 11, 2), [
            session("thread-1", SourceKind.T3_CODE, provider_ref=ref("cc-1"), events=t3_events),
            session("cc-1", turns=[Turn(utc(2026, 11, 1, 9), utc(2026, 11, 1, 9, 19), 6, 1200, 300,
                                          Waits(660.0, 480.0))],
                    branch_hash=H, cost_usd=0.42),
        ])
        write_batch(out, "workstation-b", date(2026, 11, 2), [
            session("h-1", SourceKind.HERMES, host="workstation-b",
                    events=[Assignment(utc(2026, 11, 1, 9), Responder.AUTOMATED)]),
        ])
        merge(out, self.tmp / "merged.sqlite")
        assert_golden(self, "merge/basic.json", dump_database(self.tmp / "merged.sqlite"))


class MergedTurnWaitsTest(TempDirTestCase):
    @given(st.lists(any_turn(), max_size=4))
    def test_the_turns_table_holds_each_turns_waits_or_null(self, turns):
        out = self.tmp / "out"
        db_path = self.tmp / "merged.sqlite"
        write_batch(out, "workstation-a", date(2026, 11, 2), [session("cc-1", turns=turns)])
        merge(out, db_path)
        db = sqlite3.connect(str(db_path))
        try:
            rows = db.execute("SELECT inference_seconds, tool_seconds FROM turns ORDER BY seq").fetchall()
        finally:
            db.close()
        self.assertEqual([(None, None) if t.waits is None else (t.waits.inference_seconds, t.waits.tool_seconds)
                          for t in turns], rows)
