---
status: accepted
---
# Cost and tokens are each Session's latest total

v1 records cost and token counts as each Session's latest total, and attributes the whole amount to the Session's start date. This needs no snapshot-diff machinery, which matters because some sources, such as Hermes, report a running lifetime total rather than per-day figures. Where a source gives per-turn usage, that usage is also stored on events, so cost can be spread across days later if needed.
