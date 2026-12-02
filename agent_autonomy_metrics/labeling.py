"""`label` and `label-eval`: stop-reason labels from a model on this machine (ADR-0045).

`label` runs on the central host after `merge`. For each eligible tree it
re-reads the stop's text from this host's own source stores, asks the local
model, and stores only the label. Text, prompts and replies stay in memory:
they are never written to a batch, a log, the report or any file, and the
terminal only gets counts.

`label-eval` runs a fixed synthetic set against the configured model and
prints accuracy per class, so a model can be retested on the same tasks.
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .config import Config, SourceConfig, SqliteOptions
from .label_store import LABELS_DB, StopLabel, copy_labels, labeled_trees, save_label
from .local_model import ModelError, ModelUnavailable
from .model import SourceKind, parse_time
from .sources.common import readonly_uri
from .stop_reasons import (
    LABELER_VERSION,
    SessionRow,
    Speaker,
    StopContext,
    StopReason,
    TreeStop,
    Utterance,
    parse_reply,
    prompt_messages,
    stop_context,
    tree_stops,
)

# A tree whose last Session ended this recently may still be running, so its stop is not final yet.
SETTLE = timedelta(hours=12)

ConversationReader = Callable[[SourceConfig, str, SqliteOptions], Optional[List[Utterance]]]
Complete = Callable[[List[Dict[str, str]]], str]


def labels_path(config: Config) -> Path:
    return config.state_dir / LABELS_DB


def ask_model(complete: Complete, context: StopContext) -> Tuple[StopReason, bool]:
    """The model's label, and whether its reply was valid. An invalid reply is `other`."""
    reason = parse_reply(complete(prompt_messages(context)))
    return (reason, True) if reason is not None else (StopReason.OTHER, False)


# --- label ---------------------------------------------------------------------------


@dataclass
class LabelRun:
    eligible: int = 0
    labeled: Counter = field(default_factory=Counter)
    invalid_replies: int = 0
    skipped: Counter = field(default_factory=Counter)
    model_errors: int = 0
    stopped_early: Optional[str] = None

    def lines(self) -> List[str]:
        out = [f"eligible trees: {self.eligible}",
               f"labeled: {sum(self.labeled.values())}" + "".join(
                   f", {r.value} {self.labeled[r]}" for r in StopReason if self.labeled[r]),
               f"invalid model replies (stored as other): {self.invalid_replies}",
               f"model errors (left unlabeled): {self.model_errors}"]
        out += [f"skipped, {why}: {n}" for why, n in sorted(self.skipped.items())]
        if self.stopped_early:
            out.append(f"stopped early: {self.stopped_early}")
        return out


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


def run_labeling(config: Config, db_path: Path, readers: Mapping[SourceKind, ConversationReader],
                 complete: Complete, now: datetime, log: Callable[[str], None]) -> LabelRun:
    """Label up to `max_trees_per_run` eligible trees, newest stop first, then refresh the merged store's copy."""
    store = labels_path(config)
    labeling = config.labeling
    stops = tree_stops(session_rows(db_path), config.host_label, set(labeling.exclude_source_labels),
                       labeled_trees(store, LABELER_VERSION), now - SETTLE)
    run = LabelRun(eligible=len(stops))
    # No copy fallback: a copy of a conversation database would put its text on disk (ADR-0028).
    sqlite = SqliteOptions(copy_fallback=False, allow_immutable=config.sqlite.allow_immutable)
    attempted = 0
    for stop in stops:
        if attempted >= labeling.max_trees_per_run:
            run.skipped["over max_trees_per_run"] += 1
            continue
        source = _local_source(config, stop)
        reader = readers.get(SourceKind(stop.source))
        if source is None or reader is None:
            run.skipped["no text reader for its source" if reader is None else "source not enabled here"] += 1
            continue
        try:
            utterances = reader(source, stop.native_id, sqlite)
        except Exception as exc:  # noqa: BLE001 - one unreadable store must not stop the run
            log(f"{source.display}: could not read ({type(exc).__name__})")
            run.skipped["source unreadable"] += 1
            continue
        context = stop_context(utterances or [])
        if context is None:
            run.skipped["no agent text found" if utterances is not None else "session not found"] += 1
            continue
        attempted += 1
        try:
            reason, valid = ask_model(complete, context)
        except ModelUnavailable as exc:
            run.stopped_early = f"model endpoint unavailable ({exc})"
            break
        except ModelError as exc:
            log(f"model error ({exc})")
            run.model_errors += 1
            continue
        run.invalid_replies += not valid
        run.labeled[reason] += 1
        save_label(store, StopLabel(stop.tree_key, LABELER_VERSION, reason, labeling.model, now))
    refresh_merged(db_path, store)
    return run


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
    context: StopContext


def load_eval_set(path: Path) -> List[EvalCase]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = []
    for raw in data["cases"]:
        utterances = [Utterance(Speaker(u["speaker"]), u["text"]) for u in raw["utterances"]]
        context = stop_context(utterances)
        if context is None:
            raise ValueError(f"eval case {raw['id']}: no agent message")
        cases.append(EvalCase(raw["id"], StopReason(raw["expected"]), context))
    return cases


@dataclass(frozen=True)
class EvalResult:
    per_class: Dict[StopReason, Tuple[int, int]]  # expected class -> (correct, cases)
    invalid_replies: int
    model_errors: int

    def lines(self) -> List[str]:
        out = []
        for reason, (correct, n) in sorted(self.per_class.items(), key=lambda kv: kv[0].value):
            out.append(f"{reason.value:<22} {correct}/{n}  {correct / n:.0%}")
        total = sum(n for _, n in self.per_class.values())
        right = sum(c for c, _ in self.per_class.values())
        out.append(f"{'overall':<22} {right}/{total}  {right / total:.0%}" if total else "no cases")
        out.append(f"invalid replies: {self.invalid_replies}, model errors: {self.model_errors}")
        return out


def run_eval(cases: Sequence[EvalCase], complete: Complete) -> EvalResult:
    tally: Dict[StopReason, List[int]] = {}
    invalid = errors = 0
    for case in cases:
        counts = tally.setdefault(case.expected, [0, 0])
        counts[1] += 1
        try:
            reason, valid = ask_model(complete, case.context)
        except ModelError:
            errors += 1
            continue
        invalid += not valid
        counts[0] += reason is case.expected
    return EvalResult({r: (c, n) for r, (c, n) in tally.items()}, invalid, errors)
