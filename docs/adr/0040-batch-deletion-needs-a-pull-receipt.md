---
status: accepted
decided: by the project owner, 2026-11-29
---
# A member host deletes a batch only after the central host confirms the pull

This supersedes the host-side retention rule in ADR-0037. The central host still keeps every batch forever, and an isolated host still keeps all of its own.

**Age alone never deletes a batch.** A member host deletes a batch file only when both of these hold:

1. A pull receipt for that file exists, and the checksum in the receipt matches the file as it is now.
2. The batch is dated more than 14 days before today.

A batch with no matching receipt is never deleted, however old it is. If the central host's pull fails for weeks, every unpulled batch stays on the host and nothing is lost.

## Pull receipts

After the puller (ADR-0020) copies a member host's batch, it checks that every record names that host, moves the file into the central store, flushes it to disk, and reads its SHA-256 back from the stored copy. It then writes a receipt into the member host's batch directory over the same SSH connection:

```
<destination_dir>/<host_label>/pulled/<date>.jsonl.ok
{"pulled_at": "2026-11-29T04:00:00.000Z", "sha256": "<hex digest of the stored copy>"}
```

The receipts are written as one directory copy with `scp -r`, so it works the same against a Linux or macOS SSH server and against the Windows OpenSSH server, whose remote shell is `cmd.exe`. The collector makes no network call. It only reads the receipts on its own disk.

A receipt whose checksum doesn't match the batch doesn't count. That covers a batch the collector rewrote after the pull, such as a second run on the same date, and a copy damaged in transit.

## Visibility

When a member host holds batches older than 14 days without a matching receipt, each collector run logs `central pull appears stale since <date>`, and the `status` command prints the same warning and exits non-zero. A broken pull is visible, not silent.

## Consequences

- If receipts can't be written, for example because the remote directory is read-only, batches pile up on the member host but none are lost.
- A member host's disk use is bounded by how reliably the central host pulls, not by a fixed age.
