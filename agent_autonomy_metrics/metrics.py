"""The ten v1 report items (ADR-0027), stop reasons (ADR-0045) and turn waits (ADR-0046), computed from the merged store.

Loading reads the SQLite store once into plain rows. Everything after that
is pure: each item is a function from rows to `MetricRow`s, bucketed by week
(weeks start on Monday) and split by host, source or repository.
"""
from __future__ import annotations

import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple, TypeVar

from .config import Config, HostKind
from .model import SourceKind, parse_time
from .stop_reasons import LABELER_VERSION, StopReason
from .sources.common import readonly_uri

T = TypeVar("T")

DIMENSIONS = ("all", "host", "source", "repository")
HUMAN = "human"
INTERVENTION_KINDS = ("answer", "steer", "interrupt", "follow_up", "permission")
RESPONDERS = ("human", "orchestrator", "automated", "unknown")


# --- rows loaded from the store -----------------------------------------


@dataclass(frozen=True)
class Tree:
    key: str
    host: str
    source: str
    repository: str
    started_at: datetime
    assignment_responder: Optional[str]
    empty: bool  # no Session in it recorded an input, an event, a turn or a tool call (docs/metrics.md)

    def group(self, dimension: str) -> str:
        return {"all": "all", "host": self.host, "source": self.source, "repository": self.repository}[dimension]


@dataclass(frozen=True)
class SessionRow:
    key: str
    tree_key: str
    started_at: datetime
    salt_epoch: str
    repository: str
    errors: int
    end_reason: Optional[str]
    cost_usd: Optional[float]
    tokens: int


@dataclass(frozen=True)
class Count:
    tree_key: str
    family: str
    kind: str
    responder: str
    n: int


@dataclass(frozen=True)
class EventRow:
    tree_key: str
    at: datetime
    kind: str
    subkind: Optional[str]
    responder: Optional[str]
    text_hash: Optional[str]
    resolved_at: Optional[datetime]


@dataclass(frozen=True)
class TurnRow:
    tree_key: str
    started_at: datetime
    ended_at: datetime
    tool_calls: int
    inference_seconds: Optional[float] = None  # None: the source could not time the turn (ADR-0046)
    tool_seconds: Optional[float] = None


@dataclass(frozen=True)
class FindingRow:
    repository: str
    host: str
    created_at: datetime
    severity: str
    outcome: str
    fixed_at: Optional[datetime]


@dataclass(frozen=True)
class CommentRow:
    repository: str
    host: str
    created_at: datetime
    attribution: Optional[str]


@dataclass(frozen=True)
class RunRow:
    host: str
    kind: str
    since: datetime
    collected_at: datetime
    ok: bool


@dataclass(frozen=True)
class Store:
    trees: Dict[str, Tree]
    sessions: Tuple[SessionRow, ...]
    counts: Tuple[Count, ...]
    events: Tuple[EventRow, ...]
    turns: Tuple[TurnRow, ...]
    findings: Tuple[FindingRow, ...]
    comments: Tuple[CommentRow, ...]
    runs: Tuple[RunRow, ...]
    stop_labels: Dict[str, StopReason] = field(default_factory=dict)  # tree key -> label at this LABELER_VERSION


def _t(value: Optional[str]) -> Optional[datetime]:
    return None if value is None else parse_time(value)


def load_store(db_path: Path) -> Store:
    db = sqlite3.connect(readonly_uri(db_path), uri=True)
    try:
        q = lambda sql: db.execute(sql).fetchall()
        sessions = {r[0]: r for r in q(
            "SELECT session_key, tree_key, host_label, source, repository, started_at, assignment_responder, "
            "salt_epoch, errors, end_reason, cost_usd, input_tokens + output_tokens, turns, tool_calls "
            "FROM sessions")}
        counted = {r[0] for r in q("SELECT DISTINCT session_key FROM session_counts")}
        busy_trees = {r[1] for k, r in sessions.items() if r[6] is not None or r[12] or r[13] or k in counted}
        trees = {}
        for key, tree_key, host, source, repo, started, assignment, *_ in sessions.values():
            if key == tree_key:
                trees[key] = Tree(key, host, source, repo or "unknown", parse_time(started), assignment,
                                  empty=key not in busy_trees)
        tree_of = {k: r[1] for k, r in sessions.items()}
        # A store merged before schema version 3 has no wait columns; `merge` rebuilds it with them.
        timed = any(r[1] == "inference_seconds" for r in q("PRAGMA table_info(turns)"))
        wait_columns = "inference_seconds, tool_seconds" if timed else "NULL, NULL"
        return Store(
            trees=trees,
            sessions=tuple(SessionRow(k, r[1], parse_time(r[5]), r[7], r[4] or "unknown", r[8], r[9], r[10], r[11])
                           for k, r in sessions.items()),
            counts=tuple(Count(tree_of[r[0]], r[1], r[2], r[3], r[4]) for r in q(
                "SELECT session_key, family, kind, responder, n FROM session_counts")),
            events=tuple(EventRow(tree_of[r[0]], parse_time(r[1]), r[2], r[3], r[4], r[5], _t(r[6])) for r in q(
                "SELECT session_key, at, kind, subkind, responder, text_hash, resolved_at FROM events "
                "ORDER BY at, session_key, seq")),
            turns=tuple(TurnRow(tree_of[r[0]], parse_time(r[1]), parse_time(r[2]), r[3], r[4], r[5]) for r in q(
                f"SELECT session_key, started_at, ended_at, tool_calls, {wait_columns} "
                "FROM turns ORDER BY started_at")),
            findings=tuple(FindingRow(r[0], r[1], parse_time(r[2]), r[3], r[4], _t(r[5])) for r in q(
                "SELECT p.repository, p.host_label, f.created_at, f.severity, f.outcome, f.fixed_at "
                "FROM findings f JOIN prs p USING (pr_key)")),
            comments=tuple(CommentRow(r[0], r[1], parse_time(r[2]), r[3]) for r in q(
                "SELECT p.repository, p.host_label, c.created_at, c.attribution FROM comments c "
                "JOIN prs p USING (pr_key) WHERE c.author_is_bot = 0")),
            runs=tuple(RunRow(r[0], r[1], parse_time(r[2]), parse_time(r[3]), r[4] == "ok") for r in q(
                "SELECT host_label, kind, since, collected_at, status FROM runs")),
            # A store merged before labeling existed has no table; `merge` rebuilds it with one.
            stop_labels={r[0]: StopReason(r[1]) for r in db.execute(
                "SELECT tree_key, reason FROM stop_labels WHERE labeler_version = ?", (LABELER_VERSION,))
            } if q("SELECT 1 FROM sqlite_master WHERE name = 'stop_labels'") else {},
        )
    finally:
        db.close()


# --- shared helpers ----------------------------------------------------------


@dataclass(frozen=True)
class Window:
    start: date
    end: date

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment.date() <= self.end

    def weeks(self) -> List[date]:
        first = week_of(self.start)
        return [first + timedelta(weeks=i) for i in range((week_of(self.end) - first).days // 7 + 1)]


def week_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


@dataclass(frozen=True)
class MetricRow:
    item: int
    week: date
    dimension: str
    group: str
    measure: str
    value: Optional[float]


def median(values: Sequence[float]) -> Optional[float]:
    return float(statistics.median(values)) if values else None


def p90(values: Sequence[float]) -> Optional[float]:
    """Nearest-rank 90th percentile."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, -(-9 * len(ordered) // 10))
    return float(ordered[rank - 1])


def _emit(item: int, buckets: Dict[Tuple[date, str, str], Dict[str, Optional[float]]]) -> List[MetricRow]:
    rows = []
    for (week, dimension, group), measures in sorted(buckets.items()):
        for measure, value in sorted(measures.items()):
            rows.append(MetricRow(item, week, dimension, group, measure, value))
    return rows


def _by_tree_week(store: Store, window: Window) -> Dict[str, Tuple[Tree, date]]:
    """The window's Session trees that did something; empty trees count only toward item 10."""
    return {k: (t, week_of(t.started_at.date())) for k, t in store.trees.items()
            if not t.empty and window.contains(t.started_at)}


def _grouped(items: Iterable[Tuple[Tree, date, T]]) -> Dict[Tuple[date, str, str], List[T]]:
    out: Dict[Tuple[date, str, str], List[T]] = defaultdict(list)
    for tree, week, value in items:
        for dimension in DIMENSIONS:
            out[(week, dimension, tree.group(dimension))].append(value)
    return out


# --- item 1: human interventions per Session tree ---------------------------


def human_interventions(store: Store, window: Window) -> List[MetricRow]:
    trees = _by_tree_week(store, window)
    per_tree: Dict[str, Dict[str, int]] = {k: dict.fromkeys(INTERVENTION_KINDS, 0) for k in trees}
    for c in store.counts:
        if c.tree_key not in per_tree or c.responder != HUMAN:
            continue
        if c.family == "intervention":
            per_tree[c.tree_key][c.kind] += c.n
        elif c.family == "permission_request":
            per_tree[c.tree_key]["permission"] += c.n
    groups = _grouped((tree, week, per_tree[key]) for key, (tree, week) in trees.items())
    buckets = {}
    for bucket, counts in groups.items():
        n = len(counts)
        measures: Dict[str, Optional[float]] = {"trees": float(n)}
        for kind in INTERVENTION_KINDS:
            measures[f"per_tree.{kind}"] = sum(c[kind] for c in counts) / n
        measures["per_tree.total"] = sum(sum(c.values()) for c in counts) / n
        buckets[bucket] = measures
    return _emit(1, buckets)


# --- items 2 and 3: autonomous runs and human latency (ADR-0024) -------------


@dataclass(frozen=True)
class AutonomousRun:
    tree_key: str
    started_at: datetime
    ended_at: datetime
    active_seconds: float
    turns: int
    tool_calls: int


@dataclass(frozen=True)
class Wait:
    tree_key: str
    stopped_at: datetime
    resolved_at: datetime

    @property
    def seconds(self) -> float:
        return (self.resolved_at - self.stopped_at).total_seconds()


RESOLVING_INTERVENTIONS = {"answer", "follow_up"}


def runs_and_waits(tree_key: str, events: Sequence[EventRow],
                   turns: Sequence[TurnRow]) -> Tuple[List[AutonomousRun], List[Wait]]:
    """Split a Session tree into autonomous runs and the human waits between them.

    A run starts at a human input: the first human Assignment or a human
    Intervention, a steer included when no run is open. It ends at the next Stop that only a human resolved:
    - before a human answer or follow-up, or a later human Assignment such as
      a resumed conversation: at the end of the last turn before that input;
    - at a human permission decision: at the request;
    - at a human interrupt: at the interrupt, with no wait.
    Stops an orchestrator or a rule resolved, and steers, don't end a run.
    """
    runs: List[AutonomousRun] = []
    waits: List[Wait] = []
    start: Optional[datetime] = None
    started_once = False

    counted: Set[int] = set()
    floor: Optional[datetime] = None  # end of the last run or interrupt: no wait starts before it

    def close(begin: datetime, end: datetime) -> None:
        """Active time is clipped to the run. A turn's count and tool calls go to the
        first run whose span holds its start, bounds included, so a turn split by a
        mid-turn Stop counts once and a zero-length turn still lands in a run."""
        started = [i for i, t in enumerate(turns) if i not in counted and begin <= t.started_at <= end]
        nonlocal floor
        floor = end if floor is None else max(floor, end)
        if end <= begin and not started:
            return
        counted.update(started)
        active = sum(max(0.0, (min(t.ended_at, end) - max(t.started_at, begin)).total_seconds()) for t in turns)
        runs.append(AutonomousRun(tree_key, begin, end, active, len(started),
                                  sum(turns[i].tool_calls for i in started)))

    def stop_and_resume(stopped_at: datetime, resolved_at: datetime) -> None:
        nonlocal start
        if start is not None:
            stopped_at = max(stopped_at, start)  # the agent can't yield before the run it ends began
            close(start, stopped_at)
        elif floor is not None:
            stopped_at = max(stopped_at, floor)  # time already inside a run is never also a wait
        resumed_at = max(stopped_at, resolved_at)  # input typed while a prompt is open waits for the decision
        waits.append(Wait(tree_key, stopped_at, resumed_at))
        start = resumed_at

    def last_turn_end(before: datetime) -> datetime:
        """The end of the last turn that started before this input; a turn the input
        itself starts doesn't count."""
        ends = [t.ended_at for t in turns if t.started_at < before and t.ended_at <= before]
        return max(ends) if ends else before

    for e in sorted((e for e in events if e.responder == HUMAN), key=lambda e: e.at):
        if e.kind == "assignment" and not started_once:
            start, started_once = e.at, True
        elif e.kind == "assignment" or (e.kind == "intervention" and e.subkind in RESOLVING_INTERVENTIONS):
            started_once = True
            stop_and_resume(last_turn_end(e.at), e.at)
        elif e.kind == "intervention" and e.subkind == "interrupt":
            if start is not None:
                close(start, e.at)
            floor = e.at if floor is None else max(floor, e.at)
            start = None
        elif e.kind == "intervention" and start is None:
            start, started_once = e.at, True  # a human steer resolves no Stop but starts a run
        elif e.kind == "permission_request":
            stop_and_resume(e.at, e.resolved_at or e.at)
    if start is not None:
        tail = [t.ended_at for t in turns if t.ended_at >= start]
        if tail:
            close(start, max(tail))
    return runs, waits


def _tree_activity(store: Store) -> Tuple[Dict[str, List[EventRow]], Dict[str, List[TurnRow]]]:
    events: Dict[str, List[EventRow]] = defaultdict(list)
    turns: Dict[str, List[TurnRow]] = defaultdict(list)
    for e in store.events:
        events[e.tree_key].append(e)
    for t in store.turns:
        turns[t.tree_key].append(t)
    return events, turns


def autonomous_runs(store: Store, window: Window) -> List[MetricRow]:
    events, turns = _tree_activity(store)
    items = []
    for key, tree in store.trees.items():
        runs, _ = runs_and_waits(key, events.get(key, []), turns.get(key, []))
        items.extend((tree, week_of(r.started_at.date()), r) for r in runs if window.contains(r.started_at))
    buckets = {}
    for bucket, runs in _grouped(items).items():
        wall = [(r.ended_at - r.started_at).total_seconds() for r in runs]
        active = [r.active_seconds for r in runs]
        buckets[bucket] = {
            "runs": float(len(runs)),
            "wall_seconds.median": median(wall), "wall_seconds.p90": p90(wall),
            "active_seconds.median": median(active), "active_seconds.p90": p90(active),
            "turns.median": median([r.turns for r in runs]),
            "tool_calls.median": median([r.tool_calls for r in runs]),
        }
    return _emit(2, buckets)


def human_latency(store: Store, window: Window) -> List[MetricRow]:
    events, turns = _tree_activity(store)
    items = []
    for key, tree in store.trees.items():
        _, waits = runs_and_waits(key, events.get(key, []), turns.get(key, []))
        items.extend((tree, week_of(w.resolved_at.date()), w.seconds) for w in waits if window.contains(w.resolved_at))
    buckets = {}
    for bucket, seconds in _grouped(items).items():
        values = [float(x) for x in seconds]
        buckets[bucket] = {"waits": float(len(values)), "seconds.median": median(values), "seconds.p90": p90(values)}
    return _emit(3, buckets)


# --- item 4: asks and permission requests by responder -------------------------


def asks_and_permissions(store: Store, window: Window) -> List[MetricRow]:
    trees = _by_tree_week(store, window)
    per_tree: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for c in store.counts:
        if c.tree_key in trees and c.family in ("ask", "permission_request"):
            name = "ask" if c.family == "ask" else "permission"
            per_tree[c.tree_key][f"{name}.{c.responder}"] += c.n
            if c.family == "ask":
                per_tree[c.tree_key][f"ask.{c.kind}.{c.responder}"] += c.n
    groups = _grouped((tree, week, per_tree[key]) for key, (tree, week) in trees.items())
    buckets = {}
    for bucket, counts in groups.items():
        measures: Dict[str, Optional[float]] = {}
        for name in ("ask", "permission"):
            for responder in RESPONDERS:
                measures[f"{name}.{responder}"] = float(sum(c.get(f"{name}.{responder}", 0) for c in counts))
        for counter in counts:
            for key in counter:
                if key.count(".") == 2:
                    measures[key] = measures.get(key, 0.0) + counter[key]
        buckets[bucket] = measures
    return _emit(4, buckets)


# --- item 5: Assignments by responder -------------------------------------------


def assignments(store: Store, window: Window) -> List[MetricRow]:
    trees = _by_tree_week(store, window)
    groups = _grouped((tree, week, tree.assignment_responder or "unknown") for tree, week in trees.values())
    return _emit(5, {bucket: {f"assignment.{r}": float(responders.count(r)) for r in RESPONDERS}
                     for bucket, responders in groups.items()})


# --- item 6: recurring decisions (ADR-0025) ---------------------------------------


@dataclass(frozen=True)
class RecurringDecision:
    text_hash: str
    repository: str
    salt_epoch: str
    trees: int
    asks: int


def recurring_decisions(store: Store, window: Window, top: int = 10) -> Tuple[List[RecurringDecision], int]:
    """Asks matching asks in other Session trees of the same repository within the
    window and the same recurrence epoch, and the number of repeat asks
    (an ask matching an earlier ask in its own tree)."""
    session_of = {s.tree_key: s for s in store.sessions if s.key == s.tree_key}
    seen: Dict[Tuple[str, str, str], Set[str]] = defaultdict(set)
    totals: Dict[Tuple[str, str, str], int] = defaultdict(int)
    per_tree: Dict[Tuple[str, str], int] = defaultdict(int)
    repeats = 0
    for e in store.events:
        if e.kind != "ask" or e.text_hash is None or not window.contains(e.at) or e.tree_key not in session_of:
            continue
        per_tree[(e.tree_key, e.text_hash)] += 1
        if per_tree[(e.tree_key, e.text_hash)] > 1:
            repeats += 1
        root = session_of[e.tree_key]
        if root.repository == "unknown":
            continue  # without a repository there is no "same repository" to match within (ADR-0025)
        key = (e.text_hash, root.repository, root.salt_epoch)
        seen[key].add(e.tree_key)
        totals[key] += 1
    found = [RecurringDecision(h, repo, epoch, len(trees), totals[(h, repo, epoch)])
             for (h, repo, epoch), trees in seen.items() if len(trees) > 1]
    found.sort(key=lambda d: (-d.trees, -d.asks, d.repository, d.text_hash))
    return found[:top], repeats


# --- item 7: Bugbot findings ------------------------------------------------------


def _pr_grouped(items: Iterable[Tuple[str, str, date, T]]) -> Dict[Tuple[date, str, str], List[T]]:
    out: Dict[Tuple[date, str, str], List[T]] = defaultdict(list)
    for repository, host, week, value in items:
        for dimension, group in (("all", "all"), ("host", host), ("source", SourceKind.GITHUB.value),
                                 ("repository", repository)):
            out[(week, dimension, group)].append(value)
    return out


def bugbot_findings(store: Store, window: Window) -> List[MetricRow]:
    groups = _pr_grouped((f.repository, f.host, week_of(f.created_at.date()), f)
                         for f in store.findings if window.contains(f.created_at))
    buckets = {}
    for bucket, findings in groups.items():
        measures: Dict[str, Optional[float]] = {"findings": float(len(findings))}
        for severity in ("low", "medium", "high", "unknown"):
            measures[f"severity.{severity}"] = float(sum(f.severity == severity for f in findings))
        for outcome in ("fixed", "dismissed", "open"):
            measures[f"outcome.{outcome}"] = float(sum(f.outcome == outcome for f in findings))
        fixes = [(f.fixed_at - f.created_at).total_seconds() for f in findings if f.fixed_at]
        measures["time_to_fix_seconds.median"] = median(fixes)
        buckets[bucket] = measures
    return _emit(7, buckets)


# --- item 8: human share of PR comments, with coverage (ADR-0015) ------------------


@dataclass(frozen=True)
class Expected:
    host: str
    kind: str


def expected_sources(config: Config) -> Tuple[Expected, ...]:
    """The expected (host, source) pairs (ADR-0036). On the central host: every
    pulled host's expected sources plus its own enabled sources. On any other
    host: its own enabled sources."""
    own = {Expected(config.host_label, s.kind.value) for s in config.enabled_sources}
    if config.host_kind is HostKind.CENTRAL:
        own |= {Expected(p.host_label, k.value) for p in config.pull for k in p.expected_sources}
    return tuple(sorted(own, key=lambda e: (e.host, e.kind)))


def coverage(store: Store, expected: Sequence[Expected], days: Sequence[date]) -> Optional[float]:
    """Share of expected (host, source) pairs, day by day, that a successful run covered."""
    if not expected or not days:
        return None
    covered = 0
    for pair in expected:
        spans = [(r.since.date(), r.collected_at.date()) for r in store.runs
                 if r.ok and r.host == pair.host and r.kind == pair.kind]
        covered += sum(any(a <= d <= b for a, b in spans) for d in days)
    return covered / (len(expected) * len(days))


def comment_share(store: Store, window: Window, expected: Sequence[Expected]) -> List[MetricRow]:
    groups = _pr_grouped((c.repository, c.host, week_of(c.created_at.date()), c)
                         for c in store.comments if window.contains(c.created_at))
    buckets = {}
    for (week, dimension, group), comments in groups.items():
        days = [d for d in (week + timedelta(days=i) for i in range(7)) if window.start <= d <= window.end]
        human = sum(c.attribution == "human" for c in comments)
        buckets[(week, dimension, group)] = {
            "comments": float(len(comments)),
            "human_inferred": float(human),
            "agent": float(len(comments) - human),
            "human_share_upper_bound": human / len(comments),
            "coverage": coverage(store, expected, days),
        }
    return _emit(8, buckets)


# --- item 9: cost and tokens per Session tree (ADR-0026) ---------------------------


def cost_and_tokens(store: Store, window: Window) -> List[MetricRow]:
    trees = _by_tree_week(store, window)
    cost: Dict[str, float] = defaultdict(float)
    tokens: Dict[str, int] = defaultdict(int)
    for s in store.sessions:
        if s.tree_key in trees:
            cost[s.tree_key] += s.cost_usd or 0.0
            tokens[s.tree_key] += s.tokens
    groups = _grouped((tree, week, (cost[key], tokens[key])) for key, (tree, week) in trees.items())
    buckets = {}
    for bucket, values in groups.items():
        n = len(values)
        total_cost = sum(v[0] for v in values)
        total_tokens = sum(v[1] for v in values)
        buckets[bucket] = {"trees": float(n), "cost_usd.total": total_cost, "cost_usd.per_tree": total_cost / n,
                           "tokens.total": float(total_tokens), "tokens.per_tree": total_tokens / n}
    return _emit(9, buckets)


# --- item 10: errors and end reasons ------------------------------------------------


def errors_and_end_reasons(store: Store, window: Window) -> List[MetricRow]:
    items = []
    for s in store.sessions:
        tree = store.trees.get(s.tree_key)
        if tree is not None and window.contains(s.started_at):
            items.append((tree, week_of(s.started_at.date()), s))
    buckets = {}
    for bucket, sessions in _grouped(items).items():
        measures: Dict[str, Optional[float]] = {
            "sessions": float(len(sessions)),
            "errors": float(sum(s.errors for s in sessions)),
        }
        for s in sessions:
            if s.end_reason:
                key = f"end_reason.{s.end_reason}"
                measures[key] = (measures.get(key) or 0.0) + 1
        buckets[bucket] = measures
    return _emit(10, buckets)


# --- item 11: why Session trees stop (ADR-0045) -------------------------------------


def stop_reasons(store: Store, window: Window) -> List[MetricRow]:
    """Labeled trees by their tree's start week: `labeled` (n) and `stop.<reason>` counts. No labels, no rows."""
    trees = _by_tree_week(store, window)
    labeled = ((tree, week, store.stop_labels[key]) for key, (tree, week) in trees.items()
               if key in store.stop_labels)
    buckets = {}
    for bucket, reasons in _grouped(labeled).items():
        measures: Dict[str, Optional[float]] = {"labeled": float(len(reasons))}
        for reason in reasons:
            measures[f"stop.{reason.value}"] = (measures.get(f"stop.{reason.value}") or 0.0) + 1
        buckets[bucket] = measures
    return _emit(11, buckets)


# --- item 12: inference and tool waits (ADR-0046) ------------------------------------


def inference_and_tool_waits(store: Store, window: Window) -> List[MetricRow]:
    """Turns by their start week, split by the turn's tree root. `timed_turns` counts the turns a source
    could time; the seconds and the share come from those alone."""
    items = [(store.trees[t.tree_key], week_of(t.started_at.date()), t) for t in store.turns
             if window.contains(t.started_at) and t.tree_key in store.trees]
    buckets = {}
    for bucket, turns in _grouped(items).items():
        timed = [t for t in turns if t.inference_seconds is not None and t.tool_seconds is not None]
        inference = sum(t.inference_seconds for t in timed)
        tool = sum(t.tool_seconds for t in timed)
        buckets[bucket] = {
            "turns": float(len(turns)), "timed_turns": float(len(timed)),
            "inference_seconds": inference, "tool_seconds": tool,
            "inference_share": inference / (inference + tool) if inference + tool > 0 else None,
        }
    return _emit(12, buckets)


# --- all items -----------------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    window: Window
    rows: Tuple[MetricRow, ...]
    recurring: Tuple[RecurringDecision, ...]
    repeat_asks: int
    coverage: Optional[float]


def build_report(store: Store, config: Config, end: date, days: int = 30) -> Report:
    window = Window(end - timedelta(days=days - 1), end)
    expected = expected_sources(config)
    items: List[Callable[[], List[MetricRow]]] = [
        lambda: human_interventions(store, window),
        lambda: autonomous_runs(store, window),
        lambda: human_latency(store, window),
        lambda: asks_and_permissions(store, window),
        lambda: assignments(store, window),
        lambda: bugbot_findings(store, window),
        lambda: comment_share(store, window, expected),
        lambda: cost_and_tokens(store, window),
        lambda: errors_and_end_reasons(store, window),
        lambda: stop_reasons(store, window),
        lambda: inference_and_tool_waits(store, window),
    ]
    rows = [row for item in items for row in item()]
    recurring, repeats = recurring_decisions(store, window)
    all_days = [window.start + timedelta(days=i) for i in range(days)]
    return Report(window, tuple(rows), tuple(recurring), repeats, coverage(store, expected, all_days))
