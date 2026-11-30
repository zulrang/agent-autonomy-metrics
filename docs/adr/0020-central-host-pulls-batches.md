---
status: proposed
---
# The central host pulls; collectors only write locally

**Proposed, pending the owner's decision.** This changes how the destination from ADR-0002 works.

A collector's destination is always a local directory. On a schedule, the central host pulls each non-isolated host's batch files over SSH. The collector makes no outbound network calls, except `gh` on the one host that reads GitHub (ADR-0017).

## Consequences

- An isolated host is an ordinary host with no puller, so ADR-0006 holds by construction and needs no special mode.
- SSH credentials live only on the central host.
- Every pulled host needs an SSH server. On Windows that means the OpenSSH server, whose default remote shell is `cmd.exe`, so pulling from it uses `scp` (or `sftp`), not `rsync`.
