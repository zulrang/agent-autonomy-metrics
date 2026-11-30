import json
import re
import sqlite3
import subprocess
import unittest
from datetime import datetime, timezone
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.collect import CollectContext, CollectedSession
from agent_autonomy_metrics.collect import to_record
from agent_autonomy_metrics.config import SqliteOptions
from agent_autonomy_metrics.merge import Snapshot, build_database
from agent_autonomy_metrics.model import (
    CommentKind,
    FindingOutcome,
    GhPost,
    PrState,
    Severity,
    SessionRole,
    SourceKind,
    utc,
)
from agent_autonomy_metrics.sources import github
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase, source_golden

DIR = FIXTURES / "github"
SOURCE = {"kind": "github", "owners": ["example-org", "example-user/side-repo"]}
NOW = datetime(2026, 11, 29, 4, tzinfo=timezone.utc)
SINCE = datetime(2026, 11, 1, tzinfo=timezone.utc)
DETAIL_RE = re.compile(r'repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ pullRequest\(number: (\d+)\)')


class FakeGh:
    """Serves the recorded synthetic responses and remembers every call."""

    def __init__(self, search=None, prs=None):
        self.search = search if search is not None else json.loads((DIR / "search.json").read_text())
        self.prs = prs if prs is not None else json.loads((DIR / "prs.json").read_text())
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        variables = {}
        for flag, value in zip(args[2::2], args[3::2]):
            assert flag == "-f", args
            name, _, text = value.partition("=")
            variables[name] = text
        if "q" in variables:
            return json.dumps(self.search[f"{variables['q']}|{variables.get('after', '')}"])
        data = {}
        for i, (owner, name, number) in enumerate(DETAIL_RE.findall(variables["query"])):
            data[f"p{i}"] = {"pullRequest": self.prs[f"{owner}/{name}#{number}"]}
        return json.dumps({"data": data})


class GithubTestCase(TempDirTestCase):
    def read(self, fake=None):
        fake = fake or FakeGh()
        config = self.make_config(sources=[SOURCE], isolated=True)
        ctx = CollectContext(SINCE, NOW, FIXED_SALT, config.host_label, config.sqlite)
        return {r.native_id: r for r in github.read_with(config.sources[0], ctx, fake).prs}, fake


class GithubGoldenTest(GithubTestCase):
    def test_fixture_matches_golden(self):
        fake = FakeGh()
        records = source_golden(self, lambda src, ctx: github.read_with(src, ctx, fake), SOURCE,
                                "github/basic.json")
        self.assertEqual({"example-org/example-repo#12", "example-org/example-repo#13",
                          "example-org/example-repo#14", "example-user/side-repo#3"},
                         {r.native_id for r in records})


class GithubExtractionTest(GithubTestCase):
    def setUp(self):
        super().setUp()
        self.prs, self.fake = self.read()
        self.pr = self.prs["example-org/example-repo#12"]
        self.comments = {c.comment_id: c for c in self.pr.comments}

    def test_pr_fields_state_times_and_hashes(self):
        self.assertEqual((PrState.OPEN, None, None), (self.pr.state, self.pr.closed_at, self.pr.merged_at))
        self.assertEqual(FIXED_SALT.hash_branch("feature/login"), self.pr.head_branch_hash)
        self.assertEqual("abcdef1234567890abcdef1234567890abcdef12", self.pr.head_sha)
        self.assertEqual(("workstation-a", NOW), (self.pr.host_label, self.pr.collected_at))

    def test_merged_and_closed_prs(self):
        merged = self.prs["example-org/example-repo#13"]
        closed = self.prs["example-org/example-repo#14"]
        self.assertEqual((PrState.MERGED, utc(2026, 11, 12, 9), utc(2026, 11, 12, 9)),
                         (merged.state, merged.closed_at, merged.merged_at))
        self.assertEqual((PrState.CLOSED, utc(2026, 11, 6, 9), None), (closed.state, closed.closed_at, closed.merged_at))

    def test_comment_ids_are_database_ids_by_kind(self):
        kinds = {cid: c.kind for cid, c in self.comments.items()}
        self.assertEqual({"9001": CommentKind.ISSUE_COMMENT, "9002": CommentKind.ISSUE_COMMENT,
                          "9003": CommentKind.ISSUE_COMMENT, "7001": CommentKind.REVIEW,
                          "7002": CommentKind.REVIEW, "7004": CommentKind.REVIEW,
                          "8001": CommentKind.REVIEW_COMMENT, "8002": CommentKind.REVIEW_COMMENT,
                          "8003": CommentKind.REVIEW_COMMENT, "8004": CommentKind.REVIEW_COMMENT,
                          "8005": CommentKind.REVIEW_COMMENT}, kinds)

    def test_approved_review_is_kept_and_empty_review_is_excluded(self):
        self.assertEqual("APPROVED", self.comments["7002"].review_state)
        self.assertNotIn("7003", self.comments)
        self.assertIsNone(self.comments["9001"].review_state)

    def test_bots_come_from_the_author_type_and_bugbot_from_markers(self):
        self.assertTrue(self.comments["7001"].author_is_bot and self.comments["7001"].is_bugbot)
        self.assertTrue(self.comments["8001"].is_bugbot)
        self.assertFalse(self.comments["9001"].author_is_bot or self.comments["9001"].is_bugbot)

    def test_agent_marker_with_id(self):
        c = self.comments["9002"]
        self.assertEqual((True, "claude-code"), (c.has_agent_marker, c.agent_id))

    def test_malformed_marker_is_marker_evidence_without_an_id(self):
        c = self.comments["9003"]
        self.assertEqual((True, None), (c.has_agent_marker, c.agent_id))

    def test_unmarked_comment_has_no_marker(self):
        self.assertEqual((False, None), (self.comments["9001"].has_agent_marker, self.comments["9001"].agent_id))

    def test_findings_outcomes_and_severity(self):
        got = {f.bug_id[0]: (f.severity, f.outcome, f.fixed_at) for f in self.pr.findings}
        self.assertEqual({"1": (Severity.HIGH, FindingOutcome.FIXED, utc(2026, 11, 20, 11)),
                          "2": (Severity.MEDIUM, FindingOutcome.DISMISSED, None),
                          "3": (Severity.UNKNOWN, FindingOutcome.OPEN, None)}, got)
        self.assertEqual(utc(2026, 11, 20, 9, 31), self.pr.findings[0].created_at)

    def test_allowlist_filters_search_results(self):
        self.assertNotIn("other-org/elsewhere#99", self.prs)

    def test_search_is_paginated(self):
        self.assertIn("example-org/example-repo#14", self.prs, "PR 14 is only on page 2")

    def test_search_reads_updated_and_open_prs_per_entry(self):
        searches = {args[5].split("=", 1)[1] for args in self.fake.calls if len(args) > 4 and args[4] == "-f"
                    and args[5].startswith("q=")}
        self.assertEqual({"is:pr user:example-org updated:>=2026-11-01T00:00:00+00:00",
                          "is:pr is:open user:example-org",
                          "is:pr repo:example-user/side-repo updated:>=2026-11-01T00:00:00+00:00",
                          "is:pr is:open repo:example-user/side-repo"}, searches)


class GithubReadOnlyTest(GithubTestCase):
    def test_only_gh_api_graphql_read_queries_run(self):
        """ADR-0007: the one permitted call-structure test."""
        _, fake = self.read()
        self.assertTrue(fake.calls)
        for args in fake.calls:
            self.assertEqual(["api", "graphql"], args[:2])
            self.assertNotIn("-X", args)
            self.assertNotIn("--method", args)
            query = args[3][len("query="):]
            self.assertTrue(query.startswith("query"), query[:20])
            self.assertIsNone(re.search(r"\bmutation\b", query, re.IGNORECASE))


class GithubBatchingTest(GithubTestCase):
    def test_details_are_fetched_in_batches_of_twenty(self):
        nodes = [{"number": n, "repository": {"nameWithOwner": "example-org/example-repo"}} for n in range(1, 46)]
        pr = json.loads((DIR / "prs.json").read_text())["example-org/example-repo#14"]
        prs = {f"example-org/example-repo#{n}": dict(pr, number=n) for n in range(1, 46)}
        search = {}
        for q in github.search_strings(SOURCE["owners"], SINCE):
            search[q + "|"] = {"data": {"search": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                                                    "nodes": nodes if "example-org" in q and "is:open" not in q else []}}}
        found, fake = self.read(FakeGh(search, prs))
        self.assertEqual(45, len(found))
        sizes = [len(DETAIL_RE.findall(a[3])) for a in fake.calls if a[3].startswith("query=query {")]
        self.assertEqual([20, 20, 5], sizes)


class GithubErrorTest(unittest.TestCase):
    def test_missing_gh_raises(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("gh")):
            with self.assertRaises(FileNotFoundError):
                github.default_runner(["api", "graphql"])

    def test_nonzero_exit_raises(self):
        done = subprocess.CompletedProcess(["gh"], 1, b"", b"boom")
        with mock.patch("subprocess.run", return_value=done):
            with self.assertRaises(github.GhError):
                github.default_runner(["api", "graphql"])

    def test_default_runner_invokes_gh(self):
        done = subprocess.CompletedProcess(["gh"], 0, b"{}", b"")
        with mock.patch("subprocess.run", return_value=done) as run:
            self.assertEqual("{}", github.default_runner(["api", "graphql", "-f", "query=x"]))
        self.assertEqual(["gh", "api", "graphql", "-f", "query=x"], run.call_args[0][0])

    def test_graphql_errors_raise(self):
        with self.assertRaises(github.GhError):
            github.graphql(lambda args: json.dumps({"errors": [{"message": "x"}], "data": None}), "query { x }")


class AgentMarkerTest(unittest.TestCase):
    @given(st.from_regex(r"\A[a-z0-9-]+\Z"))
    def test_well_formed_ids_are_recorded(self, agent):
        self.assertEqual((True, agent), github.agent_marker(f"text\n<!-- agent-authored: {agent} -->\n"))

    @given(st.text(alphabet="ABC _.", min_size=1).filter(lambda t: t.strip() and not re.match(r"^[a-z0-9-]+$", t.strip())))
    def test_malformed_ids_are_marker_evidence_without_an_id(self, agent):
        self.assertEqual((True, None), github.agent_marker(f"<!-- agent-authored: {agent} -->"))

    def test_no_marker_and_bare_marker(self):
        self.assertEqual((False, None), github.agent_marker("agent-authored"))
        self.assertEqual((True, None), github.agent_marker("x <!-- agent-authored -->"))


class GithubEndToEndTest(GithubTestCase):
    def test_links_and_attributions_follow_the_adrs(self):
        prs, _ = self.read()
        config = self.make_config()

        def session(native, **kw):
            return to_record(CollectedSession(
                source=SourceKind.CLAUDE_CODE, native_id=native, started_at=utc(2026, 11, 20, 8),
                ended_at=utc(2026, 11, 20, 9), role=SessionRole.ROOT,
                remote_url="https://github.com/example-org/example-repo.git", **kw),
                source_label=None, config=config, salt=FIXED_SALT, collected_at=NOW)

        sessions = [
            session("s-url", pr_refs=("example-org/example-repo#12",),
                    gh_posts=(GhPost(utc(2026, 11, 20, 10, 0, 30), "example-org/example-repo#12", ("issue_comment:9001",)),)),
            session("s-branch", branch="feature/payments"),
            session("s-sha", commit_shas=("deadbeef00",)),
        ]
        db_path = self.tmp / "m.sqlite"
        build_database(Snapshot(tuple(sessions), tuple(prs.values()), ()), db_path)
        db = sqlite3.connect(str(db_path))
        try:
            links = dict(db.execute("SELECT pr_key, link_method FROM links"))
            attr = {row[0]: row[1:] for row in db.execute(
                "SELECT comment_id, attribution, evidence, agent_id FROM comments WHERE pr_key = ?",
                ("example-org/example-repo#12",))}
        finally:
            db.close()
        self.assertEqual({"example-org/example-repo#12": "pr_url", "example-org/example-repo#13": "branch",
                          "example-org/example-repo#14": "head_sha"}, links, "side-repo#3 stays unlinked")
        self.assertEqual(("agent", "returned_id", None), attr["9001"])
        self.assertEqual(("agent", "marker", "claude-code"), attr["9002"])
        self.assertEqual(("agent", "marker", None), attr["9003"])
        self.assertEqual(("agent", "marker", "claude-code"), attr["8002"])
        self.assertEqual(("human", None, None), attr["7004"])
        self.assertEqual(("human", None, None), attr["7002"])
        self.assertEqual((None, None, None), attr["7001"], "bot comments are not attributed")



class BugbotRegressionTest(unittest.TestCase):
    @given(st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2099, 1, 1), timezones=st.just(timezone.utc)))
    def test_search_dates_use_the_documented_github_syntax(self, since):
        [updated, _] = github.search_strings(["example-org"], since)
        stamp = updated.rsplit(">=", 1)[1]
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
        self.assertLessEqual(datetime.fromisoformat(stamp), since, "rounding never starts the window late")

    def ctx(self):
        now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        return CollectContext(now, now, FIXED_SALT, "central-a", SqliteOptions())

    def node(self, comments=(), reviews=(), threads=()):
        return {"number": 1, "createdAt": "2026-11-20T09:00:00Z", "state": "OPEN", "closedAt": None,
                "mergedAt": None, "headRefName": "b", "headRefOid": "A" * 40,
                "comments": {"nodes": list(comments)}, "reviews": {"nodes": list(reviews)},
                "reviewThreads": {"nodes": list(threads)}}

    def comment(self, database_id, body="hi", at="2026-11-20T10:00:00Z"):
        return {"databaseId": database_id, "body": body, "createdAt": at, "author": {"__typename": "User"}}

    def test_a_review_and_a_comment_with_the_same_id_are_both_kept(self):
        node = self.node(comments=[self.comment(7)], reviews=[dict(self.comment(7), state="APPROVED")])
        record = github.pr_record("example-org/example-repo", node, self.ctx(), [])
        self.assertEqual({("issue_comment", "7"), ("review", "7")},
                         {(c.kind.value, c.comment_id) for c in record.comments})

    def test_a_bug_id_repeated_in_two_threads_is_one_finding(self):
        bug = "<!-- BUGBOT_BUG_ID: 11111111-2222-3333-4444-555555555555 -->\\n**High Severity**"
        first = {"isResolved": False, "comments": {"nodes": [self.comment(1, bug, "2026-11-20T10:00:00Z")]}}
        repost = {"isResolved": True, "comments": {"nodes": [
            self.comment(2, bug, "2026-11-21T10:00:00Z"),
            self.comment(3, "Fixed in `abcdef1`", "2026-11-21T11:00:00Z")]}}
        record = github.pr_record("example-org/example-repo", self.node(threads=[first, repost]), self.ctx(), [])
        [finding] = record.findings
        self.assertEqual(("fixed", datetime(2026, 11, 20, 10, tzinfo=timezone.utc)),
                         (finding.outcome.value, finding.created_at),
                         "first seen when it was first reported; fixed if any thread fixed it")


    def test_a_review_is_timed_when_submitted_and_pending_reviews_are_left_out(self):
        submitted = dict(self.comment(5, "Looks good", "2026-11-20T09:00:00Z"), state="APPROVED",
                         submittedAt="2026-11-20T15:00:00Z")
        pending = dict(self.comment(6, "draft notes", "2026-11-20T09:30:00Z"), state="PENDING", submittedAt=None)
        record = github.pr_record("example-org/example-repo", self.node(reviews=[submitted, pending]), self.ctx(), [])
        self.assertEqual([("5", datetime(2026, 11, 20, 15, tzinfo=timezone.utc))],
                         [(c.comment_id, c.created_at) for c in record.comments])

    def test_a_search_past_the_1000_result_cap_is_reported(self):
        page = {"data": {"search": {"issueCount": 1500, "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    "nodes": [{"number": 1, "repository": {"nameWithOwner": "example-org/a"}}]}}}
        truncated = []
        github.list_prs(lambda argv: json.dumps(page), ["example-org"], datetime(2026, 11, 1, tzinfo=timezone.utc),
                        truncated)
        self.assertEqual(2, len(truncated), "both searches for the owner hit the cap")
        self.assertIn("1500", truncated[0])


    def test_draft_review_thread_comments_are_left_out(self):
        posted = dict(self.comment(8, "inline note"), state="SUBMITTED")
        draft = dict(self.comment(9, "unsent inline note"), state="PENDING")
        thread = {"isResolved": False, "comments": {"nodes": [posted, draft]}}
        record = github.pr_record("example-org/example-repo", self.node(threads=[thread]), self.ctx(), [])
        self.assertEqual(["8"], [c.comment_id for c in record.comments])


    def test_a_draft_fixed_in_reply_does_not_mark_a_finding_fixed(self):
        bug = "<!-- BUGBOT_BUG_ID: 11111111-2222-3333-4444-555555555555 -->"
        draft_fix = dict(self.comment(2, "Fixed in `abcdef1`", "2026-11-20T11:00:00Z"), state="PENDING")
        thread = {"isResolved": False, "comments": {"nodes": [dict(self.comment(1, bug), state="SUBMITTED"),
                                                             draft_fix]}}
        [finding] = github.pr_record("example-org/example-repo", self.node(threads=[thread]), self.ctx(), []).findings
        self.assertEqual(("open", None), (finding.outcome.value, finding.fixed_at))


if __name__ == "__main__":
    unittest.main()
