"""`print-schedule`: the daily schedule snippet for this host (ADR-0034).

The tool prints the snippet; the person installs it. Nothing here creates a
cron job, timer, launchd agent or scheduled task.
"""
from __future__ import annotations

from pathlib import Path

from .config import Config, HostKind

LAUNCHD_LABEL = "io.github.agent-autonomy-metrics.daily"
TASK_NAME = "agent-autonomy-metrics daily"
# Members collect first and the central host pulls later, so a pull never
# races a member's batch write (Windows refuses to replace an open file).
DAILY_HOUR = {HostKind.MEMBER: 3, HostKind.ISOLATED: 4, HostKind.CENTRAL: 5}


def _quote_posix(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _xml(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def describe(config: Config) -> str:
    steps = {
        HostKind.MEMBER: "collect (the central host pulls the batches)",
        HostKind.ISOLATED: "collect, merge, report (everything stays on this host)",
        HostKind.CENTRAL: "collect, pull, merge, report",
    }[config.host_kind]
    return f"Daily job for host {config.host_label!r} ({config.host_kind.value}): {steps}."


def snippet(config: Config, *, platform: str, python: str, runner: str, config_path: str) -> str:
    hour = DAILY_HOUR[config.host_kind]
    argv = [python, runner, "--config", config_path, "run-daily"]
    header = describe(config)
    if platform == "win32":
        quoted = " ".join(f'\\"{a}\\"' if " " in a else a for a in argv[1:])
        return "\n".join([
            f"REM {header}",
            "REM Run once in a Command Prompt. Uses a fixed python.exe path, not the Store stub.",
            f'schtasks /Create /TN "{TASK_NAME}" /SC DAILY /ST {hour:02d}:00 '
            f'/TR "\\"{python}\\" {quoted}"',
        ]) + "\n"
    if platform == "darwin":
        args = "\n".join(f"    <string>{_xml(a)}</string>" for a in argv)
        return "\n".join([
            f"<!-- {header} -->",
            f"<!-- Save as ~/Library/LaunchAgents/{LAUNCHD_LABEL}.plist, then run:",
            f"     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/{LAUNCHD_LABEL}.plist -->",
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
            '<plist version="1.0">',
            "<dict>",
            f"  <key>Label</key><string>{LAUNCHD_LABEL}</string>",
            "  <key>ProgramArguments</key>",
            "  <array>",
            args,
            "  </array>",
            "  <key>StartCalendarInterval</key>",
            f"  <dict><key>Hour</key><integer>{hour}</integer><key>Minute</key><integer>0</integer></dict>",
            "</dict>",
            "</plist>",
        ]) + "\n"
    command = " ".join(_quote_posix(a) for a in argv)
    return "\n".join([
        f"# {header}",
        "# Option 1: systemd user timer. Save the two units below, then run:",
        "#   systemctl --user daemon-reload && systemctl --user enable --now agent-autonomy-metrics.timer",
        "# ~/.config/systemd/user/agent-autonomy-metrics.service",
        "[Unit]",
        "Description=agent-autonomy-metrics daily run",
        "",
        "[Service]",
        "Type=oneshot",
        f"ExecStart={command}",
        "",
        "# ~/.config/systemd/user/agent-autonomy-metrics.timer",
        "[Unit]",
        "Description=agent-autonomy-metrics daily run",
        "",
        "[Timer]",
        f"OnCalendar=*-*-* {hour:02d}:00:00",
        "Persistent=true",
        "",
        "[Install]",
        "WantedBy=timers.target",
        "",
        "# Option 2: cron. Add this line with `crontab -e`:",
        f"# 0 {hour} * * * {command}",
    ]) + "\n"


def runner_path() -> str:
    return str(Path(__file__).resolve().parent.parent / "aam.py")

