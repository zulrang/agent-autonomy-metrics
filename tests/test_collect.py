from datetime import datetime, timedelta, timezone

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.batch import batch_path, read_batch
from agent_autonomy_metrics.collect import (
    CollectedSession,
    SourceResult,
    load_watermarks,
    run_collect,
    window_start,
)
from agent_autonomy_metrics.model import (
    Assignment,
    Intervention,
    InterventionKind,
    Responder,
    RunRecord,
    SessionRecord,
    SessionRole,
    SourceKind,
    SourceStatus,
    Turn,
)
from agent_autonomy_metrics.privacy import SaltMissing
from tests.helpers import FIXED_SALT, TempDirTestCase

NOW = datetime(2026, 11, 29, 4, tzinfo=timezone.utc)
T0 = datetime(2026, 11, 28, 9, tzinfo=timezone.utc)
SECRET_CWD = "/nonexistent-aam/home/user/private-project"


def one_session(source, ctx):
    return SourceResult(sessions=(CollectedSession(
        source=SourceKind.CLAUDE_CODE, native_id="s-1", started_at=T0, ended_at=T0 + timedelta(minutes=5),
        role=SessionRole.ROOT, cwd=SECRET_CWD, branch="feature/secret-branch",
        events=(Assignment(T0, Responder.HUMAN),
                Intervention(T0 + timedelta(minutes=2), InterventionKind.STEER, Responder.HUMAN)),
        turns=(Turn(T0, T0 + timedelta(minutes=1), 3),)),))


def broken(source, ctx):
    raise OSError(f"cannot open {SECRET_CWD}/db")


class CollectRunTest(TempDirTestCase):
    def config(self, **kw):
        kw.setdefault("sources", [{"kind": "claude_code"}, {"kind": "codex"}])
        config = self.make_config(**kw)
        self.write_salt(config)
        return config

    def records(self, config):
        return [line.record for line in read_batch(batch_path(config.destination_dir, config.host_label, NOW.date()))]

    def test_writes_sessions_and_a_run_record_without_raw_paths_or_branches(self):
        config = self.config()
        logs = []
        report = run_collect(config, {SourceKind.CLAUDE_CODE: one_session, SourceKind.CODEX: broken},
                             now=NOW, log=logs.append)
        text = report.batch.read_text(encoding="utf-8")
        for secret in ("private-project", "secret-branch", "/home/", "cannot open"):
            self.assertNotIn(secret, text)
        session, run = self.records(config)
        self.assertIsInstance(session, SessionRecord)
        self.assertEqual(FIXED_SALT.hash_branch("feature/secret-branch"), session.branch_hash)
        self.assertTrue(session.repository.startswith("h:"))
        self.assertEqual({"steer.human": 1}, session.summary.interventions)
        self.assertIsInstance(run, RunRecord)
        self.assertEqual([SourceStatus.OK, SourceStatus.ERROR], [s.status for s in run.sources])
        self.assertEqual("OSError", run.sources[1].error)
        self.assertTrue(any("cannot open" in line for line in logs), "the full error stays in the local log")

    def test_counts_only_keeps_counters_and_drops_events(self):
        config = self.config(privacy_level="counts-only")
        run_collect(config, {SourceKind.CLAUDE_CODE: one_session}, now=NOW, log=lambda m: None)
        session = self.records(config)[0]
        self.assertEqual((), session.events)
        self.assertEqual((), session.turns)
        self.assertIsNone(session.branch_hash)
        self.assertEqual(3, session.summary.tool_calls)
        self.assertEqual(60.0, session.summary.active_seconds)

    def test_member_host_without_salt_fails_before_writing_anything(self):
        config = self.make_config(sources=[{"kind": "claude_code"}])
        with self.assertRaises(SaltMissing):
            run_collect(config, {SourceKind.CLAUDE_CODE: one_session}, now=NOW, log=lambda m: None)
        self.assertFalse(config.destination_dir.exists())

    def test_watermark_advances_only_for_sources_that_succeeded(self):
        config = self.config()
        run_collect(config, {SourceKind.CLAUDE_CODE: one_session, SourceKind.CODEX: broken}, now=NOW,
                    log=lambda m: None)
        self.assertEqual({"claude_code": T0 + timedelta(minutes=5)}, load_watermarks(config))

    def test_rerun_is_idempotent(self):
        config = self.config()
        readers = {SourceKind.CLAUDE_CODE: one_session}
        sessions = lambda: [r for r in self.records(config) if isinstance(r, SessionRecord)]
        run_collect(config, readers, now=NOW, log=lambda m: None)
        first = sessions()
        run_collect(config, readers, now=NOW, log=lambda m: None)
        self.assertEqual(first, sessions())
        self.assertEqual(2, len(self.records(config)), "one session and one run record, not duplicates")

    def test_member_host_warns_when_the_central_pull_is_stale(self):
        config = self.config()
        old = batch_path(config.destination_dir, config.host_label, NOW.date() - timedelta(days=20))
        old.parent.mkdir(parents=True)
        old.write_text("", encoding="utf-8")
        logs = []
        report = run_collect(config, {}, now=NOW, log=logs.append)
        self.assertTrue(old.exists())
        self.assertEqual((old,), report.prune.unreceipted_overdue)
        self.assertTrue(any("central pull appears stale since 2026-11-09" in line for line in logs))


def invalid_session(source, ctx):
    good = one_session(source, ctx).sessions[0]
    from dataclasses import replace
    return SourceResult(sessions=(good, replace(good, native_id=12345)))


class InvalidSessionTest(TempDirTestCase):
    def test_a_session_that_fails_validation_fails_only_its_source(self):
        config = self.make_config(sources=[{"kind": "claude_code"}, {"kind": "codex"}])
        self.write_salt(config)
        report = run_collect(config, {SourceKind.CLAUDE_CODE: invalid_session, SourceKind.CODEX: one_session},
                             now=NOW, log=lambda m: None)
        self.assertEqual([SourceStatus.ERROR, SourceStatus.OK], [s.status for s in report.sources])
        self.assertEqual(1, report.records)
        self.assertNotIn("claude_code", load_watermarks(config))


class WindowTest(TempDirTestCase):
    @given(st.none() | st.integers(0, 90 * 86400).map(lambda s: NOW - timedelta(seconds=s)),
           st.integers(1, 30), st.integers(1, 60))
    def test_window_covers_lookback_and_the_watermark_but_never_beyond_backfill(self, mark, lookback, backfill):
        config = self.make_config(lookback_days=lookback, backfill_days=backfill)
        since = window_start(config, NOW, mark)
        self.assertGreaterEqual(since, NOW - timedelta(days=backfill))
        self.assertLessEqual(since, max(NOW - timedelta(days=lookback), NOW - timedelta(days=backfill)))
        if mark is not None:
            self.assertLessEqual(since, max(mark, NOW - timedelta(days=backfill)))
        else:
            self.assertEqual(NOW - timedelta(days=backfill), since)
