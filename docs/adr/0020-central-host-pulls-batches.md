---
status: accepted
decided: by the project owner, 2026-11-29
---
# The central host pulls; collectors only write locally

This settles how the destination from ADR-0002 works.

A collector's destination is always a local directory. On a schedule, the central host pulls each non-isolated host's batch files over SSH. The collector makes no outbound network calls, except `gh` on the one host that reads GitHub (ADR-0017).

## Consequences

- An isolated host is an ordinary host with no puller, so ADR-0006 holds by construction and needs no special mode.
- SSH credentials live only on the central host.
- After storing a batch, the puller writes a pull receipt back into that host's batch directory over the same connection. The receipt is what allows the host to delete the batch (ADR-0040).
- Every pulled host needs an SSH server. On Windows that means the OpenSSH server, whose default remote shell is `cmd.exe`, so pulling from it uses `scp` (or `sftp`), not `rsync`.
