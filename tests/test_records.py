import json
import unittest
from dataclasses import replace
from datetime import timedelta

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.model import KNOWN_SCHEMA_VERSIONS, SCHEMA_VERSION, Turn, Waits
from agent_autonomy_metrics.records import UnknownSchemaVersion, decode, encode
from tests.helpers import FIXTURES
from tests.strategies import BASE, records


class RecordCodecTest(unittest.TestCase):
    @given(records)
    def test_every_record_survives_a_batch_line_round_trip(self, record):
        line = json.dumps(encode(record), sort_keys=True)
        self.assertEqual(record, decode(json.loads(line)))

    @given(records)
    def test_every_record_carries_its_schema_version(self, record):
        self.assertEqual(SCHEMA_VERSION, encode(record)["schema_version"])

    @given(records, st.integers().filter(lambda v: v not in KNOWN_SCHEMA_VERSIONS))
    def test_an_unknown_schema_version_is_refused_not_misread(self, record, version):
        data = encode(record)
        data["schema_version"] = version
        with self.assertRaises(UnknownSchemaVersion):
            decode(data)


class SchemaVersionOneTest(unittest.TestCase):
    """ADR-0038, ADR-0044: version 1 lines written before the bump still decode, and unchanged."""

    lines = json.loads((FIXTURES / "records" / "schema-v1-t3-code.json").read_text(encoding="utf-8"))

    def test_version_1_records_decode_and_encode_back_unchanged(self):
        self.assertTrue(self.lines)
        for line in self.lines:
            self.assertEqual(1, line["schema_version"])
            self.assertEqual(line, encode(decode(line)))

    @given(st.sampled_from(range(len(lines))))
    def test_version_1_never_carries_an_ask_without_a_text_hash(self, index):
        line = json.loads(json.dumps(self.lines[index]))
        asks = [e for e in line["events"] if e["kind"] == "ask" and e["ask_type"] == "structured"]
        if not asks:
            return
        asks[0].update(text_hash=None, length=0)
        with self.assertRaisesRegex(ValueError, "schema_version 1"):
            decode(line)
        line["schema_version"] = 2
        self.assertTrue(any(getattr(e, "text_hash", "") is None for e in decode(line).events))


class TurnWaitsTest(unittest.TestCase):
    """ADR-0046: a turn's waits are non-negative and fit inside the turn."""

    @given(st.integers(0, 3600), st.floats(0, 1, allow_nan=False), st.floats(0, 1, allow_nan=False))
    def test_waits_that_sum_to_at_most_the_turn_length_are_accepted(self, seconds, inference_share, tool_share):
        inference = seconds * inference_share * (1 - tool_share)
        tool = seconds * tool_share
        turn = Turn(BASE, BASE + timedelta(seconds=seconds), 0, waits=Waits(inference, tool))
        self.assertLessEqual(turn.waits.inference_seconds + turn.waits.tool_seconds, seconds + 1e-6)

    @given(st.integers(0, 3600), st.floats(1, 100, allow_nan=False))
    def test_waits_longer_than_the_turn_are_refused(self, seconds, excess):
        with self.assertRaises(ValueError):
            Turn(BASE, BASE + timedelta(seconds=seconds), 0, waits=Waits(seconds + excess, 0))

    @given(st.floats(allow_nan=True, allow_infinity=True).filter(lambda v: not (v >= 0 and v != float("inf"))))
    def test_a_negative_or_non_finite_wait_is_refused(self, value):
        for waits in ((value, 0), (0, value)):
            with self.assertRaises(ValueError):
                Waits(*waits)


class SchemaVersionThreeTest(unittest.TestCase):
    """ADR-0038, ADR-0046: version 3 lines decode and encode back unchanged, and older lines never gain waits."""

    lines = json.loads((FIXTURES / "records" / "schema-v3-claude-code-and-cursor.json").read_text(encoding="utf-8"))
    turns = [(i, j) for i, line in enumerate(lines) for j in range(len(line["turns"]))]

    def test_version_3_records_decode_and_encode_back_unchanged(self):
        for line in self.lines:
            self.assertEqual(3, line["schema_version"])
            self.assertEqual(line, encode(decode(line)))

    def test_the_fixture_holds_timed_and_untimed_turns(self):
        waits = {t["inference_seconds"] is None for line in self.lines for t in line["turns"]}
        self.assertEqual({True, False}, waits)

    @given(st.sampled_from(range(len(lines))), st.sampled_from([1, 2]))
    def test_a_line_older_than_version_3_decodes_without_waits(self, index, version):
        line = json.loads(json.dumps(self.lines[index]))
        for t in line["turns"]:
            del t["inference_seconds"], t["tool_seconds"]
        line["schema_version"] = version
        record = decode(line)
        self.assertTrue(all(t.waits is None for t in record.turns))
        self.assertEqual(line, encode(record))

    @given(st.sampled_from(turns), st.booleans())
    def test_a_version_3_turn_with_exactly_one_wait_is_invalid(self, picked, drop_inference):
        i, j = picked
        line = json.loads(json.dumps(self.lines[i]))
        turn = line["turns"][j]
        turn["inference_seconds" if drop_inference else "tool_seconds"] = None
        turn["tool_seconds" if drop_inference else "inference_seconds"] = 0.0
        with self.assertRaisesRegex(ValueError, "both waits or neither"):
            decode(line)

    def test_a_record_older_than_version_3_cannot_carry_waits(self):
        record = decode(self.lines[0])
        self.assertTrue(any(t.waits is not None for t in record.turns))
        with self.assertRaisesRegex(ValueError, "turn waits"):
            replace(record, schema_version=2)
