---
status: accepted
---
# Python 3.9 floor and JSON config

The collector targets Python 3.9, the system Python on macOS, so it runs on each OS's Python without an install (ADR-0001). Python 3.9 has no `tomllib`, so the config is JSON. Keys named `_comment` are ignored, and the repo ships a commented example config for each OS. At load time, the config is parsed into dataclasses and validated explicitly, so a bad config fails at startup with a message naming the bad field.

The rejected alternative was requiring Python 3.11+ on every host. That means a manual install on macOS and a fixed interpreter path on Windows, all to gain TOML comments.
