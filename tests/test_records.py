import json
import unittest

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.records import UnknownSchemaVersion, decode, encode
from tests.strategies import records


class RecordCodecTest(unittest.TestCase):
    @given(records)
    def test_every_record_survives_a_batch_line_round_trip(self, record):
        line = json.dumps(encode(record), sort_keys=True)
        self.assertEqual(record, decode(json.loads(line)))

    @given(records)
    def test_every_record_carries_its_schema_version(self, record):
        self.assertEqual(1, encode(record)["schema_version"])

    @given(records, st.integers().filter(lambda v: v != 1))
    def test_an_unknown_schema_version_is_refused_not_misread(self, record, version):
        data = encode(record)
        data["schema_version"] = version
        with self.assertRaises(UnknownSchemaVersion):
            decode(data)
