# Agent Autonomy Metrics

Measures where AI coding agents still need a human, so the share of work agents finish on their own can be tracked and raised over time.

## Language

### Collection

**Collector**:
The program that runs on one host, reads that host's sources, and writes records to its destination.
_Avoid_: agent, scraper, exporter

**Source**:
One kind of agent or review data the collector reads, such as Claude Code transcripts, a Hermes Agent profile database, a T3 Code state database, or GitHub PR reviews.
_Avoid_: provider, input, feed

**Host**:
A machine that runs a collector.
_Avoid_: box, node, device

**Host label**:
The stable, user-chosen name a host stamps on everything it collects, used instead of the machine's real hostname.
_Avoid_: hostname, machine name

**Destination**:
Where a collector writes what it collected, named in that host's config.
_Avoid_: sink, output, target

**Central host**:
The one Linux host that gathers collected data from all non-isolated hosts and holds the merged store.
_Avoid_: server, hub, aggregator

**Isolated host**:
A host whose destination is on the same machine and whose collected data never leaves it.
_Avoid_: air-gapped host, offline host, work machine

**Member host**:
A host that is neither isolated nor the central host. It collects locally, the central host pulls its batches, and it uses the central host's salt.
_Avoid_: client, satellite, worker

**Pull receipt**:
A file the central host writes back into a member host's batch directory after it has stored a pulled batch. It names the stored copy's checksum. Only a matching receipt lets the member host delete that batch.
_Avoid_: ack, confirmation

**Backfill**:
A collector's first run, which reads up to 30 days of history that a source still holds.
_Avoid_: import, initial sync

**Batch file**:
The file a collector writes in one run, holding snapshot records for one host and date.
_Avoid_: dump, export, log

**Snapshot record**:
The latest known state of one Session or PR, identified by its natural key and collection time. A newer snapshot record replaces an older one whole.
_Avoid_: row, event, delta

**Repository identity**:
How a repository is named in collected data: `owner/name` from its git remote, or else a keyed hash. Never a path.
_Avoid_: project, repo path, workspace

**Run record**:
The record a collector run writes into its batch file, naming each source it read, whether that succeeded, and the time window it covered. Coverage is computed from run records.
_Avoid_: heartbeat, log

**Lookback**:
The number of recent days each run collects again, because sessions and PRs may still be changing.
_Avoid_: overlap, refresh window

**Privacy level**:
The per-host setting for how much detail collected data may hold: `metadata` (the default; no text) or `counts-only`.
_Avoid_: redaction mode, verbosity

**Coverage**:
The share of expected hosts and sources whose data was actually collected for a time window. On the central host, the expected hosts are the ones listed in its pull configuration; on an isolated host, its own sources.
_Avoid_: completeness, health

### Sessions

**Session**:
One agent conversation, identified by the session ID of the source that owns it.
_Avoid_: thread, run, conversation, transcript

**Contributing record**:
One source's record of a Session. A Session may have several, for example a T3 Code thread and the Claude Code transcript behind it.
_Avoid_: duplicate, mirror

**Session tree**:
A root Session plus every Session started from it, directly or indirectly. It is the unit a piece of work is measured by.
_Avoid_: job, task, workflow

**Empty Session tree**:
A Session tree in which no Session recorded an input, an event, a turn or a tool call, such as a Hermes cron session closed before its first message. It counts toward errors and end reasons only, never as a tree.

**Session role**:
How a Session started, taken only from source evidence: `root`, `delegate`, `subagent`, or `unknown`.
_Avoid_: agent type, mode

**Delegate**:
A Session started by another agent's Session as a separate agent run.
_Avoid_: worker, child job

**Subagent**:
A Session spawned inside another Session by that agent's own subagent tool.
_Avoid_: sidechain, helper

**Orchestrator**:
A Session that started one or more delegates. It is a derived fact and can be true of a Session with any role.
_Avoid_: manager, coordinator

**Segment**:
One stretch of a Session between in-place context compactions. Compaction starts a new segment, not a new Session.
_Avoid_: split, chunk

**Continuation**:
A Session that resumes or forks an earlier Session. It has a `continues` link to that Session and sits in the same Session tree.
_Avoid_: resumed segment, branch session

### Inputs and decisions

**Responder**:
Who supplied an input to a Session: `human`, `orchestrator` (an agent upstream in the tree), `automated` (a deterministic rule or schedule), or `unknown`.
_Avoid_: author, sender, user

**Assignment**:
The input that starts a Session tree. It has a responder but is never counted as an Intervention.
_Avoid_: initial prompt, kickoff, task

**Intervention**:
Any input to a Session after its Assignment: an answer, a steer, an interrupt, a follow-up, or a permission decision.
_Avoid_: touch, nudge, correction

**Ask**:
An agent's request for input. It is a **structured ask** when made through a question tool and a **plain-text ask** when it is only written in a message.
_Avoid_: question, prompt, clarification

**Permission request**:
An agent's request to run an action that its rules don't already allow. It ends in an approval or a denial.
_Avoid_: approval prompt, confirmation

**Steer**:
Input sent while the agent is mid-turn, changing its direction without stopping it.
_Avoid_: nudge, redirect

**Interrupt**:
A responder stopping the agent mid-turn.
_Avoid_: cancel, abort

**Stop**:
A point where a Session yields and waits for input.
_Avoid_: pause, halt, end of turn

**Autonomous run**:
The stretch of a Session tree from a human input to the next Stop that only a human resolved.
_Avoid_: streak, unattended run

**Active agent time**:
Time spent inside turns, from turn start to turn end.
_Avoid_: busy time, compute time

**Inference wait**:
The part of a turn spent waiting on the model: the time before each model output or tool call. Measured between transcript lines (ADR-0046).
_Avoid_: model time, thinking time, LLM latency

**Tool wait**:
The part of a turn spent waiting on tools to run: the wall-clock span of each batch of overlapping tool calls, counted once. A batch that delegated to another agent, asked a person, or was held open by one adds nothing (ADR-0046).
_Avoid_: tool time, execution time

**Human latency**:
Time a Stop spends waiting for a human to respond.
_Avoid_: idle time, wait time

**Repeat ask**:
An Ask matching an earlier Ask in the same Session tree.
_Avoid_: duplicate question

**Recurring decision**:
An Ask matching Asks in other Session trees of the same repository within the window, which makes it a candidate for a script or decision model.
_Avoid_: pattern, common question

**Recurrence epoch**:
The stretch of time during which one salt was in use. Repeat asks and recurring decisions are compared only within one epoch.
_Avoid_: salt version, generation

**Interaction event**:
One timestamped record of an Ask, Intervention, Permission request outcome, Steer or Interrupt within a Session.
_Avoid_: log line, message

**Classifier version**:
The version of the deterministic rules that produced a label, stored with the label.
_Avoid_: model version

**Stop reason**:
Why a human-assigned Session tree stopped, as labeled by the session's own harness and model in an unsaved fork: `done`, `blocked_on_human`, `blocked_on_credential`, `gave_up`, `wrong_direction`, `tool_failure` or `other` (ADR-0045). Stored with its labeler version, harness and model, never with text.
_Avoid_: end reason (that is a source's own field, item 10), outcome

### Reviews

**Bugbot finding**:
One issue reported inline by Cursor Bugbot, identified by its bug ID marker.
_Avoid_: bot comment, bug

**Attribution**:
The judgment of whether a PR comment or review was posted by an agent (with the evidence type) or is inferred to be human.
_Avoid_: authorship

**Agent marker**:
An HTML comment of the form `<!-- agent-authored: <agent> -->` that agents put at the end of everything they post to GitHub, so their posts can be attributed to an agent.
_Avoid_: signature, tag

**Agent id**:
The short lowercase name of the agent product in an Agent marker, such as `claude-code`, `codex`, `hermes` or `cursor`.
_Avoid_: bot name, agent login

**Link method**:
The rule that tied a PR to a Session tree: PR URL in a transcript, a matching branch, or a matching head SHA.
_Avoid_: match type
