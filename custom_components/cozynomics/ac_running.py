"""Whether an AC unit is really off when its climate entity says it is.

A climate entity's "off" is what its integration believes, not always what
the unit does. An "off" can get lost on the way (on a Mitsubishi CN105 board
another packet on the same serial link at the same moment is enough), and
some integrations then show "off" anyway, while the unit runs on for hours.

So each AC unit is checked against a second sign of life from its own
device: a sensor that reports what the unit is doing right now (see
`RUNNING_PROFILES`). A unit whose climate entity has said "off" for longer
than the general setting `ac_off_confirm_seconds` while that sensor still
says it is running gets "off" sent again, and again, until it really stops.
The wait between tries doubles each time (up to `MAX_RETRY_INTERVAL`), so a
sensor that is stuck can't make CozyNomics nag a unit that is off. A unit
still running after a full `MAX_RETRY_INTERVAL` wait is past what retrying
can be expected to fix: CozyNomics then raises an urgent alert (see
alerts.py) and keeps trying. The alert is taken down once the unit stops.

A unit with no such sensor is trusted as before: its climate entity is all
there is to go by.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

_NO_DATA = (None, "", "unknown", "unavailable")

# The longest wait between two tries at switching a unit off.
MAX_RETRY_INTERVAL = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class RunningProfile:
    """A sensor, on the AC's own device, that says whether the unit runs.

    `key` finds it among the device's entities (its translation key, the end
    of its entity_id, or part of its unique_id). The unit counts as running
    while the sensor reads anything but one of `idle_states` (compared
    without case); a sensor that has no reading says nothing.
    """

    name: str
    domain: str
    key: str
    idle_states: tuple[str, ...]


RUNNING_PROFILES: tuple[RunningProfile, ...] = (
    # Mitsubishi indoor units on an ESPHome CN105 board
    # (echavet/MitsubishiCN105ESPHome): the "Stage" sensor reads IDLE when
    # the unit is off or resting, and the fan stage (LOW, GENTLE, ...) while
    # it runs.
    RunningProfile(name="cn105_stage", domain="sensor", key="stage", idle_states=("idle", "off")),
)


def _matches(entry: er.RegistryEntry, key: str) -> bool:
    return (
        entry.translation_key == key
        or entry.entity_id.endswith(f"_{key}")
        or (entry.unique_id or "").lower().endswith(f"_{key}")
    )


def find_running_sensor(
    hass: HomeAssistant,
    climate_entity_id: str,
    profiles: tuple[RunningProfile, ...] = RUNNING_PROFILES,
) -> tuple[RunningProfile, str] | None:
    """The sensor on an AC's own device that tells whether it runs, if any."""
    registry = er.async_get(hass)
    entry = registry.async_get(climate_entity_id)
    if entry is None or entry.device_id is None:
        return None
    siblings = [
        e
        for e in er.async_entries_for_device(registry, entry.device_id)
        if e.disabled_by is None
    ]
    for profile in profiles:
        for sibling in siblings:
            if sibling.domain == profile.domain and _matches(sibling, profile.key):
                return profile, sibling.entity_id
    return None


def reports_running(hass: HomeAssistant, climate_entity_id: str) -> bool | None:
    """Whether the AC's own device says it is running: True or False, or
    None when it has no sensor that says so, or that sensor has no reading."""
    if (found := find_running_sensor(hass, climate_entity_id)) is None:
        return None
    profile, sensor = found
    state = hass.states.get(sensor)
    if state is None or state.state in _NO_DATA:
        return None
    return state.state.strip().lower() not in profile.idle_states


@dataclass(slots=True)
class _Mismatch:
    since: datetime
    tries: int = 0
    last_try: datetime | None = None
    # The last try came after the longest wait: retrying isn't working.
    after_longest_wait: bool = False
    alerted: bool = False


@dataclass(slots=True)
class OffConfirmation:
    """Tracks AC units that say "off" but still run, and when each is due
    another "off"."""

    _mismatches: dict[str, _Mismatch] = field(default_factory=dict)
    # Units that had an alert out and have stopped (or left) since.
    _resolved: set[str] = field(default_factory=set)

    def due(
        self,
        entity_id: str,
        running: bool,
        now: datetime,
        confirm_after: timedelta,
    ) -> bool:
        """Note what the unit reports (it says "off"; `running` is what its
        own sensor says) and whether it should get "off" again now."""
        if not running:
            self.forget(entity_id)
            return False
        mismatch = self._mismatches.setdefault(entity_id, _Mismatch(since=now))
        if now - mismatch.since < confirm_after:
            return False
        if mismatch.last_try is not None:
            wait = min(confirm_after * (2 ** (mismatch.tries - 1)), MAX_RETRY_INTERVAL)
            if now - mismatch.last_try < wait:
                return False
            mismatch.after_longest_wait = wait >= MAX_RETRY_INTERVAL
        mismatch.tries += 1
        mismatch.last_try = now
        return True

    def tries(self, entity_id: str) -> int:
        """How often "off" was sent again to a unit since it was last seen
        really off."""
        mismatch = self._mismatches.get(entity_id)
        return mismatch.tries if mismatch else 0

    def needs_alert(self, entity_id: str) -> bool:
        """Whether the unit still ran through the longest wait and no alert
        is out for it yet. Asking marks the alert as sent."""
        mismatch = self._mismatches.get(entity_id)
        if mismatch is None or mismatch.alerted or not mismatch.after_longest_wait:
            return False
        mismatch.alerted = True
        return True

    def pop_resolved(self) -> set[str]:
        """Units with an alert out that are off now (or no longer checked)."""
        resolved, self._resolved = self._resolved, set()
        return resolved

    def forget(self, entity_id: str) -> None:
        """The unit stopped, is on, unavailable or no longer ours to check."""
        mismatch = self._mismatches.pop(entity_id, None)
        if mismatch is not None and mismatch.alerted:
            self._resolved.add(entity_id)

    def keep_only(self, entity_ids: set[str]) -> None:
        for entity_id in set(self._mismatches) - entity_ids:
            self.forget(entity_id)
