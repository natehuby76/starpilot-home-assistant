"""Decisions about the car, kept free of Home Assistant so they can be tested with a clock and numbers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time as clock_time, timedelta
import math
from statistics import median
from typing import Any

from .const import UNIT_KWH100, UNIT_L100, UNIT_MPG_UK, UNIT_MPG_US
from .model import Drive, Status

EARTH_METERS = 6_371_000
MIN_HOME_RADIUS = 100
LEAVE_MARGIN = 150
LEAVE_GAP = 50
ROAD_FACTOR = 1.3
CLOSING_SECONDS = 45
CLOSING_WINDOW = 180
CLOSING_SPEED = 3.0
MISSED_SECONDS = 1200
LOST_SECONDS = 180


def distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlat, dlon = lat2 - lat1, math.radians(b[1] - a[1])
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_METERS * math.asin(min(1.0, math.sqrt(h)))


@dataclass(frozen=True)
class Home:
    center: tuple[float, float]
    radius: float
    near: float | None = None
    left: float | None = None

    @property
    def reach(self) -> float:
        return max(MIN_HOME_RADIUS, self.radius) if self.near is None else self.near

    @property
    def edge(self) -> float:
        return self.reach + LEAVE_MARGIN if self.left is None else max(self.left, self.reach + LEAVE_GAP)


class Journey:
    """Where the car is relative to home. Emits 'left', 'approaching' and 'home', each once per trip."""

    def __init__(self, away: bool | None = None) -> None:
        self.away = away
        self.approaching = False
        self.eta: float | None = None
        self.departed_at: float | None = None
        self._samples: list[tuple[float, float]] = []
        self._driving_since: float | None = None
        self._announced_at: float | None = None
        self._announced_distance = 0.0
        self._driving_seen: float | None = None

    def _estimate(self, now: float, status: Status, home: Home, gap: float) -> float | None:
        if status.destination is not None:
            if distance(status.destination, home.center) > home.edge:
                return None
            if status.remaining is not None:
                return status.remaining
        elif status.prediction is not None and status.confidence >= 0.6 and \
                distance(status.prediction, home.center) > home.edge:
            return None
        rows = [row for row in self._samples if now - row[0] <= CLOSING_WINDOW]
        if len(rows) < 3 or rows[-1][0] - rows[0][0] < CLOSING_SECONDS:
            return None
        if any(after[1] > before[1] + 30 for before, after in zip(rows, rows[1:], strict=False)):
            return None
        speed = (rows[0][1] - rows[-1][1]) / (rows[-1][0] - rows[0][0])
        return gap * ROAD_FACTOR / speed if speed >= CLOSING_SPEED else None

    def update(self, now: float, status: Status | None, home: Home, *, local: bool, lead: float) -> list[str]:
        events: list[str] = []
        if status is None:
            # A comma without its own internet disappears as it pulls out of the driveway.
            if self.away is False and self._driving_seen is not None and now - self._driving_seen >= LOST_SECONDS:
                self._leave(now, events)
            self.eta = None
            return events

        driving = status.state == "driving"
        if driving:
            self._driving_seen = now
            self._driving_since = self._driving_since or now
        elif status.state is not None:
            self._driving_seen = None
        gap = distance(status.location, home.center) if status.location is not None else None
        fresh = status.live or not driving
        if local:
            at_home: bool | None = True
        elif gap is None or not fresh:
            at_home = None
        else:
            at_home = True if gap <= home.reach else False if gap > home.edge else None

        if at_home:
            arrived = self.away is True
            self.away, self.approaching, self.eta, self._announced_at = False, False, None, None
            self._samples.clear()
            if not driving:
                self._driving_since = None
            if arrived:
                events.append("home")
            return events
        if at_home is False and self.away is not True:
            known = self.away is False
            self.away = True
            if known:
                self.away = False
                self._leave(now, events)
        if self.away is not True:
            return events
        if not driving or gap is None or not status.live:
            self.eta = None
            return events

        self._samples = [row for row in self._samples if now - row[0] <= CLOSING_WINDOW] + [(now, gap)]
        self.eta = self._estimate(now, status, home, gap)
        if self.approaching:
            if now - (self._announced_at or now) > MISSED_SECONDS or gap > 2 * self._announced_distance + 1000:
                self.approaching, self._announced_at = False, None
        elif self.eta is not None and self.eta <= lead:
            self.approaching, self._announced_at, self._announced_distance = True, now, gap
            events.append("approaching")
        return events

    def _leave(self, now: float, events: list[str]) -> None:
        self.away, self.approaching, self.eta = True, False, None
        self.departed_at = self._driving_since or now
        self._driving_since = self._driving_seen = None
        self._samples.clear()
        events.append("left")


class Habits:
    """The usual time the car leaves home in the morning, learned from when it actually left."""

    KEEP_DAYS = 42
    WINDOW = (clock_time(4), clock_time(14))

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows: list[dict[str, Any]] = []
        for row in rows or []:
            try:
                datetime.fromisoformat(row["left"])
                self.rows.append({"left": row["left"], "seconds": row.get("seconds")})
            except (KeyError, TypeError, ValueError):
                continue

    def left(self, when: datetime) -> None:
        cutoff = when - timedelta(days=self.KEEP_DAYS)
        self.rows = [row for row in self.rows if datetime.fromisoformat(row["left"]) >= cutoff]
        self.rows.append({"left": when.isoformat(), "seconds": None})

    def finished(self, seconds: float) -> None:
        if self.rows and self.rows[-1]["seconds"] is None and 60 <= seconds <= 6 * 3600:
            self.rows[-1]["seconds"] = round(seconds)

    def _mornings(self, today: date) -> dict[date, dict[str, Any]]:
        mornings: dict[date, dict[str, Any]] = {}
        for row in self.rows:
            left = datetime.fromisoformat(row["left"])
            if self.WINDOW[0] <= left.time() < self.WINDOW[1] and left.date() < today:
                mornings.setdefault(left.date(), row)
        return mornings

    def usual(self, today: date) -> tuple[clock_time, float | None] | None:
        mornings = self._mornings(today)
        same_day = {day: row for day, row in mornings.items() if day.weekday() == today.weekday()}
        same_kind = {day: row for day, row in mornings.items() if (day.weekday() >= 5) == (today.weekday() >= 5)}
        for rows, spacing in ((same_day, 7), (same_kind, 1)):
            if len(rows) < 3:
                continue
            first = min(rows)
            chances = sum((first + timedelta(days=n)).weekday() == today.weekday() if spacing == 7 else
                          ((first + timedelta(days=n)).weekday() >= 5) == (today.weekday() >= 5)
                          for n in range((today - first).days))
            if len(rows) < 0.5 * chances:
                continue
            minutes = []
            for row in rows.values():
                left = datetime.fromisoformat(row["left"])
                minutes.append(left.hour * 60 + left.minute)
            middle = median(minutes)
            if median(abs(value - middle) for value in minutes) > 30:
                continue
            durations = [row["seconds"] for row in rows.values() if row["seconds"]]
            return clock_time(int(middle) // 60, int(middle) % 60), median(durations) if durations else None
        return None


class Health:
    """Alerts that persist long enough to matter, raised once and cleared with some slack."""

    HOT, COOL = 95.0, 85.0
    LOW_GIB, OK_GIB = 2.0, 4.0
    RECOVERED_VOLTS = 0.3
    HOLD = {"hot": 120, "battery": 600, "storage": 600}

    def __init__(self) -> None:
        self.active: set[str] = set()
        self._since: dict[str, float] = {}

    def update(self, now: float, status: Status, battery_low: float) -> list[str]:
        parked = status.state == "parked"
        readings = {
            "hot": None if status.temperature is None else
            True if status.temperature >= self.HOT else False if status.temperature <= self.COOL else None,
            "battery": None if status.voltage is None or not parked else
            True if status.voltage < battery_low else False if status.voltage >= battery_low + self.RECOVERED_VOLTS else None,
            "storage": None if status.free_gib is None else
            True if status.free_gib < self.LOW_GIB else False if status.free_gib >= self.OK_GIB else None,
        }
        if status.state == "driving":
            readings["battery"] = False
        raised = []
        for name, bad in readings.items():
            if bad:
                since = self._since.setdefault(name, now)
                if name not in self.active and now - since >= self.HOLD[name]:
                    self.active.add(name)
                    raised.append(name)
            elif bad is False:
                self._since.pop(name, None)
                self.active.discard(name)
            elif name not in self.active:
                self._since.pop(name, None)
        return raised


ENERGY_UNITS = {UNIT_L100: "L", UNIT_MPG_US: "gal", UNIT_MPG_UK: "L", UNIT_KWH100: "kWh"}


def energy_used(meters: float, consumption: float, unit: str) -> float | None:
    """In ENERGY_UNITS. An estimate from the owner's own average, never a measurement."""
    if consumption <= 0:
        return None
    if unit in (UNIT_L100, UNIT_KWH100):
        return meters / 1000 * consumption / 100
    gallons = meters / 1609.344 / consumption
    return gallons if unit == UNIT_MPG_US else gallons * 4.54609 if unit == UNIT_MPG_UK else None


def drive_card(drive: Drive, options: dict[str, Any]) -> dict[str, Any]:
    from .const import OPT_CONSUMPTION, OPT_CONSUMPTION_UNIT, OPT_ENERGY_PRICE

    unit = options[OPT_CONSUMPTION_UNIT]
    used = energy_used(drive.meters, options[OPT_CONSUMPTION], unit)
    price = options.get(OPT_ENERGY_PRICE)
    return {
        "route": drive.route,
        "start": drive.start,
        "end": drive.end,
        "distance_km": round(drive.meters / 1000, 1),
        "minutes": round(drive.seconds / 60),
        "assisted_percent": round(100 * min(1.0, drive.engaged_seconds / drive.seconds)) if drive.seconds else 0,
        "takeovers": drive.takeovers,
        "energy": None if used is None else round(used, 1),
        "energy_unit": ENERGY_UNITS.get(unit, "L"),
        "cost": round(used * price, 2) if used is not None and price else None,
    }


FROSTY = {"snowy", "snowy-rainy", "hail"}


def morning_nudges(*, temperature_c: float | None, condition: str | None, plugged_in: bool | None) -> list[str]:
    nudges = []
    if plugged_in is False:
        nudges.append("The car isn't plugged in.")
    if condition in FROSTY:
        nudges.append("Allow time to clear snow off the car.")
    elif temperature_c is not None and temperature_c <= 1:
        nudges.append("Allow time to scrape the windshield.")
    return nudges
