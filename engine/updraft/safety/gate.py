"""The engine's safety gate (INV-4, INV-5, INV-7).

The rules live in ``updraft_protocol.rules`` because the host runs the same rules again before it acts and
takes the stricter verdict: an engine that is wrong or compromised cannot talk the host into anything.
"""

from updraft_protocol.rules import Review, describe, review, stricter

__all__ = ["Review", "describe", "review", "stricter"]
