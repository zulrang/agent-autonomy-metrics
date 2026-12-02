import json
import unittest

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.model import KNOWN_SCHEMA_VERSIONS, SCHEMA_VERSION
from agent_autonomy_metrics.records import UnknownSchemaVersion, decode, encode
from tests.helpers import FIXTURES
from tests.strategies import records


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
