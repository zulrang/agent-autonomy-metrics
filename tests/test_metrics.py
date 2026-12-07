import unittest
from datetime import date, datetime, timedelta, timezone

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.metrics import EventRow, TurnRow, median, p90, runs_and_waits

T0 = datetime(2026, 11, 20, 9, tzinfo=timezone.utc)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def ev(minutes, kind, subkind=None, responder="human", resolved=None):
    return EventRow("t", at(minutes), kind, subkind, responder, None, None if resolved is None else at(resolved))


def turn(start, end, tools=1):
    return TurnRow("t", at(start), at(end), tools)


class AutonomousRunTest(unittest.TestCase):
    """ADR-0024: runs end only at Stops a human resolved."""

    def test_orchestrator_and_rule_resolved_stops_do_not_end_a_run(self):
        events = [ev(0, "assignment"),
                  ev(10, "intervention", "answer", responder="orchestrator"),
                  ev(12, "permission_request", "approved", responder="automated", resolved=12),
                  ev(30, "intervention", "follow_up")]
        turns = [turn(0, 8, 3), turn(10, 20, 2), turn(30, 35)]
        runs, waits = runs_and_waits("t", events, turns)
        self.assertEqual([(at(0), at(20)), (at(30), at(35))], [(r.started_at, r.ended_at) for r in runs])
        self.assertEqual(18 * 60, runs[0].active_seconds)
        self.assertEqual((2, 5), (runs[0].turns, runs[0].tool_calls))
        self.assertEqual([600.0], [w.seconds for w in waits])

    def test_steer_does_not_end_a_run_and_interrupt_has_no_latency(self):
        events = [ev(0, "assignment"), ev(3, "intervention", "steer"), ev(6, "intervention", "interrupt"),
                  ev(9, "intervention", "follow_up")]
        runs, waits = runs_and_waits("t", events, [turn(0, 6), turn(9, 12)])
        self.assertEqual([(at(0), at(6)), (at(9), at(12))], [(r.started_at, r.ended_at) for r in runs],
                         "an interrupt ends the run without adding an empty one")
        self.assertEqual([180.0], [w.seconds for w in waits], "the wait after the interrupt is the human's")

    def test_a_human_steer_starts_a_run_when_none_is_open(self):
        events = [ev(0, "assignment", responder="orchestrator"), ev(5, "intervention", "steer")]
        runs, waits = runs_and_waits("t", events, [turn(0, 10)])
        self.assertEqual([(at(5), at(10))], [(r.started_at, r.ended_at) for r in runs])
        self.assertEqual([], waits, "a steer resolves no Stop, so it adds no wait")
        events = [ev(0, "assignment"), ev(3, "intervention", "interrupt"), ev(4, "intervention", "steer")]
        runs, _ = runs_and_waits("t", events, [turn(0, 3), turn(4, 9)])
        self.assertEqual([(at(0), at(3)), (at(4), at(9))], [(r.started_at, r.ended_at) for r in runs])

    def test_zero_length_turns_still_belong_to_runs(self):
        events = [ev(0, "assignment"), ev(10, "intervention", "follow_up")]
        runs, waits = runs_and_waits("t", events, [turn(0, 0, 1), turn(5, 5, 2), turn(10, 10, 3)])
        self.assertEqual([(at(0), at(5), 2, 3), (at(10), at(10), 1, 3)],
                         [(r.started_at, r.ended_at, r.turns, r.tool_calls) for r in runs])
        self.assertEqual([300.0], [w.seconds for w in waits])

    def test_a_stop_is_never_anchored_before_the_run_it_ends(self):
        events = [ev(0, "assignment"), ev(10, "intervention", "follow_up"), ev(20, "intervention", "follow_up")]
        _, waits = runs_and_waits("t", events, [turn(0, 5)])
        self.assertEqual([300.0, 600.0], [w.seconds for w in waits],
                         "the agent yielded at once after the follow-up at 10, so the second wait starts at 10")

    def test_input_typed_while_a_permission_prompt_is_open_never_rewinds_the_run(self):
        events = [ev(0, "assignment"), ev(5, "permission_request", "approved", resolved=8),
                  ev(6, "intervention", "follow_up")]
        runs, waits = runs_and_waits("t", events, [turn(0, 5), turn(8, 12)])
        starts = [r.started_at for r in runs]
        self.assertEqual(sorted(starts), starts)
        for earlier, later in zip(runs, runs[1:]):
            self.assertLessEqual(earlier.ended_at, later.started_at)
        self.assertTrue(all(w.resolved_at >= w.stopped_at for w in waits))
        self.assertEqual(at(8), runs[-1].started_at, "work resumes when the permission is decided")

    def test_the_wait_after_an_interrupt_starts_at_the_interrupt(self):
        events = [ev(0, "assignment"), ev(8, "intervention", "interrupt"), ev(20, "intervention", "follow_up")]
        runs, waits = runs_and_waits("t", events, [turn(0, 5), turn(20, 25)])
        self.assertEqual([(at(0), at(8)), (at(20), at(25))], [(r.started_at, r.ended_at) for r in runs])
        self.assertEqual([(at(8), at(20))], [(w.stopped_at, w.resolved_at) for w in waits])

    def test_a_turn_split_by_a_mid_turn_stop_counts_once(self):
        events = [ev(0, "assignment"), ev(5, "permission_request", "approved", resolved=5)]
        runs, _ = runs_and_waits("t", events, [turn(0, 10, 4)])
        self.assertEqual([(1, 4), (0, 0)], [(r.turns, r.tool_calls) for r in runs])
        self.assertEqual([300.0, 300.0], [r.active_seconds for r in runs], "active time is still split")

    def test_a_human_permission_decision_is_a_stop_a_human_resolved(self):
        events = [ev(0, "assignment"), ev(5, "permission_request", "approved", resolved=7)]
        runs, waits = runs_and_waits("t", events, [turn(0, 10)])
        self.assertEqual([at(5), at(10)], [r.ended_at for r in runs])
        self.assertEqual([120.0], [w.seconds for w in waits])

    def test_a_tree_an_orchestrator_assigned_has_no_run_until_a_human_steps_in(self):
        events = [ev(0, "assignment", responder="orchestrator"), ev(20, "intervention", "follow_up")]
        runs, waits = runs_and_waits("t", events, [turn(0, 10), turn(20, 25)])
        self.assertEqual([(at(20), at(25))], [(r.started_at, r.ended_at) for r in runs])
        self.assertEqual([600.0], [w.seconds for w in waits])

    def test_a_resumed_conversation_starts_a_new_run_after_a_wait(self):
        events = [ev(0, "assignment"), ev(1440, "assignment")]
        runs, waits = runs_and_waits("t", events, [turn(0, 1), turn(1440, 1441)])
        self.assertEqual([(at(0), at(1)), (at(1440), at(1441))], [(r.started_at, r.ended_at) for r in runs])
        self.assertEqual([1439 * 60.0], [w.seconds for w in waits])

    @given(st.lists(st.tuples(st.integers(0, 500), st.sampled_from(
        ["answer", "follow_up", "interrupt", "steer", "perm"]), st.sampled_from(["human", "orchestrator"]),
        st.integers(0, 60)), max_size=12), st.lists(st.tuples(st.integers(0, 500), st.integers(0, 30)), max_size=12))
    def test_runs_and_waits_never_overlap_and_active_time_fits_in_wall_time(self, raw_events, raw_turns):
        events = [ev(0, "assignment")]
        for minute, kind, responder, decision_delay in sorted(raw_events):
            if kind == "perm":
                events.append(ev(minute, "permission_request", "approved", responder=responder,
                                 resolved=minute + decision_delay))
            else:
                events.append(ev(minute, "intervention", kind, responder=responder))
        turns = [turn(s, s + d) for s, d in sorted(raw_turns)]
        runs, waits = runs_and_waits("t", events, turns)
        for r in runs:
            self.assertLessEqual(r.started_at, r.ended_at)
            self.assertTrue(r.ended_at > r.started_at or r.turns, "no empty runs")
            self.assertLessEqual(r.active_seconds, (r.ended_at - r.started_at).total_seconds() * max(1, len(turns)))
        self.assertLessEqual(sum(r.turns for r in runs), len(turns), "each turn counts in one run only")
        self.assertLessEqual(sum(r.tool_calls for r in runs), sum(t.tool_calls for t in turns))
        spans = sorted((r.started_at, r.ended_at) for r in runs)
        for (a_start, a_end), (b_start, _) in zip(spans, spans[1:]):
            self.assertLessEqual(a_end, b_start)
        self.assertTrue(all(w.seconds >= 0 for w in waits))
        for w in waits:
            for r in runs:
                overlap = min(w.resolved_at, r.ended_at) - max(w.stopped_at, r.started_at)
                self.assertLessEqual(overlap.total_seconds(), 0, "time inside a run is never also a human wait")


class PercentileTest(unittest.TestCase):
    @given(st.lists(st.floats(-1e6, 1e6, allow_nan=False), min_size=1))
    def test_median_and_p90_are_observed_order_statistics_in_range(self, values):
        self.assertTrue(min(values) <= median(values) <= max(values))
        self.assertIn(p90(values), values)
        self.assertLessEqual(sum(v <= p90(values) for v in values) / len(values), 1.0)
        self.assertGreaterEqual(sum(v <= p90(values) for v in values) / len(values), 0.9)

    def test_empty(self):
        self.assertIsNone(median([]))
        self.assertIsNone(p90([]))


class RecurringDecisionTest(unittest.TestCase):
    def store(self, repos):
        from agent_autonomy_metrics.metrics import SessionRow, Store, Tree
        trees, sessions, events = {}, [], []
        for i, repo in enumerate(repos):
            key = f"t{i}"
            trees[key] = Tree(key, "h", "claude_code", repo, at(i), "human", False)
            sessions.append(SessionRow(key, key, at(i), "e1", repo, 0, None, None, 0))
            events.append(EventRow(key, at(i), "ask", "plain_text", "human", "0123456789abcdef", None))
        events.append(EventRow("t0", at(9), "ask", "plain_text", "human", "0123456789abcdef", None))
        return Store(trees, tuple(sessions), (), tuple(events), (), (), (), ())

    def window(self):
        from agent_autonomy_metrics.metrics import Window
        return Window(date(2026, 11, 1), date(2026, 11, 30))

    def test_matches_need_the_same_known_repository(self):
        from agent_autonomy_metrics.metrics import recurring_decisions
        found, repeats = recurring_decisions(self.store(["unknown", "unknown", "example-org/a"]), self.window())
        self.assertEqual([], found)
        self.assertEqual(1, repeats, "repeat asks within a tree still count without a repository")
        found, _ = recurring_decisions(self.store(["example-org/a", "example-org/a", "example-org/b"]), self.window())
        self.assertEqual([("example-org/a", 2, 3)], [(d.repository, d.trees, d.asks) for d in found])


class InferenceAndToolWaitsTest(unittest.TestCase):
    """ADR-0046, docs/metrics.md item 12."""

    HOSTS = ("host-a", "host-b")
    WINDOW = (date(2026, 11, 1), date(2026, 11, 30))

    def store_of(self, turns):
        """One tree per host; `turns` is (host index, inference, tool) with None for an untimed turn."""
        from agent_autonomy_metrics.metrics import Store, Tree
        trees = {f"t{i}": Tree(f"t{i}", host, "claude_code", "example-org/a", at(0), "human", False)
                 for i, host in enumerate(self.HOSTS)}
        rows = [TurnRow(f"t{host}", at(i), at(i + 10), 1, inference, tool)
                for i, (host, inference, tool) in enumerate(turns)]
        return Store(trees, (), (), (), tuple(rows), (), (), ())

    def values(self, store, dimension="all", group="all"):
        from agent_autonomy_metrics.metrics import Window, inference_and_tool_waits
        rows = inference_and_tool_waits(store, Window(*self.WINDOW))
        return {r.measure: r.value for r in rows if (r.dimension, r.group) == (dimension, group)}

    seconds = st.integers(0, 5000).map(lambda s: s / 10)
    timed = st.tuples(st.integers(0, 1), seconds, seconds)
    untimed = st.tuples(st.integers(0, 1), st.none(), st.none())

    @given(st.lists(timed | untimed, max_size=12))
    def test_the_share_is_the_ratio_of_the_timed_sums_and_untimed_turns_only_count_as_turns(self, turns):
        got = self.values(self.store_of(turns))
        if not turns:
            self.assertEqual({}, got)
            return
        measured = [(i, t) for _, i, t in turns if i is not None]
        inference, tool = sum(i for i, _ in measured), sum(t for _, t in measured)
        self.assertEqual((len(turns), len(measured)), (got["turns"], got["timed_turns"]))
        self.assertAlmostEqual(inference, got["inference_seconds"], places=6)
        self.assertAlmostEqual(tool, got["tool_seconds"], places=6)
        if inference + tool == 0:
            self.assertIsNone(got["inference_share"])
        else:
            self.assertAlmostEqual(inference / (inference + tool), got["inference_share"], places=9)

    @given(st.lists(timed | untimed, min_size=1, max_size=12))
    def test_each_host_split_adds_up_to_the_overall_row(self, turns):
        store = self.store_of(turns)
        overall = self.values(store)
        per_host = [self.values(store, "host", host) for host in self.HOSTS]
        for measure in ("turns", "timed_turns", "inference_seconds", "tool_seconds"):
            self.assertAlmostEqual(overall[measure], sum(h.get(measure, 0.0) for h in per_host), places=6)

    def test_turns_outside_the_window_are_left_out(self):
        from dataclasses import replace
        store = self.store_of([(0, 1.0, 1.0)])
        late = TurnRow("t0", at(0) + timedelta(days=60), at(0) + timedelta(days=60), 0, 5.0, 5.0)
        both = replace(store, turns=store.turns + (late,))
        self.assertEqual(1.0, self.values(both)["turns"])
