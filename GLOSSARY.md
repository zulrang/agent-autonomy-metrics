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

**Backfill**:
A collector's first run, which reads up to 30 days of history that a source still holds.
_Avoid_: import, initial sync

**Privacy level**:
The per-host setting for how much detail collected data may hold: `metadata` (the default; no text) or `counts-only`.
_Avoid_: redaction mode, verbosity

**Coverage**:
The share of the hosts and sources expected in a time window whose data was actually collected.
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

**Session role**:
How a Session sits in its tree, taken only from source evidence: orchestrator, delegate, subagent, standalone, or unknown.
_Avoid_: agent type, mode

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

**Interaction event**:
One timestamped record of an Ask, Intervention, Permission request outcome, Steer or Interrupt within a Session.
_Avoid_: log line, message

**Classifier version**:
The version of the deterministic rules that produced a label, stored with the label.
_Avoid_: model version

### Reviews

**Bugbot finding**:
One issue reported inline by Cursor Bugbot, identified by its bug ID marker.
_Avoid_: bot comment, bug

**Attribution**:
The judgment of whether a PR comment or review was posted by an agent (with the evidence type) or is inferred to be human.
_Avoid_: authorship

**Link method**:
The rule that tied a PR to a Session tree: PR URL in a transcript, a matching branch, or a matching head SHA.
_Avoid_: match type
