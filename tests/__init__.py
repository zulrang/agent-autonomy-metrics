"""Test package. Registers the Hypothesis profiles (ADR-0033, ADR-0041).

CI sets HYPOTHESIS_PROFILE=ci, which derandomizes every property so runs are
reproducible.
"""
import os

from hypothesis import HealthCheck, settings

settings.register_profile("dev", max_examples=100, deadline=None)
settings.register_profile("ci", max_examples=100, deadline=None, derandomize=True, print_blob=True,
                          suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))
