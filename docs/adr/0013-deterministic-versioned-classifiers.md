---
status: accepted
---
# Classifiers are deterministic and versioned

_Amended by ADR-0045, which allows opt-in stop-reason labels from each session's own harness and model._

Labels derived from content, such as whether an assistant message is a plain-text ask, come from deterministic rules. They do not come from an LLM. Every label records its **classifier version**, so history can be reclassified when the rules change. Each classifier ships with a labeled synthetic test set.

The reasons: the collector is stdlib-only (ADR-0001), sending text to a model would break the text-free rule (ADR-0012), and rule-based classification is the very replacement this project wants to measure.

LLM labeling, such as a taxonomy of why sessions stop, is out of v1. ADR-0045 later allowed one such labeler, under strict limits.
