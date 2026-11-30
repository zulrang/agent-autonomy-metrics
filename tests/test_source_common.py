import gc
import math
import sqlite3
import unittest
import warnings
from datetime import datetime, timezone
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
