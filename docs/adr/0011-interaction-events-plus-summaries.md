---
status: accepted
---
# Keep interaction events, not just per-session counters

The collector records an ordered, timestamped **interaction event** for each ask, answer, approval, denial, steer and interrupt, plus a summary per session. Counters can always be rebuilt from events, but events can't be rebuilt from counters. Autonomous run length, repeat asks, and finding which decisions a script could make all need the individual events.
