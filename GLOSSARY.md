# Agent Autonomy Metrics

Measures where AI coding agents still need a human, so the share of work agents finish on their own can be tracked and raised over time.

## Language

### Collection

**Collector**:
The program that runs on one machine, reads that machine's sources, and writes records to its destination.
_Avoid_: agent, scraper, exporter

**Source**:
One kind of agent or review data the collector reads, such as Claude Code transcripts, Codex sessions, a Hermes Agent profile database, a T3 Code state database, or GitHub PR reviews.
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
