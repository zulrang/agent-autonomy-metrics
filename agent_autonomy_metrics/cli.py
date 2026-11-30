"""Command-line entry point. The one place that wires source readers to the collector."""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .batch import BatchError, batch_files, review_batches
from .collect import SourceReader, run_collect, stale_pull_warning, stderr_log
from .config import Config, ConfigError, HostKind, default_config_path, load_config
from .merge import merge
from .model import SourceKind
from .privacy import SALT_FILE, SaltMissing
from .pull import pull_all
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
    sessions = merge(config.destination_dir, db)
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


def cmd_run_daily(config: Config, args: argparse.Namespace) -> int:
    status = cmd_collect(config, args)
    if config.host_kind is HostKind.CENTRAL:
        status = max(status, cmd_pull(config, args))
    if config.host_kind is not HostKind.MEMBER:
        status = max(status, cmd_merge(config, args))
    return status


COMMANDS = {
    "collect": cmd_collect,
    "merge": cmd_merge,
    "pull": cmd_pull,
    "print-schedule": cmd_print_schedule,
    "run-daily": cmd_run_daily,
    "status": cmd_status,
}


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
    sub.add_parser("status", help="show salt, batches and whether the central pull is keeping up")
    daily = sub.add_parser("run-daily", help="the scheduled job: what this host does each day")
    daily.add_argument("--db", help=argparse.SUPPRESS)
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
