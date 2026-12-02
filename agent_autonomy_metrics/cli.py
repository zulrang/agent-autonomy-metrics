"""Command-line entry point. The one place that wires source readers to the collector."""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .batch import BatchError, batch_files, review_batches
from .collect import SourceReader, run_collect, stale_pull_warning, stderr_log
from .config import Config, ConfigError, HostKind, default_config_path, load_config
from .explain import explain
from .labeling import EVAL_SET, ConversationReader, labels_path, load_eval_set, run_eval, run_labeling
from .local_model import LocalModel, ModelUnavailable
from .merge import merge
from .metrics import build_report, load_store
from .model import SourceKind
from .privacy import SALT_FILE, SaltMissing
from .pull import pull_all
from .report import text_summary, write_report
from .sources import claude_code, codex, cursor_agent, github, hermes, t3_code
from .schedule import describe, runner_path, snippet

DB_NAME = "merged.sqlite"

# Explicit wiring: each source kind maps to the function that reads it.
READERS: Dict[SourceKind, SourceReader] = {
    SourceKind.CLAUDE_CODE: claude_code.read,
    SourceKind.T3_CODE: t3_code.read,
    SourceKind.CODEX: codex.read,
    SourceKind.CURSOR_AGENT: cursor_agent.read,
    SourceKind.GITHUB: github.read,
    SourceKind.HERMES: hermes.read,
}


# Sources whose text `label` can read back for a stop (ADR-0045). The others' trees are skipped.
CONVERSATIONS: Dict[SourceKind, ConversationReader] = {
    SourceKind.CLAUDE_CODE: claude_code.conversation,
    SourceKind.CODEX: codex.conversation,
    SourceKind.HERMES: hermes.conversation,
}


def default_db(config: Config) -> Path:
    return config.state_dir / DB_NAME


def cmd_collect(config: Config, args: argparse.Namespace) -> int:
    report = run_collect(config, READERS, log=stderr_log)
    failed = [s for s in report.sources if s.error]
    print(f"wrote {report.records} records to {report.batch}")
    for path in report.prune.confirmed if report.prune else ():
        print(f"pruned {path.name} (pulled and confirmed by the central host)")
    return 1 if failed else 0


def cmd_merge(config: Config, args: argparse.Namespace) -> int:
    db = Path(args.db) if args.db else default_db(config)
    sessions = merge(config.destination_dir, db, labels_path(config))
    print(f"merged {len(sessions)} sessions into {db}")
    return 0


def cmd_pull(config: Config, args: argparse.Namespace) -> int:
    if config.host_kind is not HostKind.CENTRAL:
        print("pull: only the central host pulls; this config has no pull section", file=sys.stderr)
        return 2
    status = 0
    for result in pull_all(config):
        if result.error:
            status = 1
            print(f"{result.host_label}: {result.error}", file=sys.stderr)
        print(f"{result.host_label}: pulled {len(result.copied)} batch files")
    return status


def cmd_print_schedule(config: Config, args: argparse.Namespace) -> int:
    print(snippet(config, platform=args.platform or sys.platform, python=args.python or sys.executable,
                  runner=runner_path(), config_path=str(Path(args.config_path).resolve())), end="")
    return 0


def cmd_status(config: Config, args: argparse.Namespace) -> int:
    print(describe(config))
    salt_ok = (config.state_dir / SALT_FILE).exists()
    print(f"salt: {'present' if salt_ok else 'missing'} in {config.state_dir}")
    own = [p for p in batch_files(config.destination_dir) if p.parent.name == config.host_label]
    print(f"batches on this host: {len(own)}")
    if config.host_kind is HostKind.MEMBER:
        review = review_batches(config.destination_dir, config.host_label, datetime.now(timezone.utc).date())
        print(f"pulled and confirmed, ready to prune: {len(review.confirmed)}")
        if review.stale_since is not None:
            print(stale_pull_warning(review))
            return 1
    else:
        print("this host keeps every batch (ADR-0040)")
    return 0 if salt_ok else 1


def cmd_report(config: Config, args: argparse.Namespace) -> int:
    db = Path(args.db) if args.db else default_db(config)
    if not db.exists():
        print(f"report: no merged store at {db}; run `merge` first", file=sys.stderr)
        return 2
    end = date.fromisoformat(args.end) if args.end else datetime.now(timezone.utc).date()
    report = build_report(load_store(db), config, end, args.days)
    out = Path(args.out) if args.out else config.state_dir / "report"
    write_report(report, db, out, args.by)
    print(text_summary(report), end="")
    print(f"wrote {out / 'report.html'} and CSVs")
    return 0


def cmd_explain(config: Config, args: argparse.Namespace) -> int:
    if config.host_kind is HostKind.MEMBER:
        review = review_batches(config.destination_dir, config.host_label, datetime.now(timezone.utc).date())
        if review.stale_since is not None:
            print(stale_pull_warning(review), file=sys.stderr)
    matches = explain(config, args.hash, READERS, log=stderr_log)
    if not matches:
        print(f"no ask on this host hashes to {args.hash} with this host's salt")
        return 1
    for text in matches:
        print(text)
        print("---")
    return 0


def cmd_label(config: Config, args: argparse.Namespace) -> int:
    if config.host_kind is not HostKind.CENTRAL:
        print("label: only the central host labels stop reasons (ADR-0045)", file=sys.stderr)
        return 2
    if not config.labeling.enabled:
        print("label: labeling is off; set labeling.enabled to true in the config (ADR-0045)", file=sys.stderr)
        return 2
    db = Path(args.db) if args.db else default_db(config)
    if not db.exists():
        print(f"label: no merged store at {db}; run `merge` first", file=sys.stderr)
        return 2
    model = LocalModel(config.labeling)
    run = run_labeling(config, db, CONVERSATIONS, model.complete, datetime.now(timezone.utc), stderr_log)
    for line in run.lines():
        print(line)
    return 1 if run.stopped_early or run.model_errors else 0


def cmd_label_eval(config: Config, args: argparse.Namespace) -> int:
    cases_path = Path(args.cases) if args.cases else EVAL_SET
    if not cases_path.is_file():
        print(f"label-eval: no evaluation set at {cases_path}; pass --cases", file=sys.stderr)
        return 2
    model = LocalModel(config.labeling)
    print(f"model {config.labeling.model} at {config.labeling.endpoint}, {cases_path.name}")
    try:
        result = run_eval(load_eval_set(cases_path), model.complete)
    except ModelUnavailable as exc:
        print(f"label-eval: model endpoint unavailable ({exc})", file=sys.stderr)
        return 1
    for line in result.lines():
        print(line)
    return 0


def cmd_run_daily(config: Config, args: argparse.Namespace) -> int:
    status = cmd_collect(config, args)
    if config.host_kind is HostKind.CENTRAL:
        status = max(status, cmd_pull(config, args))
    if config.host_kind is not HostKind.MEMBER:
        status = max(status, cmd_merge(config, args))
        status = max(status, cmd_report(config, args))
    return status


COMMANDS = {
    "collect": cmd_collect,
    "merge": cmd_merge,
    "pull": cmd_pull,
    "print-schedule": cmd_print_schedule,
    "run-daily": cmd_run_daily,
    "status": cmd_status,
    "report": cmd_report,
    "explain": cmd_explain,
    "label": cmd_label,
    "label-eval": cmd_label_eval,
}


def _report_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", help="database path (default: <state_dir>/merged.sqlite)")
    parser.add_argument("--out", help="output directory (default: <state_dir>/report)")
    parser.add_argument("--days", type=int, default=30, help="window length in days (default: 30)")
    parser.add_argument("--end", help="last day of the window, YYYY-MM-DD (default: today, UTC)")
    parser.add_argument("--by", choices=["all", "host", "source", "repository"], default="host",
                        help="split each item by this dimension in the HTML (default: host)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aam", description="Measure how often AI coding agents need a human.")
    parser.add_argument("--config", dest="config_path", default=None,
                        help=f"config file (default: {default_config_path()})")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("collect", help="read this host's sources and write today's batch")
    merge_p = sub.add_parser("merge", help="rebuild the SQLite store from all batches")
    merge_p.add_argument("--db", help="database path (default: <state_dir>/merged.sqlite)")
    sub.add_parser("pull", help="central host: copy member hosts' batches over SSH")
    sched = sub.add_parser("print-schedule", help="print the daily schedule snippet for this host")
    sched.add_argument("--python", help="interpreter path to schedule (default: this one)")
    sched.add_argument("--platform", choices=["linux", "darwin", "win32"], help="snippet for another OS")
    report_p = sub.add_parser("report", help="write the HTML report and CSVs from the merged store")
    _report_options(report_p)
    explain_p = sub.add_parser("explain", help="print the ask text behind a hash, from this host's sources only")
    explain_p.add_argument("hash", help="an ask hash from the report")
    label_p = sub.add_parser("label", help="central host: label why Session trees stopped, with a local model")
    label_p.add_argument("--db", help="database path (default: <state_dir>/merged.sqlite)")
    eval_p = sub.add_parser("label-eval", help="score the configured local model on the synthetic stop-reason set")
    eval_p.add_argument("--cases", help=f"evaluation set (default: {EVAL_SET.name} in tests/fixtures/stop_reasons)")
    sub.add_parser("status", help="show salt, batches and whether the central pull is keeping up")
    daily = sub.add_parser("run-daily", help="the scheduled job: what this host does each day")
    _report_options(daily)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(Path(args.config_path) if args.config_path else None)
        if args.config_path is None:
            args.config_path = str(default_config_path())
        return COMMANDS[args.command](config, args)
    except (ConfigError, SaltMissing, BatchError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
