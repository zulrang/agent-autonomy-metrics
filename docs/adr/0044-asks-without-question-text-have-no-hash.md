---
status: accepted
decided: fix F6 approved by Roger on 2026-12-01 after the first real-data run; details by the implementing agent; owner reviews at merge
---
# An ask with nothing that names its question has no hash

This amends ADR-0025 and moves the record format to schema version 2 (ADR-0038).

A T3 Code `user_input` request keeps no question text, so v1 hashed its answer keys, which are the question IDs (ADR-0025). The first real-data run found that some drivers use generic IDs, `q1`, `q1_other` and so on. Every such ask therefore had the same hash, and it became the second-ranked recurring decision even though it named nothing. A request with no answers at all hashed the constant `user_input`, which fails the same way.

## Decision

- When nothing identifies the question, a structured ask is recorded without a text hash: `text_hash` is null and `length` is 0. That is the case when the payload has no `questions` and its answer keys are absent or all match `q<digits>` or `q<digits>_other`.
- An ask without a hash still counts everywhere an ask counts (items 1, 3 and 4), but it can never be a repeat ask or a recurring decision. `explain` can never match it.
- Only a structured ask may lack a hash. A plain-text ask always has text.
- A null `text_hash` is a format change, so records now carry `schema_version: 2`. The merge reads versions 1 and 2. Version 1 records keep their meaning, and a version 1 line with a null `text_hash` is refused. An older central host refuses version 2 lines with its unknown-version error instead of misreading them, so **the central host must be upgraded before or together with its members**.
- `tests/fixtures/records/schema-v1-t3-code.json` keeps version 1 lines as they were written, and the tests decode them.

## Consequences

- Recurring decisions count only asks whose question can be told apart.
- Batches already written keep their version 1 hashes of generic IDs and of `user_input`. Days outside the lookback window are never collected again (ADR-0021), so a report window that reaches back before the upgrade still shows that cluster until those days age out.
- A driver whose IDs are generic but whose payload carries `questions` still hashes the question text.
