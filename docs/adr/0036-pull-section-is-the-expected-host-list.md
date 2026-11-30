---
status: accepted
---
# The central host's `pull` section lists the expected hosts

The central host's config (ADR-0030) gets a `pull` section, which is the single list of expected hosts:

```json
"pull": [
  {
    "host_label": "workstation-a",
    "ssh_target": "workstation-a.example",
    "remote_destination_dir": "~/agent-autonomy-metrics/out",
    "expected_sources": ["claude_code", "t3_code", "cursor_agent"]
  }
]
```

The puller (ADR-0020) and the coverage figure (ADR-0015, ADR-0027) both read this list, so they cannot drift apart. An isolated host has no `pull` section; its expected set is its own enabled `sources`. This keeps one config file per machine (ADR-0002).
