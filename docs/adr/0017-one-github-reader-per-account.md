---
status: accepted
---
# Exactly one host reads GitHub per account

GitHub data isn't tied to a machine. The GitHub source is enabled on exactly one host per GitHub account: the central host for personal repositories, and the isolated host for its own employer repositories. If every collector read GitHub, the same PRs would be duplicated, API calls would multiply, and an isolated host's repositories could mix into the shared store. An isolated host's GitHub data never leaves it (ADR-0006).
