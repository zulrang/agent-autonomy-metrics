---
status: accepted
---
# Text fixtures, golden outputs, three-OS CI, and a privacy guard

- **Fixtures are text only:** JSONL transcripts, plus `.sql` scripts from which SQLite fixtures are built at test time. No binary `.sqlite` files are committed.
- **Every fixture case has a golden file** of normalized output. Goldens pin each source's quirks, such as in-place Hermes compaction, the T3 native-ID join, and Windows `\\?\` long paths.
- **The test runner is stdlib `unittest`.** Properties use Hypothesis as a development-only dependency (ADR-0041).
- **CI runs on Linux, macOS and Windows,** each on Python 3.9 and on the newest Python.
- **A privacy guard test** scans every committed file, including docs and ADRs as well as fixtures. It fails the build on personal-data patterns: home paths with usernames outside an allowlist of generic names, non-generic hostnames, and GitHub logins outside an allowlist of example names.

The repo is public (ADR-0008), and the privacy guard turns that policy into a build failure rather than a review habit.
