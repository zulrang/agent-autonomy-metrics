from dataclasses import replace
from datetime import date, datetime, timezone

from hypothesis import given, settings
from hypothesis import strategies as st

from agent_autonomy_metrics.batch import batch_files, write_batch
from agent_autonomy_metrics.collect import CollectContext, to_record
from agent_autonomy_metrics.explain import explain
from agent_autonomy_metrics.merge import Snapshot, build_database, merge
from agent_autonomy_metrics.metrics import build_report, load_store
from agent_autonomy_metrics.model import (
    Comment,
    CommentKind,
    Finding,
    FindingOutcome,
    PrRecord,
    PrState,
    RunRecord,
    InterventionKind,
    SessionRole,
    Tokens,
    Severity,
    SourceKind,
    SourceRun,
    SourceStatus,
    utc,
)
from agent_autonomy_metrics.report import metrics_csv, render_html, table_csv, text_summary, write_report
from agent_autonomy_metrics.sessions import summarize
from agent_autonomy_metrics.sources import claude_code, hermes
from agent_autonomy_metrics.stop_reasons import LABELER_VERSION, StopReason
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase, assert_golden
from tests.strategies import session_records
from tests.test_source_hermes import build_db

NOW = datetime(2026, 11, 29, 4, tzinfo=timezone.utc)
BASIC = FIXTURES / "claude_code" / "basic" / "projects"
PULL = [{"host_label": "workstation-b", "ssh_target": "b.example", "remote_destination_dir": "out",
         "expected_sources": ["claude_code"]}]


class ReportGoldenTest(TempDirTestCase):
    def build(self):
        config = self.make_config(host_label="central-a", pull=PULL,
                                  sources=[{"kind": "claude_code", "path": str(BASIC)}])
        ctx = CollectContext(utc(2026, 11, 1), NOW, FIXED_SALT, "central-a", config.sqlite)
        sessions = [to_record(s, source_label=None, config=config, salt=FIXED_SALT, collected_at=NOW)
                    for s in claude_code.read(config.sources[0], ctx).sessions]
        pr = PrRecord("central-a", "example-org/example-repo", 12, NOW, PrState.MERGED, utc(2026, 11, 20, 8),
                      utc(2026, 11, 21), utc(2026, 11, 21), None, None,
                      (Comment("555001", CommentKind.ISSUE_COMMENT, utc(2026, 11, 20, 9, 7, 9), None, False, False,
                               False, None),
                       Comment("555002", CommentKind.ISSUE_COMMENT, utc(2026, 11, 20, 12), None, False, False,
                               False, None),
                       Comment("7", CommentKind.REVIEW, utc(2026, 11, 20, 13), "COMMENTED", True, True, False, None)),
                      (Finding("bug-1", Severity.HIGH, utc(2026, 11, 20, 13), FindingOutcome.FIXED,
                               utc(2026, 11, 20, 14)),
                       Finding("bug-2", Severity.LOW, utc(2026, 11, 20, 13), FindingOutcome.OPEN, None)))
        runs = [RunRecord("central-a", NOW, utc(2026, 11, 15), (SourceRun(SourceKind.CLAUDE_CODE, None, SourceStatus.OK),)),
                RunRecord("workstation-b", utc(2026, 11, 22), utc(2026, 11, 19),
                          (SourceRun(SourceKind.CLAUDE_CODE, None, SourceStatus.OK),))]
        write_batch(config.destination_dir, "central-a", NOW.date(), [*sessions, pr, runs[0]])
        write_batch(config.destination_dir, "workstation-b", date(2026, 11, 22), [runs[1]])
        db = self.tmp / "merged.sqlite"
        merge(config.destination_dir, db)
        return config, db, build_report(load_store(db), config, date(2026, 11, 29), 30)

    def test_report_outputs_match_golden(self):
        _, _, report = self.build()
        assert_golden(self, "report/summary.txt", text_summary(report))
        assert_golden(self, "report/metrics.csv", metrics_csv(report))
        assert_golden(self, "report/report.html", render_html(report, "repository"))

    def test_a_store_merged_before_turn_waits_reads_as_untimed(self):
        import sqlite3
        _, db, report = self.build()
        timed = [r for r in report.rows if r.item == 12 and r.measure == "timed_turns" and r.dimension == "all"]
        self.assertTrue(timed and all(r.value > 0 for r in timed))
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("ALTER TABLE turns DROP COLUMN inference_seconds")
            conn.execute("ALTER TABLE turns DROP COLUMN tool_seconds")
            conn.commit()
        finally:
            conn.close()
        store = load_store(db)
        self.assertTrue(store.turns)
        self.assertEqual({(None, None)}, {(t.inference_seconds, t.tool_seconds) for t in store.turns})

    def test_report_is_self_contained_and_has_no_script(self):
        config, db, report = self.build()
        written = write_report(report, db, self.tmp / "report")
        html_text = (self.tmp / "report" / "report.html").read_text(encoding="utf-8")
        self.assertNotIn("<script", html_text)
        self.assertNotIn("http://", html_text.replace("http://www.w3.org", ""))
        self.assertIn("<svg", html_text)
        self.assertLess(html_text.index("1. Human interventions"), html_text.index("2. Autonomous run length"))
        self.assertLess(html_text.index("4. Asks and permission"), html_text.index("2. Autonomous run length"))
        self.assertEqual({"report.html", "metrics.csv", "recurring_decisions.csv", "sessions.csv", "events.csv",
                          "turns.csv", "prs.csv", "findings.csv", "comments.csv", "links.csv", "runs.csv"},
                         {p.name for p in written})

    def test_table_exports_write_null_as_an_empty_cell(self):
        import csv
        _, db, _ = self.build()
        rows = list(csv.DictReader(table_csv(db, "sessions").splitlines()))
        self.assertTrue(rows)
        self.assertNotIn("None", {value for row in rows for value in row.values()})
        self.assertIn("", {row["parent_key"] for row in rows})

    def test_comment_share_is_an_upper_bound_beside_coverage(self):
        _, _, report = self.build()
        week = date(2026, 11, 16)
        share = {r.measure: r.value for r in report.rows
                 if r.item == 8 and r.week == week and r.dimension == "all"}
        self.assertEqual(0.5, share["human_share_upper_bound"], "one comment has returned-ID evidence")
        self.assertIsNotNone(share["coverage"])


class ExplainTest(TempDirTestCase):
    def test_explain_finds_the_ask_text_and_writes_nothing(self):
        config = self.make_config(isolated=True, sources=[{"kind": "claude_code", "path": str(BASIC)}])
        self.write_salt(config)
        before = sorted(self.tmp.rglob("*"))
        wanted = FIXED_SALT.hash_text("Should I also add a password reset link?")
        matches = explain(config, wanted, {SourceKind.CLAUDE_CODE: claude_code.read}, log=lambda m: None)
        self.assertEqual(["Should I also add a password reset link?"], matches)
        self.assertEqual(before, sorted(self.tmp.rglob("*")))
        self.assertEqual([], batch_files(config.destination_dir))
        self.assertEqual([], explain(config, "0" * 16, {SourceKind.CLAUDE_CODE: claude_code.read},
                                     log=lambda m: None))

    def test_explain_never_copies_a_database(self):
        config = self.make_config(isolated=True, sources=[{"kind": "claude_code", "path": str(BASIC)}])
        self.write_salt(config)
        seen = []
        explain(config, "0" * 16, {SourceKind.CLAUDE_CODE: lambda source, ctx: seen.append(ctx.sqlite) or
                                   claude_code.read(source, ctx)}, log=lambda m: None)
        self.assertFalse(seen[0].copy_fallback)


class EmptyTreeTest(TempDirTestCase):
    """A Session tree in which nothing was recorded counts only toward item 10 (docs/metrics.md)."""

    def report_of(self, records):
        db = self.tmp / f"merged-{len(list(self.tmp.glob('merged-*')))}.sqlite"
        build_database(Snapshot(tuple(records), (), ()), db)
        return build_report(load_store(db), self.make_config(isolated=True), date(2027, 3, 1), 500)

    @staticmethod
    def totals(report, item, measure):
        return sum(r.value or 0.0 for r in report.rows
                   if r.item == item and r.dimension == "all" and r.measure == measure)

    @staticmethod
    def empty_root(template):
        return replace(template, native_id="empty_shell", role=SessionRole.ROOT, parent=None, continues=None,
                       provider_ref=None, events=(), turns=(), summary=summarize((), ()), cost_usd=None,
                       tokens=Tokens(0, 0, 0, 0), end_reason="cron_suppressed")

    @settings(max_examples=25)
    @given(st.lists(session_records(host_label="h"), min_size=1, max_size=4, unique_by=lambda r: r.native_id))
    def test_an_empty_tree_changes_item_10_only(self, records):
        before = self.report_of(records)
        after = self.report_of([*records, self.empty_root(records[0])])
        tree_items = lambda report: {(r.item, r.week, r.measure): r.value for r in report.rows
                                     if r.item in (1, 4, 5, 9) and r.dimension == "all"}
        self.assertEqual(tree_items(before), tree_items(after), "every measure of items 1, 4, 5 and 9")
        self.assertEqual(self.totals(before, 10, "sessions") + 1, self.totals(after, 10, "sessions"))
        self.assertEqual(self.totals(before, 10, "end_reason.cron_suppressed") + 1,
                         self.totals(after, 10, "end_reason.cron_suppressed"))

    @settings(max_examples=25)
    @given(session_records(host_label="h"), st.sampled_from(list(InterventionKind)))
    def test_a_tree_whose_only_activity_is_one_intervention_is_not_empty(self, template, kind):
        from agent_autonomy_metrics.model import Intervention, PrivacyLevel, Responder
        lone = (Intervention(template.started_at, kind, Responder.HUMAN),)
        record = replace(self.empty_root(template), privacy_level=PrivacyLevel.METADATA, events=lone,
                         summary=summarize(lone, ()))
        self.assertEqual(1, self.totals(self.report_of([record]), 1, "trees"))

    def test_hermes_cron_shells_keep_their_end_reasons_but_are_not_trees(self):
        db = build_db(self.tmp / "default.db", (FIXTURES / "hermes" / "default.sql").read_text(encoding="utf-8"))
        config = self.make_config(isolated=True, sources=[{"kind": "hermes", "label": "default", "path": str(db)}])
        ctx = CollectContext(utc(2026, 11, 1), NOW, FIXED_SALT, "workstation-a", config.sqlite)
        records = [to_record(s, source_label="default", config=config, salt=FIXED_SALT, collected_at=NOW)
                   for s in hermes.read(config.sources[0], ctx).sessions]
        merged = self.tmp / "merged.sqlite"
        build_database(Snapshot(tuple(records), (), ()), merged)
        store = load_store(merged)
        empty = {t.key for t in store.trees.values() if t.empty}
        self.assertEqual({"workstation-a/hermes/default/h-cron-empty-1", "workstation-a/hermes/default/h-cron-empty-2"},
                         empty)
        report = build_report(store, config, date(2026, 11, 29), 30)
        self.assertEqual(len(store.trees) - 2, self.totals(report, 1, "trees"))
        self.assertEqual(1, self.totals(report, 10, "end_reason.startup_orphan_reap"))
        self.assertEqual(1, self.totals(report, 10, "end_reason.cron_suppressed"))


class StopReasonReportTest(TempDirTestCase):
    """Item 11 (ADR-0045): shown only when labels exist, and its counts add up to the labeled trees."""

    @settings(max_examples=15, deadline=None)
    @given(st.lists(st.none() | st.sampled_from(list(StopReason)), min_size=4, max_size=4))
    def test_stop_reasons_add_up_per_week_and_source(self, reasons):
        import tempfile
        from pathlib import Path

        from agent_autonomy_metrics.label_store import StopLabel, save_label

        with tempfile.TemporaryDirectory() as name:
            self.tmp = Path(name)
            config, db, _ = ReportGoldenTest.build(self)
            store = load_store(db)
            trees = sorted(store.trees)
            labels = self.tmp / "labels.sqlite"
            chosen = {}
            for key, reason in zip(trees, reasons):
                if reason is not None:
                    chosen[key] = reason
                    save_label(labels, StopLabel(key, LABELER_VERSION, reason, "claude_code", "test-model", NOW))
            save_label(labels, StopLabel(trees[0], LABELER_VERSION + 1, StopReason.OTHER, "claude_code", "test-model", NOW))
            merge(config.destination_dir, db, labels)
            report = build_report(load_store(db), config, date(2026, 11, 29), 30)
            rows = [r for r in report.rows if r.item == 11]
            counted = {k for k, t in store.trees.items() if k in chosen and not t.empty}
            html_text, summary = render_html(report), text_summary(report)
        if not counted:
            self.assertEqual([], rows)
            self.assertNotIn("Why Session trees stop", html_text + summary)
            return
        buckets = {}
        for r in rows:
            buckets.setdefault((r.week, r.dimension, r.group), {})[r.measure] = r.value
        for measures in buckets.values():
            self.assertEqual(measures["labeled"], sum(v for m, v in measures.items() if m.startswith("stop.")))
        self.assertEqual(len(counted), sum(m["labeled"] for (_, d, _), m in buckets.items() if d == "all"))
        for reason in {chosen[k] for k in counted}:
            self.assertTrue(any(f"stop.{reason.value}" in m for m in buckets.values()))
        self.assertIn("Stop reasons by source", html_text)
        self.assertIn("11. Why Session trees stop", summary)
