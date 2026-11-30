---
status: accepted
---
# The tool never installs its own schedule

The tool does not create cron jobs, systemd timers, launchd agents or scheduled tasks. It ships a documented snippet for each OS:

- **Linux:** a systemd user timer or cron.
- **macOS:** launchd.
- **Windows:** Task Scheduler, pointing at a fixed `python.exe` path.

A `print-schedule` command prints the snippet filled in for that host. Quietly creating scheduled tasks on an employer laptop would be overreach, and automating schedules per OS is easy to get wrong. The person stays in control of what runs.
