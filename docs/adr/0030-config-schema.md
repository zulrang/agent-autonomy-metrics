---
status: accepted
---
# Config schema v1

_Amended by ADR-0039, which adds the required `isolated` key, ADR-0043, which adds `orchestrator_prefixes` to `hermes` sources, and ADR-0045, which adds the optional `labeling` block._

The config is JSON (ADR-0018) with this shape:

```json
{
  "config_version": 1,
  "host_label": "workstation-a",
  "isolated": false,
  "privacy_level": "metadata",
  "backfill_days": 30,
  "lookback_days": 3,
  "destination_dir": "~/agent-autonomy-metrics/out",
  "state_dir": "~/agent-autonomy-metrics/state",
  "sources": [
    {"kind": "claude_code", "enabled": true},
    {"kind": "hermes", "label": "default", "enabled": true, "path": "~/.hermes/profiles/default/state.db"},
    {"kind": "hermes", "label": "work", "enabled": true, "path": "~/.hermes/profiles/work/state.db"},
    {"kind": "github", "enabled": false, "owners": ["example-org", "example-user/example-repo"]}
  ],
  "sqlite": {"copy_fallback": true, "allow_immutable": false}
}
```

## Fields

- **`host_label`** is a generic name the user picks. It is never derived from the machine's hostname.
- **`isolated`** is required. It says whether the host is isolated (ADR-0039).
- **`destination_dir`** is a local directory. Collectors only write locally, and the central host pulls from them (ADR-0020).
- **`state_dir`** holds the installation's salt and the source watermarks. It must not be inside `destination_dir`, so a pulled or copied output can never carry the salt.
- **`sources`** may contain several entries of the same `kind`, for example one per Hermes profile. Each is told apart by an optional `label`, which is required when a kind appears more than once.
- **`pull`** is present only on the central host (ADR-0036).
- **`path`** overrides the built-in per-OS default path for that kind.
- **Config location:** given by `--config`, or else the OS's standard user config directory.

## Validation

Unknown keys are an error, except `_comment`. Validation runs at load time and fails with the name of the bad field, so a typo can't silently disable a source.
