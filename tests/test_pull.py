import shutil
from datetime import date, datetime, timezone
from pathlib import Path

from agent_autonomy_metrics.batch import batch_path, prune_batches, receipt_path, write_batch
from agent_autonomy_metrics.model import RunRecord
from agent_autonomy_metrics.pull import pull_all, remote_path, scp_pull_command
from tests.helpers import TempDirTestCase

NOW = datetime(2026, 11, 29, 4, tzinfo=timezone.utc)
OLD = date(2026, 11, 1)


class FakeScp:
    """Plays a remote host whose login home is `home`: copies like `scp -r`."""

    def __init__(self, home: Path, fail_upload: bool = False):
        self.home = home
        self.fail_upload = fail_upload
        self.calls = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        assert argv[:3] == ["scp", "-B", "-q"] and "-r" in argv
        src, dst = argv[-2], argv[-1]
        if ":" in src and not Path(src).exists():
            remote = self.home / src.split(":", 1)[1]
            if not remote.is_dir():
                return 1
            shutil.copytree(str(remote), str(Path(dst) / remote.name))
            return 0
        if self.fail_upload:
            return 1
        remote = self.home / dst.split(":", 1)[1]
        shutil.copytree(src, str(remote / Path(src).name), dirs_exist_ok=True)
        return 0


class PullTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.remote_home = self.tmp / "remote-home"
        self.member_out = self.remote_home / "agent-autonomy-metrics" / "out"
        self.central = self.make_config(
            host_label="central-a", destination_dir=str(self.tmp / "central-out"),
            pull=[{"host_label": "workstation-a", "ssh_target": "workstation-a.example",
                   "remote_destination_dir": "~/agent-autonomy-metrics/out", "expected_sources": ["claude_code"]}])

    def member_batch(self, day, host="workstation-a"):
        record = RunRecord(host, datetime(day.year, day.month, day.day, tzinfo=timezone.utc),
                           datetime(day.year, day.month, day.day, tzinfo=timezone.utc), ())
        return write_batch(self.member_out, "workstation-a", day, [record])

    def test_remote_path_drops_home_prefix_for_cmd_exe(self):
        target = self.central.pull[0]
        self.assertEqual("agent-autonomy-metrics/out/workstation-a", remote_path(target))
        command = scp_pull_command(target, Path("x"))
        self.assertEqual(["workstation-a.example:agent-autonomy-metrics/out/workstation-a", "x"], command[-2:])
        self.assertIn("ConnectTimeout=30", command)

    def test_pull_receipt_lets_the_member_prune_and_the_central_host_keeps_everything(self):
        old = self.member_batch(OLD)
        fresh = self.member_batch(date(2026, 11, 28))
        self.assertEqual(old, prune_batches(self.member_out, "workstation-a", NOW.date()).unreceipted_overdue[0])
        [result] = pull_all(self.central, FakeScp(self.remote_home))
        self.assertEqual(("2026-11-01.jsonl", "2026-11-28.jsonl"), result.copied)
        self.assertEqual("", result.error)
        self.assertTrue(receipt_path(old).exists())
        pruned = prune_batches(self.member_out, "workstation-a", NOW.date())
        self.assertEqual((old,), pruned.confirmed)
        self.assertTrue(fresh.exists())
        central_copy = batch_path(self.central.destination_dir, "workstation-a", OLD)
        self.assertTrue(central_copy.exists())
        self.assertEqual([], [p for p in self.central.destination_dir.iterdir() if p.name.startswith(".")])

    def test_failed_receipt_upload_means_nothing_is_pruned(self):
        old = self.member_batch(OLD)
        [result] = pull_all(self.central, FakeScp(self.remote_home, fail_upload=True))
        self.assertIn("receipts failed", result.error)
        self.assertEqual((), prune_batches(self.member_out, "workstation-a", NOW.date()).confirmed)
        self.assertTrue(old.exists())

    def test_batch_naming_another_host_is_refused_and_not_receipted(self):
        record = RunRecord("workstation-z", NOW, NOW, ())
        path = write_batch(self.member_out, "workstation-a", OLD, [record])
        [result] = pull_all(self.central, FakeScp(self.remote_home))
        self.assertIn("workstation-z", result.error)
        self.assertFalse(batch_path(self.central.destination_dir, "workstation-a", OLD).exists())
        self.assertFalse(receipt_path(path).exists())

    def test_a_damaged_batch_is_refused_and_other_hosts_still_pull(self):
        self.member_batch(OLD)
        damaged = self.member_out / "workstation-a" / "2026-11-02.jsonl"
        damaged.write_bytes(b"\xff{not a record\n")
        [result] = pull_all(self.central, FakeScp(self.remote_home))
        self.assertIn("2026-11-02.jsonl", result.error)
        self.assertEqual(("2026-11-01.jsonl",), result.copied)
        self.assertFalse(receipt_path(damaged).exists())

    def test_a_host_labelled_like_the_receipt_directory_still_pulls(self):
        central = self.make_config(
            host_label="central-a", destination_dir=str(self.tmp / "c2"),
            pull=[{"host_label": "pulled", "ssh_target": "p.example",
                   "remote_destination_dir": "~/agent-autonomy-metrics/out", "expected_sources": []}])
        record = RunRecord("pulled", NOW, NOW, ())
        write_batch(self.member_out, "pulled", OLD, [record])
        [result] = pull_all(central, FakeScp(self.remote_home))
        self.assertEqual(("", ("2026-11-01.jsonl",)), (result.error, result.copied))

    def test_unreachable_host_reports_an_error(self):
        [result] = pull_all(self.central, FakeScp(self.tmp / "nowhere"))
        self.assertIn("scp exited", result.error)
