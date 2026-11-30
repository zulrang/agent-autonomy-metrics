"""PR linking (ADR-0016) and PR comment attribution (ADR-0015). Pure functions."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .model import Comment, GhPost, PrRecord
from .sessions import Session, SessionKey

POSTING_CALL_TOLERANCE_SECONDS = 300


class LinkMethod(str, Enum):
    PR_URL = "pr_url"
    BRANCH = "branch"
    HEAD_SHA = "head_sha"


@dataclass(frozen=True)
class Link:
    pr_key: str
    tree_key: SessionKey
    method: LinkMethod


def _same_repo(session: Session, pr: PrRecord) -> bool:
    """False only when the Session's repository is a known `owner/name` that
    differs from the PR's. A hashed or missing repository doesn't block a
    branch or SHA match (ADR-0016)."""
    known = session.repository is not None and not session.repository.startswith("h:")
    return not known or session.repository == pr.repository


def link_pr(pr: PrRecord, sessions: Sequence[Session]) -> List[Link]:
    """Links to every Session tree matched by the first rule that matches anything."""
    rules = (
        (LinkMethod.PR_URL, lambda s: pr.native_id in s.pr_refs),
        (LinkMethod.BRANCH, lambda s: pr.head_branch_hash is not None and _same_repo(s, pr)
            and pr.head_branch_hash in s.branch_hashes),
        (LinkMethod.HEAD_SHA, lambda s: pr.head_sha is not None and _same_repo(s, pr)
            and any(pr.head_sha.startswith(sha) or sha.startswith(pr.head_sha) for sha in s.commit_shas)),
    )
    for method, matches in rules:
        trees = sorted({s.tree_key for s in sessions if matches(s)})
        if trees:
            return [Link(pr.native_id, tree, method) for tree in trees]
    return []


class Evidence(str, Enum):
    MARKER = "marker"
    RETURNED_ID = "returned_id"
    POSTING_CALL = "posting_call"


@dataclass(frozen=True)
class Attribution:
    """`agent` with its evidence type, or `human` (inferred) when no evidence was found."""

    is_agent: bool
    evidence: Optional[Evidence]
    agent_id: Optional[str]

    @property
    def label(self) -> str:
        return f"agent (evidence: {self.evidence.value})" if self.evidence else "human (inferred)"


HUMAN_INFERRED = Attribution(False, None, None)


def attribute(comment: Comment, pr: PrRecord, sessions: Sequence[Session]) -> Attribution:
    """Marker or returned-ID evidence for one comment. Posting-call evidence needs
    every comment of the PR at once, so it is only in `attribute_all`."""
    if comment.has_agent_marker:
        return Attribution(True, Evidence.MARKER, comment.agent_id)
    if any(f"{comment.kind.value}:{comment.comment_id}" in p.refs for s in sessions for p in s.gh_posts):
        return Attribution(True, Evidence.RETURNED_ID, None)
    return HUMAN_INFERRED


def _posting_call_matches(pr: PrRecord, posts: Sequence[GhPost], unattributed: List[Comment]) -> Set[str]:
    """Pair each posting call for this PR with at most one comment: the earliest
    one created within the tolerance after it. A posting call is evidence for
    one post, so a human reply nearby stays `human (inferred)` and the human
    share stays an upper bound (ADR-0015)."""
    matched: Set[str] = set()
    candidates = sorted(unattributed, key=lambda c: (c.created_at, c.comment_id))
    for post in sorted((p for p in posts if p.pr == pr.native_id), key=lambda p: p.at):
        for comment in candidates:
            key = f"{comment.kind.value}:{comment.comment_id}"
            delay = (comment.created_at - post.at).total_seconds()
            if key not in matched and 0 <= delay <= POSTING_CALL_TOLERANCE_SECONDS:
                matched.add(key)
                break
    return matched


def attribute_all(prs: Sequence[PrRecord],
                  sessions: Sequence[Session]) -> Dict[Tuple[str, str, str], Attribution]:
    """Attribution for every non-bot comment, keyed by (PR, comment kind, comment id)."""
    posts = [p for s in sessions for p in s.gh_posts]
    result: Dict[Tuple[str, str, str], Attribution] = {}
    for pr in prs:
        unattributed = []
        for comment in pr.comments:
            if comment.author_is_bot:
                continue
            found = attribute(comment, pr, sessions)
            result[(pr.native_id, comment.kind.value, comment.comment_id)] = found
            if not found.is_agent:
                unattributed.append(comment)
        for key in _posting_call_matches(pr, posts, unattributed):
            kind, comment_id = key.split(":", 1)
            result[(pr.native_id, kind, comment_id)] = Attribution(True, Evidence.POSTING_CALL, None)
    return result
