"""Placeholder liveness check for the local proof of concept.

This is NOT presentation attack detection. It only records whether the user
confirmed that the voice is live. It cannot detect a recording, a synthetic
voice, or a voice conversion. Replace it with a tested liveness check before
any real use.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LivenessResult:
    passed: bool
    mode: str = "placeholder_confirmation"


def check_placeholder_liveness(confirmed: bool) -> LivenessResult:
    """Return the placeholder result from the user's explicit confirmation."""

    return LivenessResult(passed=confirmed is True)
