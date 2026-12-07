---
status: accepted
decided: item 12 and the record change requested by the project owner on 2026-12-07; details by the implementing agent; owner reviews at merge
---
# A turn records how long it waited on inference and on tools

This adds item 12 to the report (ADR-0027) and moves the record format to schema version 3 (ADR-0038).

The owner asked how much of the agents' working time is spent waiting on model inference rather than on tools, on every host, every day. A turn carried only its start and end, so the split could not be computed centrally: the central host has no transcripts from its members, only their batches. The split has to be made where the transcript is read and carried in the record.

## Decision

Each turn may carry two numbers, `inference_seconds` and `tool_seconds`, a **Waits** value. A source reader computes them with `WaitClock` (`agent_autonomy_metrics/sources/common.py`), a pure state machine that the reader's fold drives with the turn's events in order.

- **Inference wait.** Time from an input to the model to its next output or tool call. Inputs are the turn's start, the end of a tool batch (a result is input), a notification and a steer. Model output is an assistant line or message, or a reasoning item.
- **Unasked output adds nothing.** `WaitClock` is *live* from an input until a reply is marked final, and output while it is not live adds no inference. Without this, a Hermes chat session that cron deliveries append to for 41 days showed one turn with 3.6 million seconds of inference, and a Claude Code agent idling for a background task's notification counted the idle time as inference. Later lines of the reply that just ended (the same message id) still count, because Claude Code writes one reply's thinking and text as separate lines. Claude Code marks a reply final by `stop_reason: end_turn`, and an `attachment` line (the notification) is the input that makes the clock live again. Hermes treats every assistant message without tool calls as final. Codex is unchanged: a turn's end already closes the clock. `finish_reason` is not used, because genuine Hermes replies after a tool result can also have it null.
- **Tool wait.** Calls that overlap form one **batch**. A batch runs from the first call issued to the last result returned, and counts once. Several calls in flight cannot add up to more than the wall-clock time they took, so `tool_seconds` never exceeds the turn's length. The sum of both waits never does either.
- **Excluded batches add nothing.** A batch is excluded when any call in it is a delegation to another agent, a structured ask, or a call a person held open at a permission prompt (a result whose decision source is a person, or an approval that timed out waiting for one). A delegate's time is in the delegate's own Session turns, so counting it here would count it twice. A person's time is human latency (ADR-0024), not a tool's.
- **Unfinished batches add nothing.** A call that never returned (an interrupt, a killed process, a transcript that ends mid-call) contributes no tool time. The time before it is still inference.
- **No gap cap.** A long stretch with no output stays in whichever wait it belongs to. A cap would be a guess that hides real long inferences and long builds, and the turn rule (ADR-0024) already cuts idle time at turns that wait on a person.
- A time that goes backwards is moved up to the latest time seen, so out-of-order lines never make a negative wait.
- Waits are rounded down to whole milliseconds, because records keep times to the millisecond. Rounding down keeps their sum inside the stored turn however its ends are cut.

`Turn` validates `inference_seconds + tool_seconds <= length`, so a turn that waits longer than it lasts cannot be built.

### Why null, never zero

`waits` is null when the source cannot time the turn: Cursor (no time inside a turn), T3 Code's own projection turns (start and end only), and every record written before version 3. Zeros would say "this turn spent no time waiting on tools", which is false and would pull the share toward whichever side the source happens to under-report. A null turn counts in `turns` but not in `timed_turns` and adds nothing to the sums. Exactly one of the two being null is invalid.

### Why a version bump

The turn object gains fields. A format change ships as a new schema version with its own golden fixture (ADR-0038). Version 3 records carry the fields, with null for untimed turns. Versions 1 and 2 decode with no waits, and a version 1 or 2 record cannot hold any. `tests/fixtures/records/schema-v3-claude-code-and-cursor.json` pins version 3 as written.

### Item 12

Turns are bucketed by turn start and split by host, source and repository taken from the turn's Session tree root, as the other tree items are (docs/metrics.md). `inference_share` is the timed inference seconds divided by the timed inference plus tool seconds, and is blank when both are zero. Counts-only Sessions keep no turns (ADR-0012), so they drop out. The share is a share of the time the sources could attribute, not of all working time: the remainder is human holds, delegated time, and turns that can't be timed.

## Consequences

- **The central host must be upgraded before or together with its members.** An older central host refuses version 3 lines with its unknown-version error rather than misreading them.
- Batches written before the upgrade have no waits. Days outside the lookback window are never collected again (ADR-0021), so the report counts those turns in `turns` only until they age out of the window.
- Codex persists no approval outcomes, so a command held at an approval prompt counts as tool time there. Claude Code and Hermes name the human decision and exclude it.
- Inference is measured between transcript lines, so it includes anything the harness does between a result and the next model call, not only the model's own time. No source records the model's time separately.
- Each source's rules are in `docs/extraction.md`. A source that gains per-call times later can replace its fold's inputs without changing the record format.
