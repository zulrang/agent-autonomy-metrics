---
status: accepted
---
# 30-day backfill, daily cadence

On first run the collector backfills up to 30 days of history wherever a source still holds it, then runs once a day. Sub-daily freshness is not a goal; the metrics track trends in autonomy over weeks.

## Consequences

- Some sources prune or roll over their history, so the backfill is best-effort and the first run may see less than 30 days for some sources.
- Because runs are daily and may overlap the previous window, collection must be idempotent: re-collecting a session must not double-count it.
