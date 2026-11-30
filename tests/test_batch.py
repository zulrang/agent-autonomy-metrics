import json
from datetime import date, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from agent_autonomy_metrics.batch import (
    BatchError,
    batch_files,
    batch_path,
    file_sha256,
    prune_batches,
    receipt_body,
    receipt_path,
    read_batch,
    write_batch,
)
from tests.helpers import TempDirTestCase
from tests.strategies import records

DAY = date(2026, 11, 1)


class WriteBatchTest(TempDirTestCase):
    @settings(max_examples=30)
    @given(st.lists(records, max_size=5), st.lists(records, max_size=5))
    def test_a_rerun_keeps_every_key_and_the_new_copy_wins(self, first, second):
        out = self.tmp / "w"
        for path in out.glob("*/*"):
            path.unlink()
        dedupe = lambda rs: list({r.key: r for r in rs}.values())
        first, second = dedupe(first), dedupe(second)
        write_batch(out, "workstation-a", DAY, first)
        path = write_batch(out, "workstation-a", DAY, second)
        written = {line.record.key: line.record for line in read_batch(path)}
        expected = {r.key: r for r in first}
        expected.update({r.key: r for r in second})
        self.assertEqual(expected, written)

    def test_lines_use_lf_and_one_json_object_each(self):
        path = write_batch(self.tmp, "workstation-a", DAY, [])
        self.assertEqual(b"", path.read_bytes())
        self.assertEqual(self.tmp / "workstation-a" / "2026-11-01.jsonl", path)

    @settings(max_examples=10)
    @given(records)
    def test_crlf_batches_still_parse(self, record):
        batch_path(self.tmp, "workstation-a", DAY).unlink(missing_ok=True)
        path = write_batch(self.tmp, "workstation-a", DAY, [record])
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual([record], [line.record for line in read_batch(path)])

    def test_unknown_schema_version_names_host_file_and_version(self):
        path = batch_path(self.tmp, "workstation-b", DAY)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"record": "session", "schema_version": 99}) + "\n", encoding="utf-8")
        with self.assertRaises(BatchError) as caught:
            list(read_batch(path))
        message = str(caught.exception)
        for part in ("workstation-b", "2026-11-01.jsonl", "99", "line 1"):
            self.assertIn(part, message)

    def test_any_damaged_line_is_a_batch_error_naming_file_and_line(self):
        path = batch_path(self.tmp, "workstation-b", DAY)
        path.parent.mkdir(parents=True)
        for damage in (b"[1, 2]", b'{"record": "run", "schema_version": 1, "collected_at": 5}', b"\xff\xfe{",
                       b"not json"):
            path.write_bytes(b"\n" + damage + b"\n")
            with self.subTest(damage=damage), self.assertRaisesRegex(BatchError, "line 2"):
                list(read_batch(path))

    def test_batch_files_lists_only_dated_jsonl(self):
        write_batch(self.tmp, "a", DAY, [])
        write_batch(self.tmp, "b", DAY, [])
        (self.tmp / "a" / "notes.txt").write_text("x", encoding="utf-8")
        (self.tmp / "a" / "2026-13-01.jsonl").write_text("", encoding="utf-8")
        self.assertEqual([self.tmp / "a" / "2026-11-01.jsonl", self.tmp / "b" / "2026-11-01.jsonl"],
                         batch_files(self.tmp))


def make_batch(host_dir, age, body="{}"):
    path = host_dir / f"{(DAY - timedelta(days=age)).isoformat()}.jsonl"
    path.write_text(body + "\n", encoding="utf-8")
    return path


def receipt_for(path, sha=None):
    receipt = receipt_path(path)
    receipt.parent.mkdir(exist_ok=True)
    receipt.write_text(receipt_body(sha or file_sha256(path), "2026-11-01T00:00:00.000Z"), encoding="utf-8")


class PruneTest(TempDirTestCase):
    """ADR-0040: deletion needs a matching central pull receipt; age alone never deletes."""

    def setUp(self):
        super().setUp()
        self.host = self.tmp / "workstation-a"
        self.host.mkdir()

    def prune(self):
        return prune_batches(self.tmp, "workstation-a", DAY)

    def test_old_batch_without_receipt_survives_and_is_reported(self):
        path = make_batch(self.host, 40)
        result = self.prune()
        self.assertTrue(path.exists())
        self.assertEqual((path,), result.unreceipted_overdue)
        self.assertEqual(DAY - timedelta(days=40), result.stale_since)

    def test_old_receipted_batch_is_pruned_with_its_receipt(self):
        path = make_batch(self.host, 15)
        receipt_for(path)
        self.assertEqual((path,), self.prune().confirmed)
        self.assertFalse(path.exists())
        self.assertFalse(receipt_path(path).exists())

    def test_young_receipted_batch_survives(self):
        path = make_batch(self.host, 14)
        receipt_for(path)
        result = self.prune()
        self.assertTrue(path.exists())
        self.assertEqual((), result.confirmed + result.unreceipted_overdue)

    def test_receipt_with_a_mismatched_checksum_prunes_nothing(self):
        path = make_batch(self.host, 30)
        receipt_for(path, sha="0" * 64)
        result = self.prune()
        self.assertTrue(path.exists())
        self.assertEqual((path,), result.unreceipted_overdue)

    def test_batch_rewritten_after_the_pull_is_kept(self):
        path = make_batch(self.host, 30)
        receipt_for(path)
        path.write_text("{}\n{}\n", encoding="utf-8")
        self.assertTrue(self.prune().unreceipted_overdue)
        self.assertTrue(path.exists())

    def test_garbage_receipt_counts_as_no_receipt(self):
        path = make_batch(self.host, 30)
        receipt_path(path).parent.mkdir()
        receipt_path(path).write_text("not json", encoding="utf-8")
        self.prune()
        self.assertTrue(path.exists())

    @given(st.dictionaries(st.integers(0, 60), st.sampled_from(["none", "match", "mismatch"]), max_size=15))
    def test_pruning_never_removes_an_unreceipted_batch(self, batches):
        for path in list(self.host.rglob("*")):
            if path.is_file():
                path.unlink()
        paths = {}
        for age, receipt in batches.items():
            paths[age] = make_batch(self.host, age, body=f'{{"age": {age}}}')
            if receipt != "none":
                receipt_for(paths[age], None if receipt == "match" else "f" * 64)
        result = self.prune()
        for age, receipt in batches.items():
            removable = receipt == "match" and age > 14
            self.assertEqual(not removable, paths[age].exists(), (age, receipt))
        self.assertEqual({a for a, r in batches.items() if r != "match" and a > 14},
                         {(DAY - date.fromisoformat(p.stem)).days for p in result.unreceipted_overdue})
