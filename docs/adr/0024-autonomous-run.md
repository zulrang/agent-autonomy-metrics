---
status: accepted
---
# Autonomous runs end only at stops a human resolves

A **Stop** is a point where a Session yields and waits for input. An **autonomous run** spans from a human input (the Assignment or a human Intervention) to the next Stop that only a human resolved. Stops resolved by an orchestrator or by an automated responder don't end the run, because in the target architecture those are the system working as intended.

Each run reports:

- wall-clock time
- active agent time: time inside turns, from turn start to turn end, so model and tool time count but idle waits don't
- turns
- tool calls

Time spent waiting on the human is reported separately as **human latency**. It never counts toward run length.
