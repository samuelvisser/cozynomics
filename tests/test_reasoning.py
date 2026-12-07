"""The sentence a room's Reasoning sensor shows."""

from __future__ import annotations

from custom_components.cozynomics.reasoning import describe


def test_satisfied_room() -> None:
    assert describe(
        mode="auto", window_open=False, source=None, direction=None,
        target=20.0, current=20.1, note=None,
    ) == "reached target — comfort satisfied, nothing running"


def test_idle_room_says_why() -> None:
    """A room doing nothing for a reason other than comfort says so, rather
    than claiming it reached its target."""
    assert describe(
        mode="auto", window_open=False, source=None, direction=None,
        target=20.0, current=None, note="no temperature reading",
    ) == "no temperature reading"
