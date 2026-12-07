import gc
import math
import sqlite3
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.config import SqliteOptions
from agent_autonomy_metrics.sources import common
from tests.helpers import TempDirTestCase


class ToUtcTest(unittest.TestCase):
    @given(st.one_of(st.floats(allow_nan=True, allow_infinity=True), st.integers(),
                     st.from_regex(r"\A-?\d{1,30}(\.\d{1,5})?\Z")))
    def test_any_number_gives_a_utc_time_or_none_never_an_error(self, value):
        result = common.to_utc(value)
        if result is not None:
            self.assertEqual(timezone.utc, result.tzinfo)

    def test_out_of_range_values_are_missing(self):
        for value in (float("nan"), float("inf"), 10 ** 30, -10 ** 30, "99999999999999999999999"):
            self.assertIsNone(common.to_utc(value))

    @given(st.integers(0, 4_000_000_000))
    def test_epoch_seconds_and_milliseconds_agree(self, seconds):
        self.assertEqual(common.to_utc(seconds), common.to_utc(str(seconds)))


class OpenReadonlyTest(TempDirTestCase):
    def test_a_connection_whose_first_read_fails_is_closed_before_the_fallback(self):
        db = self.tmp / "state.db"
        sqlite3.connect(str(db)).close()
        opened = []
        real_connect = sqlite3.connect

        class Probe:
            def __init__(self, conn):
                self.conn, self.closed = conn, False

            def execute(self, *args):
                raise sqlite3.OperationalError("unable to open database file")

            def close(self):
                self.closed = True
                self.conn.close()

        def connect(target, *args, **kwargs):
            conn = real_connect(target, *args, **kwargs)
            if kwargs.get("uri") and not opened:
                opened.append(Probe(conn))
                return opened[0]
            return conn

        with mock.patch.object(common.sqlite3, "connect", connect):
            with common.open_sqlite_readonly(db, SqliteOptions(copy_fallback=True)) as conn:
                conn.execute("SELECT 1").fetchall()
        self.assertTrue(opened[0].closed)


T0 = datetime(2026, 11, 20, 9, tzinfo=timezone.utc)


def _at(ms):
    return T0 + timedelta(milliseconds=ms)


@st.composite
def clock_runs(draw, with_abandon=True, all_timed=False, all_returned=False):
    """A valid run of WaitClock operations: times never go back, only issued calls return."""
    ops, open_calls, now, next_id = [], [], 0, 0
    for _ in range(draw(st.integers(0, 25))):
        now += draw(st.integers(0, 5000))
        choices = ["output", "issue"] + (["return"] if open_calls else []) + (
            ["abandon"] if with_abandon and open_calls else [])
        kind = draw(st.sampled_from(choices))
        timed = True if all_timed else draw(st.booleans())
        if kind == "issue":
            open_calls.append(f"c{next_id}")
            ops.append(("issue", now, f"c{next_id}", timed))
            next_id += 1
        elif kind == "return":
            call = open_calls.pop(draw(st.integers(0, len(open_calls) - 1)))
            ops.append(("return", now, call, timed))
        elif kind == "abandon":
            open_calls.clear()
            ops.append(("abandon", now, None, True))
        else:
            ops.append(("output", now, None, True))
    if all_returned:
        for call in open_calls:
            now += draw(st.integers(0, 5000))
            ops.append(("return", now, call, True))
    return ops


def drive(clock, ops, flip=lambda ms: ms):
    for kind, ms, call, timed in ops:
        when = _at(flip(ms))
        if kind == "output":
            clock.output(when)
        elif kind == "issue":
            clock.call_issued(when, call, timed)
        elif kind == "return":
            clock.call_returned(when, call, timed)
        else:
            clock.abandon(when)
    return clock


def run_clock(ops):
    return drive(common.WaitClock(_at(0)), ops)


def call_spans(ops):
    issued, spans = {}, []
    for kind, ms, call, _ in ops:
        if kind == "issue":
            issued[call] = ms
        elif kind == "return":
            spans.append((issued[call], ms))
    return spans


def union_seconds(spans):
    """Length of the union of (start, end) millisecond spans."""
    total, reach = 0, None
    for start, end in sorted(spans):
        if reach is None or start > reach:
            total += end - start
        elif end > reach:
            total += end - reach
        reach = end if reach is None else max(reach, end)
    return total / 1000


class WaitClockTest(unittest.TestCase):
    """ADR-0046: waits split a turn's wall-clock time and never exceed it."""

    @given(clock_runs())
    def test_waits_never_exceed_the_turn(self, ops):
        waits = run_clock(ops).waits()
        elapsed = (ops[-1][1] if ops else 0) / 1000
        self.assertGreaterEqual(waits.inference_seconds, 0)
        self.assertGreaterEqual(waits.tool_seconds, 0)
        self.assertLessEqual(waits.inference_seconds + waits.tool_seconds, elapsed + 1e-9)

    @given(clock_runs())
    def test_tool_wait_is_at_most_the_union_of_call_spans(self, ops):
        self.assertLessEqual(run_clock(ops).waits().tool_seconds, union_seconds(call_spans(ops)) + 1e-9)

    @given(clock_runs(with_abandon=False, all_timed=True, all_returned=True))
    def test_fully_returned_timed_calls_count_their_union_once(self, ops):
        self.assertAlmostEqual(union_seconds(call_spans(ops)), run_clock(ops).waits().tool_seconds, places=6)

    @given(clock_runs(with_abandon=False, all_returned=True).map(
        lambda ops: [(k, ms, c, False if k in ("issue", "return") else t) for k, ms, c, t in ops]))
    def test_excluded_calls_add_no_tool_wait(self, ops):
        self.assertEqual(0, run_clock(ops).waits().tool_seconds)

    @given(st.lists(st.integers(0, 5000), max_size=20))
    def test_a_turn_with_no_calls_waits_on_inference_until_its_last_output(self, gaps):
        clock, now = common.WaitClock(_at(0)), 0
        for gap in gaps:
            now += gap
            clock.output(_at(now))
        waits = clock.waits()
        self.assertEqual(0, waits.tool_seconds)
        self.assertAlmostEqual(now / 1000, waits.inference_seconds, places=6)

    @given(clock_runs(), st.integers(0, 130000))
    def test_clipping_at_the_turn_end_keeps_waits_inside_it(self, ops, end_ms):
        waits = run_clock(ops).waits(until=_at(end_ms))
        self.assertLessEqual(waits.inference_seconds + waits.tool_seconds, end_ms / 1000 + 1e-9)

    @given(clock_runs())
    def test_times_before_the_turn_start_never_make_a_negative_wait(self, ops):
        waits = drive(common.WaitClock(_at(10_000)), ops, flip=lambda ms: 10_000 - ms).waits()
        self.assertEqual((0, 0), (waits.inference_seconds, waits.tool_seconds))

    @given(clock_runs(with_abandon=False), st.integers(1, 5000), st.lists(st.integers(0, 5000), max_size=6))
    def test_output_nobody_asked_for_after_a_final_reply_adds_nothing(self, ops, idle, later):
        clock = run_clock(ops)
        for call in list(clock._open):
            clock.call_returned(clock._last, call)
        now = clock._last
        clock.output(now, "m", final=True)
        before = clock.waits()
        for gap in later:
            now += timedelta(milliseconds=idle + gap)
            clock.output(now, "other")
        self.assertEqual(before, clock.waits())

    @given(st.integers(0, 5000), st.lists(st.integers(0, 5000), min_size=1, max_size=6))
    def test_later_lines_of_the_reply_that_just_ended_still_count(self, first, gaps):
        clock = common.WaitClock(_at(0))
        clock.output(_at(first), "m", final=True)
        now = first
        for gap in gaps:
            now += gap
            clock.output(_at(now), "m", final=True)
        self.assertAlmostEqual(now / 1000, clock.waits().inference_seconds, places=6)

    @given(st.integers(0, 5000), st.integers(1, 5000), st.integers(0, 5000))
    def test_an_input_after_a_final_reply_starts_inference_from_the_input(self, first, idle, reply):
        clock = common.WaitClock(_at(0))
        clock.output(_at(first), "m", final=True)
        clock.input(_at(first + idle))
        clock.output(_at(first + idle + reply), "n", final=True)
        self.assertAlmostEqual((first + reply) / 1000, clock.waits().inference_seconds, places=6)

    @given(st.integers(0, 5000), st.integers(1, 5000), st.integers(0, 5000), st.integers(0, 5000))
    def test_a_tool_result_after_a_final_reply_asks_for_inference_again(self, first, idle, run, reply):
        clock = common.WaitClock(_at(0))
        clock.output(_at(first), "m", final=True)
        clock.call_issued(_at(first + idle), "c")       # no inference: nobody asked for this call
        clock.call_returned(_at(first + idle + run), "c")
        clock.output(_at(first + idle + run + reply), "n")
        waits = clock.waits()
        self.assertAlmostEqual((first + reply) / 1000, waits.inference_seconds, places=6)
        self.assertAlmostEqual(run / 1000, waits.tool_seconds, places=6)

    def test_overlapping_calls_count_once_and_a_gap_between_batches_is_inference(self):
        clock = common.WaitClock(_at(0))
        clock.call_issued(_at(1000), "a")      # 1s inference
        clock.call_issued(_at(2000), "b")
        clock.call_returned(_at(4000), "a")
        clock.call_returned(_at(5000), "b")    # one batch, 1s to 5s
        clock.output(_at(7000))                # 2s inference
        waits = clock.waits()
        self.assertEqual((3.0, 4.0), (waits.inference_seconds, waits.tool_seconds))

    @given(st.lists(st.tuples(st.sampled_from(["output", "issue", "return"]), st.integers(0, 3_000_000)),
                    max_size=20))
    def test_waits_still_fit_the_turn_after_its_times_are_cut_to_the_millisecond(self, steps):
        """Records keep times to the millisecond, but sources read microseconds (Hermes)."""
        from agent_autonomy_metrics.model import Turn, format_time, parse_time
        clock, now, open_calls = common.WaitClock(_at(0)), 0, []
        for kind, gap in steps:
            now += gap
            when = T0 + timedelta(microseconds=now)
            if kind == "issue":
                open_calls.append(f"c{len(open_calls)}")
                clock.call_issued(when, open_calls[-1])
            elif kind == "return" and open_calls:
                clock.call_returned(when, open_calls.pop())
            else:
                clock.output(when)
        end = T0 + timedelta(microseconds=now)
        Turn(parse_time(format_time(T0)), parse_time(format_time(end)), 0, waits=clock.waits(until=end))

    def test_an_unfinished_batch_at_the_end_of_the_turn_adds_nothing(self):
        clock = common.WaitClock(_at(0))
        clock.call_issued(_at(1000), "a")
        waits = clock.waits()
        self.assertEqual((1.0, 0.0), (waits.inference_seconds, waits.tool_seconds))
