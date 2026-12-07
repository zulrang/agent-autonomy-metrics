# Record fixtures

`schema-v1-t3-code.json` is the T3 Code golden as schema version 1 wrote it, before version 2 (ADR-0044). It pins that a merge still reads version 1 records. It is synthetic, like every fixture (ADR-0008). Never regenerate it.

`schema-v3-claude-code-and-cursor.json` is the Claude Code and Cursor goldens as schema version 3 wrote them (ADR-0046). The Claude Code turns are timed and the Cursor turns carry `null` waits. Never regenerate it.
