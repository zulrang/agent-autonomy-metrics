---
status: accepted
decided: by the build coordinator, 2026-11-29; owner reviews at merge
---
# Property tests use Hypothesis under unittest

This refines ADR-0033. The test runner stays stdlib `unittest`. Tests are written as properties, and the property library is Hypothesis, a development-only dependency listed in `requirements-dev.txt`.

ADR-0001 already exempts tooling used only in development, such as tests and linters, from the stdlib-only rule. The collector, merge and reports, which are the shipped package, still import nothing outside the standard library, and a test (`tests/test_stdlib_only.py`) fails the build if they do.

CI sets `HYPOTHESIS_PROFILE=ci`, which derandomizes every property so a run is reproducible. Failures still shrink to a minimal example.
