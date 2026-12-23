"""Checked view of the comma's status document."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any


def number(value: Any, low: float = -math.inf, high: float = math.inf) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        return None
    return float(value)


def point(value: Any) -> tuple[float, float] | None:
    if not isinstance(value, dict):
        return None
    latitude, longitude = number(value.get("latitude"), -90, 90), number(value.get("longitude"), -180, 180)
    return None if latitude is None or longitude is None else (latitude, longitude)


@dataclass(frozen=True)
class Drive:
    route: str
    start: float
    end: float
    meters: float
    seconds: float
    engaged_seconds: float
    takeovers: int | None
    distracted: int | None

    @classmethod
    def parse(cls, value: Any) -> Drive | None:
        if not isinstance(value, dict) or not isinstance(value.get("routeId"), str) or len(value["routeId"]) > 180:
            return None
        if value.get("complete") is not True and value.get("partial") is not True:
            return None
        rows = [number(value.get(key), 0) for key in ("startTime", "endTime", "distanceMeters", "durationSeconds", "engagedSeconds")]
        if any(row is None for row in rows):
            return None
        counts = [number(value.get(key), 0, 1e6) for key in ("takeovers", "distractedMoments")]
        return cls(value["routeId"], *rows, *(None if row is None else int(row) for row in counts))  # type: ignore[arg-type]


@dataclass(frozen=True)
class Status:
    state: str | None = None
    location: tuple[float, float] | None = None
    live: bool = False
    located_at: float | None = None
    destination: tuple[float, float] | None = None
    remaining: float | None = None
    prediction: tuple[float, float] | None = None
    confidence: float = 0.0
    voltage: float | None = None
    temperature: float | None = None
    free_gib: float | None = None
    total_gib: float | None = None
    drive: Drive | None = None
    mailbox: bool = False
    requests: list[dict[str, str]] = field(default_factory=list)

    @classmethod
    def parse(cls, value: dict[str, Any]) -> Status:
        def part(name: str) -> dict[str, Any]:
            item = value.get(name)
            return item if isinstance(item, dict) else {}

        location, trip, guess, health = part("location"), part("trip"), part("prediction"), part("health")
        temperatures = [number(health.get(key), 0, 150) for key in ("cpuTempC", "gpuTempC", "hotspotTempC")]
        requests = value.get("requests")
        state = value.get("state")
        return cls(
            state=state if state in ("driving", "standby", "parked") else None,
            location=point(location),
            live=location.get("live") is True,
            located_at=number(location.get("recordedAt"), 1),
            destination=point(trip),
            remaining=number(trip.get("remainingSeconds"), 0, 604800),
            prediction=point(guess),
            confidence=number(guess.get("confidence"), 0, 1) or 0.0,
            voltage=number(health.get("batteryVoltage"), 0.1, 60),
            temperature=max((row for row in temperatures if row is not None), default=None),
            free_gib=number(health.get("freeGiB"), 0),
            total_gib=number(health.get("totalGiB"), 0),
            drive=Drive.parse(value.get("lastDrive")),
            mailbox=value.get("mailbox") is True,
            requests=[row for row in requests[:16] if isinstance(row, dict)] if isinstance(requests, list) else [],
        )
