---
status: accepted
---
# Every input has a responder; the Assignment is counted separately

Every input a Session receives is attributed to a **responder**:

- `human`: a person.
- `orchestrator`: an agent upstream in the Session tree.
- `automated`: a deterministic rule, such as a config or permission-mode auto-approval, or a scheduled trigger.
- `unknown`: the evidence doesn't say.

The headline measure is human-supplied input per Session tree. Answers from an orchestrator or a rule are the success case, so they are counted apart from human answers, never folded into them. `automated` is separate from `orchestrator` because a rule replacing a decision is the deterministic end state this project tracks.

The message that starts a Session tree is its **Assignment**, not an **Intervention**. It is excluded from intervention counts so the count can fall to zero. The Assignment still records its own responder, because many trees are assigned by an orchestrator rather than by a human.

## Attribution sources

- **T3-driven sessions**: T3 Code's `createdBy` and `inputIntent`. Under T3, every prompt in the Claude Code transcript arrives as `sdk`, so the transcript cannot tell who spoke.
- **Direct Claude Code sessions**: `promptSource`, `turnOrigin` and `origin.kind`. `isMeta` lines are injected lines, not inputs.
- **Claude Code permission decisions**: `permissionDecision.source`. `config` maps to `automated` and `user_*` maps to `human` (the values seen are listed in `docs/extraction.md`; an unlisted value is `unknown`).
- **Missing or unrecognized fields** map to `unknown`. Several of these fields are undocumented and may change.
