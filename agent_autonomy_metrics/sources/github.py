"""GitHub PR reviews and comments, read-only through the `gh` CLI (ADR-0007, ADR-0015, ADR-0031).

Only `gh api graphql` read queries run. Bodies are inspected for markers in
memory; bodies and logins are never kept (ADR-0012).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from ..collect import CollectContext, SourceResult
from ..config import SourceConfig
from ..model import (
    Comment,
    CommentKind,
    Finding,
    FindingOutcome,
    PrRecord,
    PrState,
    Severity,
)
from .common import to_utc

Runner = Callable[[List[str]], str]

SEARCH_PAGE = 100
BATCH_SIZE = 20
NESTED = 100

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_BUGBOT_BUG_ID_RE = re.compile(r"<!--\s*BUGBOT_BUG_ID:\s*([A-Za-z0-9-]+)\s*-->")
_SEVERITY_RE = re.compile(r"\*\*(Low|Medium|High) Severity\*\*")
_FIXED_RE = re.compile(r"^\s*Fixed in\s+`?([0-9a-f]{7,40})`?", re.IGNORECASE)
_MARKER_RE = re.compile(r"<!--\s*agent-authored(?P<rest>.*?)(?:-->|$)", re.DOTALL)
_AGENT_ID_RE = re.compile(r"^[a-z0-9-]+$")

SEARCH_QUERY = """query($q: String!, $after: String) {
  search(query: $q, type: ISSUE, first: %d, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { number repository { nameWithOwner } } }
  }
}""" % SEARCH_PAGE

_COMMENT_FIELDS = "databaseId createdAt body author { __typename }"
DETAIL_FRAGMENT = """fragment PrFields on PullRequest {
  number state createdAt closedAt mergedAt headRefName headRefOid
  comments(first: %(n)d) { pageInfo { hasNextPage } nodes { %(c)s } }
  reviews(first: %(n)d) { pageInfo { hasNextPage } nodes { databaseId createdAt submittedAt state body author { __typename } } }
  reviewThreads(first: %(n)d) { pageInfo { hasNextPage } nodes { isResolved
    comments(first: %(n)d) { pageInfo { hasNextPage } nodes { %(c)s state } } } }
}""" % {"n": NESTED, "c": _COMMENT_FIELDS}


class GhError(RuntimeError):
    pass


def default_runner(args: List[str]) -> str:
    """Run `gh` with `args`. A missing `gh` (FileNotFoundError) or a non-zero exit raises."""
    proc = subprocess.run(["gh"] + args, capture_output=True)
    if proc.returncode != 0:
        raise GhError(f"gh exited with {proc.returncode}")
    return proc.stdout.decode("utf-8", errors="replace")


def graphql(runner: Runner, query: str, variables: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    args = ["api", "graphql", "-f", "query=" + query]
    for name, value in (variables or {}).items():
        args += ["-f", f"{name}={value}"]
    try:
        payload = json.loads(runner(args))
    except ValueError as exc:
        raise GhError("gh returned invalid JSON") from exc
    if not isinstance(payload, dict) or payload.get("errors") or not isinstance(payload.get("data"), dict):
        raise GhError("GraphQL query failed")
    return payload["data"]


# --- listing --------------------------------------------------------------


def search_date(moment: datetime) -> str:
    """GitHub's documented search date syntax, `YYYY-MM-DDTHH:MM:SS+00:00`.
    Dropping the fraction rounds down, so the window never starts late."""
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def search_strings(owners: Sequence[str], since: datetime) -> List[str]:
    """Per allowlist entry: PRs updated since the window start, and every open PR (ADR-0021)."""
    out = []
    for entry in owners:
        qualifier = ("repo:" if "/" in entry else "user:") + entry
        out.append(f"is:pr {qualifier} updated:>={search_date(since)}")
        out.append(f"is:pr is:open {qualifier}")
    return out


def allowed(repository: str, owners: Sequence[str]) -> bool:
    owner = repository.split("/", 1)[0].lower()
    return any(entry.lower() in (owner, repository.lower()) for entry in owners)


SEARCH_RESULT_CAP = 1000  # GitHub search returns at most this many results per query


def list_prs(runner: Runner, owners: Sequence[str], since: datetime,
             truncated: Optional[List[str]] = None) -> List[Tuple[str, int]]:
    found: Dict[Tuple[str, int], None] = {}
    for q in search_strings(owners, since):
        after = None
        total = 0
        while True:
            variables = {"q": q}
            if after:
                variables["after"] = after
            search = graphql(runner, SEARCH_QUERY, variables).get("search") or {}
            if isinstance(search.get("issueCount"), int):
                total = search["issueCount"]
            for node in search.get("nodes") or []:
                repo = ((node or {}).get("repository") or {}).get("nameWithOwner")
                number = (node or {}).get("number")
                if (isinstance(repo, str) and _REPO_RE.match(repo) and isinstance(number, int)
                        and allowed(repo, owners)):
                    found[(repo, number)] = None
            info = search.get("pageInfo") or {}
            if not info.get("hasNextPage") or not info.get("endCursor"):
                break
            after = info["endCursor"]
        if total > SEARCH_RESULT_CAP and truncated is not None:
            truncated.append(f"search '{q}' matched {total} PRs; GitHub returns only {SEARCH_RESULT_CAP}")
    return sorted(found)


def detail_query(batch: Sequence[Tuple[str, int]]) -> str:
    parts = []
    for i, (repo, number) in enumerate(batch):
        owner, name = repo.split("/", 1)
        parts.append(f'  p{i}: repository(owner: "{owner}", name: "{name}") '
                     f"{{ pullRequest(number: {int(number)}) {{ ...PrFields }} }}")
    return "query {\n" + "\n".join(parts) + "\n}\n" + DETAIL_FRAGMENT


def fetch_details(runner: Runner, prs: Sequence[Tuple[str, int]]) -> Iterator[Tuple[str, Dict[str, Any]]]:
    for start in range(0, len(prs), BATCH_SIZE):
        batch = prs[start:start + BATCH_SIZE]
        data = graphql(runner, detail_query(batch))
        for i, (repo, _) in enumerate(batch):
            pr = (data.get(f"p{i}") or {}).get("pullRequest")
            if isinstance(pr, dict):
                yield repo, pr


# --- extraction -----------------------------------------------------------


def _nodes(connection: Any, truncated: List[str], what: str) -> List[Dict[str, Any]]:
    if not isinstance(connection, dict):
        return []
    if (connection.get("pageInfo") or {}).get("hasNextPage"):
        truncated.append(what)
    return [n for n in connection.get("nodes") or [] if isinstance(n, dict)]


def agent_marker(body: str) -> Tuple[bool, Optional[str]]:
    """ADR-0015: the prefix `<!-- agent-authored` anywhere; an id only if well formed."""
    m = _MARKER_RE.search(body)
    if m is None:
        return False, None
    rest = m.group("rest").strip()
    if rest.startswith(":"):
        candidate = rest[1:].strip()
        if _AGENT_ID_RE.match(candidate):
            return True, candidate
    return True, None


def _comment(node: Dict[str, Any], kind: CommentKind, review_state: Optional[str] = None) -> Optional[Comment]:
    body = node.get("body") or ""
    created = to_utc(node.get("createdAt"))
    if node.get("databaseId") is None or created is None:
        return None
    has_marker, agent_id = agent_marker(body)
    author = node.get("author") or {}
    return Comment(
        comment_id=str(node["databaseId"]), kind=kind, created_at=created, review_state=review_state,
        author_is_bot=author.get("__typename") == "Bot",
        is_bugbot="<!-- BUGBOT_REVIEW -->" in body or "<!-- BUGBOT_BUG_ID:" in body,
        has_agent_marker=has_marker, agent_id=agent_id)


def _finding(thread: Dict[str, Any], comments: List[Dict[str, Any]]) -> Optional[Finding]:
    for i, node in enumerate(comments):
        m = _BUGBOT_BUG_ID_RE.search(node.get("body") or "")
        created = to_utc(node.get("createdAt"))
        if m is None or created is None:
            continue
        sev = _SEVERITY_RE.search(node.get("body") or "")
        severity = Severity(sev.group(1).lower()) if sev else Severity.UNKNOWN
        fixes = sorted(t for t in (to_utc(r.get("createdAt")) for r in comments[i + 1:]
                                   if _FIXED_RE.match(r.get("body") or "")) if t is not None)
        if fixes:
            return Finding(m.group(1), severity, created, FindingOutcome.FIXED, fixes[0])
        outcome = FindingOutcome.DISMISSED if thread.get("isResolved") else FindingOutcome.OPEN
        return Finding(m.group(1), severity, created, outcome, None)
    return None


_OUTCOME_RANK = {FindingOutcome.OPEN: 0, FindingOutcome.DISMISSED: 1, FindingOutcome.FIXED: 2}


def _same_finding(a: Finding, b: Finding) -> Finding:
    """One Bugbot ID reported in several threads (for example, re-posted) is one
    finding: first reported at the earliest time, with the furthest outcome."""
    first = min(a.created_at, b.created_at)
    best = max((a, b), key=lambda f: (_OUTCOME_RANK[f.outcome], -(f.fixed_at or first).timestamp()))
    severity = a.severity if a.severity is not Severity.UNKNOWN else b.severity
    return Finding(a.bug_id, severity, first, best.outcome, best.fixed_at)


def pr_record(repository: str, node: Dict[str, Any], ctx: CollectContext,
              truncated: List[str]) -> Optional[PrRecord]:
    number = node.get("number")
    created = to_utc(node.get("createdAt"))
    state_name = str(node.get("state") or "").upper()
    if not isinstance(number, int) or created is None or state_name not in ("OPEN", "MERGED", "CLOSED"):
        return None
    state = PrState(state_name.lower())
    closed, merged = to_utc(node.get("closedAt")), to_utc(node.get("mergedAt"))
    if state is PrState.MERGED:
        merged = merged or closed
        closed = closed or merged
    elif state is PrState.CLOSED:
        merged = None
    else:
        closed = merged = None
    if state is not PrState.OPEN and closed is None:
        return None

    where = f"{repository}#{number}"
    # Issue comments, reviews and review comments number their IDs separately.
    comments: Dict[Tuple[CommentKind, str], Comment] = {}

    def add(comment: Optional[Comment]) -> None:
        if comment is not None:
            comments.setdefault((comment.kind, comment.comment_id), comment)

    for c in _nodes(node.get("comments"), truncated, where + " comments"):
        add(_comment(c, CommentKind.ISSUE_COMMENT))
    for r in _nodes(node.get("reviews"), truncated, where + " reviews"):
        if r.get("state") == "PENDING":
            continue  # a draft review is not posted yet
        if r.get("state") == "APPROVED" or (r.get("body") or "").strip():
            # A review is posted when submitted; createdAt is when its draft started.
            posted = dict(r, createdAt=r.get("submittedAt") or r.get("createdAt"))
            add(_comment(posted, CommentKind.REVIEW, review_state=r.get("state")))
    findings: Dict[str, Finding] = {}
    for thread in _nodes(node.get("reviewThreads"), truncated, where + " threads"):
        # Inline comments of an unsubmitted draft review aren't posted yet: neither
        # a comment nor a "Fixed in" reply.
        thread_comments = [c for c in _nodes(thread.get("comments"), truncated, where + " thread comments")
                           if c.get("state") != "PENDING"]
        for c in thread_comments:
            add(_comment(c, CommentKind.REVIEW_COMMENT))
        finding = _finding(thread, thread_comments)
        if finding is not None:
            known = findings.get(finding.bug_id)
            findings[finding.bug_id] = finding if known is None else _same_finding(known, finding)

    head_ref, head_oid = node.get("headRefName"), node.get("headRefOid")
    return PrRecord(
        host_label=ctx.host_label, repository=repository, number=number, collected_at=ctx.now, state=state,
        created_at=created, closed_at=closed, merged_at=merged,
        head_branch_hash=ctx.salt.hash_branch(head_ref) if isinstance(head_ref, str) and head_ref else None,
        head_sha=head_oid.lower() if isinstance(head_oid, str) and head_oid else None,
        comments=tuple(sorted(comments.values(), key=lambda c: (c.created_at, c.comment_id))),
        findings=tuple(sorted(findings.values(), key=lambda f: (f.created_at, f.bug_id))))


# --- entry points ---------------------------------------------------------


def read_with(source: SourceConfig, ctx: CollectContext, runner: Runner) -> SourceResult:
    truncated: List[str] = []
    prs = []
    for repository, node in fetch_details(runner, list_prs(runner, source.owners, ctx.since, truncated)):
        record = pr_record(repository, node, ctx, truncated)
        if record is not None:
            prs.append(record)
    if truncated:
        # Connections are bounded at NESTED items; later items are not read (docs/extraction.md).
        print(f"github: {len(truncated)} lists were cut short: nested connections hold more than {NESTED} "
              f"items, or a search matched more than {SEARCH_RESULT_CAP} PRs", file=sys.stderr)
    return SourceResult(prs=tuple(prs))


def read(source: SourceConfig, ctx: CollectContext) -> SourceResult:
    return read_with(source, ctx, default_runner)
