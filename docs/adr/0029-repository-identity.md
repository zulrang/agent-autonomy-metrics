---
status: accepted
---
# Repositories are identified by `owner/name` or a keyed hash, never by path

Working-directory paths are the most common way personal names leak (`/home/<user>/…`, `C:\Users\<user>\…`).

- A repository with a git remote is stored as `owner/name` only. The remote's host, scheme and any embedded credentials are dropped.
- Anything else is stored as a keyed hash using the installation's salt.
- Raw paths, including T3 `worktreePath`, are never written to the destination.

`owner/name` is also the key that PR linking (ADR-0016) and the GitHub allowlist (ADR-0031) use.
