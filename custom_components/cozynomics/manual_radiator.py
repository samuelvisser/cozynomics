"""Advice for radiators CozyNomics can't control: one setting, set and left.

A room with a manual radiator (a valve only a person can turn) gets one
advised valve setting, in percent, instead of being asked to open or close
the valve as heat comes and goes. The person sets it once and leaves it;
the boiler and the room's other heat sources do the rest.

Every manual radiator also has the setting it is really at (`current`,
`number.cozynomics_<room>_radiator_set_to`), which the person keeps up to
date. CozyNomics uses it to know where the boiler's heat goes, and judges
the advice against it. At 0 the radiator is off: the room is heated by its
other heat sources only, but the advice and the emergency below still run,
so a room the AC can't keep warm is told to turn its radiator on. Setting
the value by hand makes it the advice as well: the person's choice stands
until a review or an emergency asks for something else.

The advice is reviewed at most once per review period (a week by default)
and only changes when the past period clearly asks for it:

* down a step when the room got too warm while the boiler ran with the
  radiator open (it gives more than the room needs), or when the room hardly
  ever asked for heat at all;
* up a step when the room asked for heat a lot and often stayed below its
  target (the radiator could help the AC or the other radiators out).

A review needs enough time with the room switched on to say anything (see
`MIN_ON`); without it the period simply runs on. The advice never goes
below `ADVICE_MIN` by itself, so the radiator keeps the room frost-safe;
only a person can set a radiator lower (off).

Each change is told once: a `cozynomics_radiator_advice` event and a
notification in Home Assistant, replaced by the next one for that room.

The one exception to "rarely": a room that has been more than
`EMERGENCY_GAP` below its target for `EMERGENCY_AFTER`, while asking for
heat, gets an emergency message to open its radiator further, pushed to the
notify services set in the house settings as well. It raises the advice by a
step and shows at most once per `EMERGENCY_REPEAT` per room.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DIRECTION_HEAT, DOMAIN, MODE_OFF, SOURCE_BOILER
from .decision import RoomDecision

_LOGGER = logging.getLogger(__name__)

EVENT_RADIATOR_ADVICE = f"{DOMAIN}_radiator_advice"

ADVICE_START = 50
ADVICE_STEP = 25
ADVICE_MIN = 25
SETTING_OFF = 0
ADVICE_MAX = 100
REVIEW_PERIOD = timedelta(days=7)
# Time with the room on before a review may judge the period.
MIN_ON = timedelta(hours=24)
# Boiler time before "too warm while the boiler ran" counts.
MIN_BOILER = timedelta(hours=3)
# A gap longer than this between cycles (a restart) isn't counted.
MAX_GAP = timedelta(minutes=10)
# How far from the target counts as too warm or too cold.
MARGIN = 0.5
TOO_WARM_SHARE = 0.3  # of the boiler's running time
RARELY_SHARE = 0.05  # of the room's on time
OFTEN_SHARE = 0.3  # of the room's on time
SHORT_SHARE = 0.3  # of the room's heat-request time
EMERGENCY_GAP = 2.0
EMERGENCY_AFTER = timedelta(hours=3)
EMERGENCY_REPEAT = timedelta(days=3)

_STORAGE_KEY = f"{DOMAIN}.manual_radiators"
_STORAGE_VERSION = 1


@dataclass
class RadiatorAdvice:
    """One room's advised setting and what the current period has seen.
    The durations are in minutes."""

    setting: int = ADVICE_START
    # What the radiator is really set to, as the person said; None until
    # they have (the estimates then assume the advice was followed).
    current: int | None = None
    since: str | None = None
    reason: str = "a starting point; CozyNomics revises it from how the room behaves"
    period_start: str | None = None
    on: float = 0.0
    heat: float = 0.0
    short: float = 0.0
    boiler: float = 0.0
    warm: float = 0.0
    last_seen: str | None = None
    told: bool = False
    cold_since: str | None = None
    last_emergency: str | None = None
    history: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RadiatorAdvice:
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    @property
    def next_review(self) -> datetime | None:
        start = dt_util.parse_datetime(self.period_start) if self.period_start else None
        return start + REVIEW_PERIOD if start else None

    @property
    def base(self) -> int:
        """The setting the radiator is at: as set, else as advised."""
        return self.setting if self.current is None else self.current

    @property
    def is_off(self) -> bool:
        return self.base <= SETTING_OFF

    def reset_period(self, now: datetime) -> None:
        self.period_start = now.isoformat()
        self.on = self.heat = self.short = self.boiler = self.warm = 0.0


def review(advice: RadiatorAdvice) -> tuple[int, str] | None:
    """The new setting and why, or None to keep the one the radiator is at.
    Only called once a period has ended."""
    on, heat, boiler, base = advice.on, advice.heat, advice.boiler, advice.base
    down: str | None = None
    up: str | None = None
    if boiler >= MIN_BOILER.total_seconds() / 60 and advice.warm / boiler >= TOO_WARM_SHARE:
        down = (
            f"the room was too warm for {advice.warm / boiler:.0%} of the time the boiler ran"
        )
    elif heat / on < RARELY_SHARE:
        down = f"the room asked for heat only {heat / on:.0%} of the time it was on"
    if heat / on >= OFTEN_SHARE and heat and advice.short / heat >= SHORT_SHARE:
        up = (
            f"the room asked for heat {heat / on:.0%} of the time and stayed below "
            f"its target for {advice.short / heat:.0%} of that"
        )
    if down and up:
        return None  # mixed signals: leave it
    if down and base > ADVICE_MIN:
        return max(ADVICE_MIN, base - ADVICE_STEP), down
    if up and base < ADVICE_MAX:
        return min(ADVICE_MAX, base + ADVICE_STEP), up
    return None


class RadiatorAdvisor:
    """Keeps every manual-radiator room's advice, across restarts."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        self.rooms: dict[str, RadiatorAdvice] = {}

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.rooms = {
            room_id: RadiatorAdvice.from_dict(raw) for room_id, raw in data.get("rooms", {}).items()
        }
        for advice in self.rooms.values():
            if advice.current is None and advice.told:
                # Stored before radiators had a setting of their own: the
                # person was told the advice, so assume they followed it.
                advice.current = advice.setting

    def current_setting(self, room_id: str) -> int | None:
        """What the room's radiator is at (0 to 100), or None for a room
        without a manual radiator."""
        advice = self.rooms.get(room_id)
        return advice.base if advice else None

    def set_current(self, room_id: str, value: int, now: datetime | None = None) -> None:
        """The person says what the radiator is set to now. Their choice is
        the advice from here on, judged afresh from the next period."""
        now = now or dt_util.utcnow()
        value = max(SETTING_OFF, min(ADVICE_MAX, int(value)))
        advice = self.rooms.get(room_id)
        if advice is None:
            advice = self.rooms[room_id] = RadiatorAdvice(since=now.isoformat())
        advice.told = True
        if advice.current == value and advice.setting == value:
            return
        if advice.setting != value:
            self._change(advice, now, value, "set by hand")
        else:
            advice.reset_period(now)
        advice.current = value
        persistent_notification.async_dismiss(self._hass, _notification_id(room_id))
        self._save()

    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"rooms": {room_id: asdict(a) for room_id, a in self.rooms.items()}}, 60
        )

    def update(
        self,
        decisions: list[RoomDecision],
        boiler_firing: bool,
        now: datetime | None = None,
        *,
        notify_services: list[str] | None = None,
    ) -> None:
        """Count one cycle for every manual-radiator room, and review the
        rooms whose period has ended."""
        now = now or dt_util.utcnow()
        manual = {d.room_id: d for d in decisions if d.manual_radiator}
        for room_id in set(self.rooms) - set(manual):
            self.rooms.pop(room_id)
            persistent_notification.async_dismiss(self._hass, _notification_id(room_id))
        for room_id, decision in manual.items():
            advice = self.rooms.get(room_id)
            if advice is None:
                advice = self.rooms[room_id] = RadiatorAdvice(since=now.isoformat())
                advice.reset_period(now)
            if not advice.told:
                advice.told = True
                self._tell(decision, advice, None)
            self._count(advice, decision, boiler_firing, now)
            if self._emergency(advice, decision, now):
                previous = advice.base
                self._change(
                    advice, now, max(advice.setting, min(ADVICE_MAX, previous + ADVICE_STEP)),
                    f"{decision.name} has been more than {EMERGENCY_GAP:g}°C below its "
                    f"target for {EMERGENCY_AFTER.total_seconds() / 3600:g} hours",
                )
                self._tell(decision, advice, previous, push=notify_services or [])
                continue
            next_review = advice.next_review
            if next_review is None or now < next_review:
                continue
            if advice.on < MIN_ON.total_seconds() / 60:
                continue  # not enough to go on: the period runs on
            change = review(advice)
            previous = advice.base
            advice.reset_period(now)
            if change is not None:
                self._change(advice, now, *change)
                self._tell(decision, advice, previous)
            elif advice.setting != previous:
                # The period judged the setting the radiator is at and found
                # it right: an earlier advice nobody followed is withdrawn.
                self._change(advice, now, previous, "the setting it is at works for the room")
                persistent_notification.async_dismiss(
                    self._hass, _notification_id(room_id)
                )
        self._save()

    @staticmethod
    def _change(advice: RadiatorAdvice, now: datetime, setting: int, reason: str) -> None:
        advice.history = [
            *advice.history[-9:],
            {"at": now.isoformat(), "from": advice.setting, "to": setting},
        ]
        advice.setting, advice.reason = setting, reason
        advice.since = now.isoformat()
        advice.reset_period(now)  # the next review judges the new setting

    @staticmethod
    def _emergency(advice: RadiatorAdvice, decision: RoomDecision, now: datetime) -> bool:
        """True once the room has been far too cold for long enough, and
        the last emergency for it is long enough ago."""
        cold = (
            decision.mode != MODE_OFF
            and not decision.window_open
            and decision.direction == DIRECTION_HEAT
            and decision.target is not None
            and decision.current is not None
            and decision.current < decision.target - EMERGENCY_GAP
        )
        if not cold:
            advice.cold_since = None
            return False
        if advice.cold_since is None:
            advice.cold_since = now.isoformat()
            return False
        if advice.base >= ADVICE_MAX:
            return False  # nothing more to open
        since = dt_util.parse_datetime(advice.cold_since)
        last = dt_util.parse_datetime(advice.last_emergency) if advice.last_emergency else None
        if since is None or now - since < EMERGENCY_AFTER:
            return False
        if last is not None and now - last < EMERGENCY_REPEAT:
            return False
        advice.last_emergency = now.isoformat()
        advice.cold_since = None
        return True

    @staticmethod
    def _count(
        advice: RadiatorAdvice, decision: RoomDecision, boiler_firing: bool, now: datetime
    ) -> None:
        last = dt_util.parse_datetime(advice.last_seen) if advice.last_seen else None
        advice.last_seen = now.isoformat()
        if last is None or not timedelta(0) < now - last <= MAX_GAP:
            return
        minutes = (now - last).total_seconds() / 60
        if (
            decision.mode == MODE_OFF
            or decision.window_open
            or decision.target is None
            or decision.current is None
        ):
            return
        advice.on += minutes
        wants_heat = decision.direction == DIRECTION_HEAT
        if wants_heat:
            advice.heat += minutes
            if decision.current < decision.target - MARGIN:
                advice.short += minutes
        if boiler_firing and not advice.is_off and decision.source in (SOURCE_BOILER, None):
            # The radiator gets hot water whenever the boiler runs; only
            # count it while nothing else (the AC) is warming the room.
            advice.boiler += minutes
            if decision.current > decision.target + MARGIN:
                advice.warm += minutes

    def _tell(
        self,
        decision: RoomDecision,
        advice: RadiatorAdvice,
        previous: int | None,
        *,
        push: list[str] | None = None,
    ) -> None:
        """Tell a new setting once. `push` (an emergency) also sends it to
        these notify services, such as notify.mobile_app_phone."""
        self._hass.bus.async_fire(
            EVENT_RADIATOR_ADVICE,
            {
                "room_id": decision.room_id,
                "room_name": decision.name,
                "setting": advice.setting,
                "previous": previous,
                "reason": advice.reason,
                "emergency": push is not None,
            },
        )
        done = (
            f" Then set \"{decision.name} radiator set to\" to {advice.setting}%, "
            "so CozyNomics knows."
        )
        if push is not None:
            message = (
                f"Turn the radiator in {decision.name} on, to {advice.setting}%: "
                f"{advice.reason}." + done
                if not previous
                else f"Open the radiator in {decision.name} further, to {advice.setting}% "
                f"(now {previous}%): {advice.reason}." + done
            )
        elif previous is None:
            message = (
                f"Set \"{decision.name} radiator set to\" to what the radiator in "
                f"{decision.name} is set to now (0% when it is off). Until then CozyNomics "
                f"assumes {advice.setting}%. It only suggests a new setting when the room "
                "clearly needs it (at most once a week)."
            )
        else:
            message = (
                f"Set the radiator in {decision.name} to {advice.setting}% "
                f"(now {previous}%): {advice.reason}." + done
            )
        title = f"{decision.name} radiator"
        persistent_notification.async_create(
            self._hass, message, title=title, notification_id=_notification_id(decision.room_id)
        )
        for service in push or []:
            domain, _, name = service.partition(".")
            if domain != "notify" or not name:
                _LOGGER.warning("Not a notify service: %s", service)
                continue
            self._hass.async_create_task(
                self._hass.services.async_call(
                    "notify", name, {"title": title, "message": message}
                ),
                f"cozynomics_radiator_push_{decision.room_id}",
            )


def _notification_id(room_id: str) -> str:
    return f"{DOMAIN}_radiator_{room_id}"
