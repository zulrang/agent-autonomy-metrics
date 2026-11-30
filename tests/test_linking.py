import unittest
from dataclasses import replace
from datetime import timedelta

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.linking import Evidence, LinkMethod, attribute, attribute_all, link_pr
from agent_autonomy_metrics.model import Comment, CommentKind, GhPost, PrRecord, PrState, utc
from agent_autonomy_metrics.sessions import combine
from tests.test_merge import H, session

PR = PrRecord("central-a", "example-org/example-repo", 7, utc(2026, 11, 3), PrState.OPEN, utc(2026, 11, 1, 11),
              None, None, H, "a" * 40, (), ())


def comment(cid="100", at=utc(2026, 11, 1, 12), marker=False, agent_id=None):
    return Comment(cid, CommentKind.ISSUE_COMMENT, at, None, False, False, marker, agent_id)


def with_posts(record, *posts):
    from dataclasses import replace
    return replace(record, gh_posts=tuple(posts))


class LinkTest(unittest.TestCase):
    def test_rules_apply_in_order_url_then_branch_then_sha(self):
        by_url = session("u", pr_refs=("example-org/example-repo#7",))
        by_branch = session("b", branch_hash=H)
        from dataclasses import replace
        by_sha = replace(session("c"), commit_shas=("aaaaaaa",))
        self.assertEqual([LinkMethod.PR_URL], [l.method for l in link_pr(PR, combine([by_url, by_branch, by_sha]))])
        self.assertEqual([LinkMethod.BRANCH], [l.method for l in link_pr(PR, combine([by_branch, by_sha]))])
        self.assertEqual([LinkMethod.HEAD_SHA], [l.method for l in link_pr(PR, combine([by_sha]))])
        self.assertEqual([], link_pr(PR, combine([session("none")])))

    def test_a_different_known_repository_blocks_branch_and_sha_matches(self):
        other = session("b", branch_hash=H, repository="example-org/other")
        self.assertEqual([], link_pr(PR, combine([other])))

    def test_a_hashed_repository_still_links_by_branch(self):
        hashed = session("b", branch_hash=H, repository="h:" + H)
        self.assertEqual([LinkMethod.BRANCH], [l.method for l in link_pr(PR, combine([hashed]))])

    def test_pr_url_for_a_longer_number_does_not_link(self):
        self.assertEqual([], link_pr(PR, combine([session("u", pr_refs=("example-org/example-repo#70",))])))


class AttributionTest(unittest.TestCase):
    def test_marker_is_agent_evidence_with_its_agent_id(self):
        a = attribute(comment(marker=True, agent_id="codex"), PR, [])
        self.assertEqual((True, Evidence.MARKER, "codex"), (a.is_agent, a.evidence, a.agent_id))
        self.assertEqual("agent (evidence: marker)", a.label)

    def test_returned_comment_id_is_agent_evidence(self):
        s = combine([with_posts(session("s"), GhPost(utc(2026, 11, 9), None, ("issue_comment:100",)))])
        self.assertEqual(Evidence.RETURNED_ID, attribute(comment(), PR, s).evidence)

    def test_returned_id_of_another_comment_kind_is_not_evidence(self):
        s = combine([with_posts(session("s"), GhPost(utc(2026, 11, 9), None, ("review:100",)))])
        self.assertFalse(attribute(comment(), PR, s).is_agent)

    @given(st.integers(-1000, 1000))
    def test_posting_call_counts_only_just_before_the_comment(self, offset):
        at = utc(2026, 11, 1, 12)
        s = combine([with_posts(session("s"), GhPost(at - timedelta(seconds=offset), "example-org/example-repo#7"))])
        result = attribute_all([replace(PR, comments=(comment(at=at),))], s)[(PR.native_id, "issue_comment", "100")]
        self.assertEqual(0 <= offset <= 300, result.is_agent)

    @given(st.lists(st.integers(0, 600), min_size=1, max_size=6), st.lists(st.integers(0, 600), max_size=4))
    def test_each_posting_call_vouches_for_at_most_one_comment(self, comment_offsets, post_offsets):
        base = utc(2026, 11, 1, 12)
        pr = replace(PR, comments=tuple(comment(str(i), base + timedelta(seconds=o))
                                        for i, o in enumerate(comment_offsets)))
        posts = [GhPost(base + timedelta(seconds=o), PR.native_id) for o in post_offsets]
        result = attribute_all([pr], combine([with_posts(session("s"), *posts)]))
        agents = sum(a.is_agent for a in result.values())
        self.assertLessEqual(agents, len(posts), "a human reply near a post stays human (ADR-0015 upper bound)")

    def test_no_evidence_means_human_inferred(self):
        self.assertEqual("human (inferred)", attribute(comment(), PR, combine([session("s")])).label)
