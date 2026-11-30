# Cursor agent fixtures: ASSUMED format

Cursor documents no agent-transcript format. These fixtures are SYNTHETIC and were built from
public community samples (the Cursor forum threads on agent transcripts and observability, and
third-party parsers). They are NOT verified against real Cursor data, and no real transcript was
read to make them.

What the samples agree on, and what the fixtures use:

- `projects/<encoded-cwd>/agent-transcripts/<conversation id>/<conversation id>.jsonl`, and
  subagent runs under `<conversation id>/subagents/<id>.jsonl`.
- Each line is `{"role": "user" | "assistant", "message": {"content": [...]}}` with `text` and
  `tool_use` blocks. There are no per-line timestamps, token counts or tool results.
- User text may hold a `<timestamp>Friday, Nov 20, 2026, 9:00 AM</timestamp>` tag (local time, no zone).
- Older sessions had a control row such as `{"type": "turn_ended", "status": "success"}`.

The `<user_query>` wrapper and the tag's exact format are unverified. File mtimes are set by the
tests (`os.utime`), because a checkout does not preserve them.
