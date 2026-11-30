---
status: accepted
decided: by the build coordinator, 2026-11-29; owner reviews at merge
---
# The config says whether a host is isolated

This amends the config schema in ADR-0030.

Config schema v1 had no field that told a collector whether its host is isolated. Two decisions depend on it: which salt a host may use (ADR-0035) and whether it may delete batches (ADR-0037, ADR-0040). The config therefore gets a required boolean key, `isolated`.

The kind of host follows from `isolated` and `pull`:

| `isolated` | `pull` section | Host kind | Salt | Batches |
| --- | --- | --- | --- | --- |
| `true` | not allowed | isolated | generates its own on first run | keeps all |
| `false` | present | central | generates the shared salt on first run | keeps all |
| `false` | absent | member | must use the central host's salt; fails with a setup message if it is missing, and never generates one | deletes only after a pull receipt (ADR-0040) |

## Consequences

- `isolated` is required, so leaving it out is a config error rather than a silent default.
- An isolated host with a `pull` section is a config error, because its data never leaves it (ADR-0006).
- A member host with an enabled `github` source is a config error, because only the central host or an isolated host reads GitHub (ADR-0017).
