from datetime import date, datetime, timezone

from agent_autonomy_metrics.batch import batch_files, write_batch
from agent_autonomy_metrics.collect import CollectContext, to_record
from agent_autonomy_metrics.explain import explain
from agent_autonomy_metrics.merge import merge
from agent_autonomy_metrics.metrics import build_report, load_store
from agent_autonomy_metrics.model import (
    Comment,
    CommentKind,
    Finding,
    FindingOutcome,
    PrRecord,
    PrState,
    RunRecord,
    Severity,
    SourceKind,
    SourceRun,
    SourceStatus,
    utc,
)
from agent_autonomy_metrics.report import metrics_csv, render_html, table_csv, text_summary, write_report
from agent_autonomy_metrics.sources import claude_code
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase, assert_golden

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
