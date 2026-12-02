"""`label` and `label-eval`: stop-reason labels from each session's own harness (ADR-0045).

`label` runs on the central host. For each tree whose last activity falls in
the labeling window, it asks the harness that ran the stop's session to fork
that session and answer one fixed question, then stores the label and the
token counts. aam never reads or sends session text: the harness already
holds the conversation and sends it only to the provider that handled it.
The reply is parsed in memory and dropped; the terminal gets counts only.

`label-eval` runs a fixed synthetic set through a chosen harness CLI and
prints accuracy per class, so a model can be retested on the same tasks.
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .config import Config, SourceConfig
from .label_store import LABELS_DB, StopLabel, copy_labels, labeled_at, save_label
from .labelers import LABELERS, HarnessMissing, Labeler, LabelerError, ResumeTarget, Runner, ask
from .model import SourceKind, parse_time
from .sources.common import readonly_uri
from .stop_reasons import (
    LABELER_VERSION,
    SessionRow,
    Speaker,
    StopReason,
    TreeStop,
    Utterance,
    Window,
    eval_prompt,
    parse_reply,
    resume_prompt,
    tree_stops,
)

TargetReader = Callable[[SourceConfig, str], Optional[ResumeTarget]]


def labels_path(config: Config) -> Path:
    return config.state_dir / LABELS_DB


@dataclass
class LabelRun:
    due: int = 0
    labeled: Counter = field(default_factory=Counter)
    invalid_replies: int = 0
    skipped: Counter = field(default_factory=Counter)
    harness_errors: int = 0
    cache_read_tokens: int = 0
    uncached_tokens: int = 0
    cost_usd: float = 0.0

    def lines(self) -> List[str]:
        out = [f"trees due: {self.due}",
               f"labeled: {sum(self.labeled.values())}" + "".join(
                   f", {r.value} {self.labeled[r]}" for r in StopReason if self.labeled[r]),
               f"invalid replies (stored as other): {self.invalid_replies}",
               f"harness errors (left unlabeled): {self.harness_errors}",
               f"input tokens: {self.cache_read_tokens} from cache, {self.uncached_tokens} not",
               f"reported cost: ${self.cost_usd:.4f}"]
        out += [f"skipped, {why}: {n}" for why, n in sorted(self.skipped.items())]
        return out

    @property
    def failed(self) -> bool:
        return bool(self.harness_errors or any(why.endswith("not runnable") for why in self.skipped))

    def count(self, reply_tokens: Tuple[Optional[int], ...], cost: Optional[float]) -> None:
        fresh, read, write = reply_tokens
        self.cache_read_tokens += read or 0
        self.uncached_tokens += (fresh or 0) + (write or 0)
        self.cost_usd += cost or 0.0


def session_rows(db_path: Path) -> List[SessionRow]:
    db = sqlite3.connect(readonly_uri(db_path), uri=True)
    try:
        rows = db.execute("SELECT session_key, tree_key, host_label, source, source_label, native_id, parent_key, "
                          "ended_at, assignment_responder, contributing_source_labels FROM sessions").fetchall()
    finally:
        db.close()
    return [SessionRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], parse_time(r[7]), r[8], tuple(json.loads(r[9])))
            for r in rows]


def _local_source(config: Config, stop: TreeStop) -> Optional[SourceConfig]:
    return next((s for s in config.enabled_sources
                 if s.kind.value == stop.source and s.label == stop.source_label), None)


def run_labeling(config: Config, db_path: Path, targets: Mapping[SourceKind, TargetReader], runner: Runner,
                 now: datetime, window: Window, log: Callable[[str], None]) -> LabelRun:
    """Label up to `max_trees_per_run` due trees, newest stop first, then refresh the merged store's copy."""
    store = labels_path(config)
    labeling = config.labeling
    stops = tree_stops(session_rows(db_path), config.host_label, {k.value for k in labeling.sources},
                       set(labeling.exclude_source_labels), labeled_at(store, LABELER_VERSION), window)
    run = LabelRun(due=len(stops))
    asked = 0
    missing: Dict[str, str] = {}  # harness -> why it can't run; its trees are skipped for the rest of the run
    for stop in stops:
        if asked >= labeling.max_trees_per_run:
            run.skipped["over max_trees_per_run"] += 1
            continue
        kind = SourceKind(stop.source)
        source, read_target = _local_source(config, stop), targets.get(kind)
        if source is None or read_target is None:
            run.skipped["source not enabled here"] += 1
            continue
        try:
            target = read_target(source, stop.native_id)
        except Exception as exc:  # noqa: BLE001 - one unreadable store must not stop the run
            log(f"{source.display}: could not read ({type(exc).__name__})")
            run.skipped["source unreadable"] += 1
            continue
        if target is None:
            run.skipped["session not found"] += 1
            continue
        if not target.cwd.is_dir():
            run.skipped["session directory gone"] += 1
            continue
        labeler = LABELERS[kind.value]
        if labeler.harness in missing:
            run.skipped[f"{labeler.command} not runnable"] += 1
            continue
        asked += 1
        try:
            reply = ask(labeler, labeler.resume_argv(target, resume_prompt()), target.cwd, runner,
                        labeling.timeout_seconds)
        except HarnessMissing as exc:
            missing[labeler.harness] = str(exc)
            log(str(exc))
            run.skipped[f"{labeler.command} not runnable"] += 1
            continue
        except LabelerError as exc:
            log(f"{source.display}: {exc}")
            run.harness_errors += 1
            continue
        reason = parse_reply(reply.text)
        run.invalid_replies += reason is None
        reason = reason or StopReason.OTHER
        run.labeled[reason] += 1
        run.count((reply.input_tokens, reply.cache_read_tokens, reply.cache_write_tokens), reply.cost_usd)
        save_label(store, StopLabel(stop.tree_key, LABELER_VERSION, reason, labeler.harness,
                                    target.model or reply.model, now, reply.input_tokens, reply.cache_read_tokens,
                                    reply.cache_write_tokens, reply.output_tokens, reply.cost_usd))
    refresh_merged(db_path, store)
    return run


def window_for(now: datetime, min_idle_minutes: int, max_age_minutes: int) -> Window:
    return Window(now - timedelta(minutes=max_age_minutes), now - timedelta(minutes=min_idle_minutes))


def refresh_merged(db_path: Path, store: Path) -> None:
    db = sqlite3.connect(str(db_path))
    try:
        copy_labels(db, store)
        db.commit()
    finally:
        db.close()


# --- label-eval --------------------------------------------------------------------


EVAL_SET = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "stop_reasons" / "eval_v1.json"


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    expected: StopReason
    utterances: Tuple[Utterance, ...]


def load_eval_set(path: Path) -> List[EvalCase]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = []
    for raw in data["cases"]:
        utterances = tuple(Utterance(Speaker(u["speaker"]), u["text"]) for u in raw["utterances"])
        if not any(u.speaker is Speaker.AGENT for u in utterances):
            raise ValueError(f"eval case {raw['id']}: no agent message")
        cases.append(EvalCase(raw["id"], StopReason(raw["expected"]), utterances))
    return cases


@dataclass(frozen=True)
class EvalResult:
    per_class: Dict[StopReason, Tuple[int, int]]  # expected class -> (correct, cases)
    invalid_replies: int
    harness_errors: int

    def lines(self) -> List[str]:
        out = []
        for reason, (correct, n) in sorted(self.per_class.items(), key=lambda kv: kv[0].value):
            out.append(f"{reason.value:<22} {correct}/{n}  {correct / n:.0%}")
        total = sum(n for _, n in self.per_class.values())
        right = sum(c for c, _ in self.per_class.values())
        out.append(f"{'overall':<22} {right}/{total}  {right / total:.0%}" if total else "no cases")
        out.append(f"invalid replies: {self.invalid_replies}, harness errors: {self.harness_errors}")
        return out


def run_eval(cases: Sequence[EvalCase], labeler: Labeler, model: Optional[str], runner: Runner,
             timeout: int) -> EvalResult:
    """Each case runs in a fresh, unsaved harness session in an empty temporary directory, so no project
    context, memory or rules file reaches the model. Only the synthetic case text is sent."""
    tally: Dict[StopReason, List[int]] = {}
    invalid = errors = 0
    with tempfile.TemporaryDirectory(prefix="aam-label-eval-") as scratch:
        for case in cases:
            counts = tally.setdefault(case.expected, [0, 0])
            counts[1] += 1
            try:
                reply = ask(labeler, labeler.fresh_argv(model, eval_prompt(case.utterances)), Path(scratch), runner,
                            timeout)
            except HarnessMissing:
                raise
            except LabelerError:
                errors += 1
                continue
            reason = parse_reply(reply.text)
            invalid += reason is None
            counts[0] += (reason or StopReason.OTHER) is case.expected
    return EvalResult({r: (c, n) for r, (c, n) in tally.items()}, invalid, errors)
