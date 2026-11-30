---
status: accepted
---
# Each run re-collects a lookback window

A daily run cannot tell whether a session is finished. Each run therefore re-collects every session with any activity in the last N days (default 3, configurable per host), plus everything newer than the source's watermark. The latest copy of each record replaces older ones.

PRs are re-read while they are open, and for N days after they are merged or closed, to pick up late Bugbot replies and thread resolutions.

This covers missed days and weekends without tracking which sessions are still open.
