"""Where the car is, or was last parked."""

from __future__ import annotations

from typing import Any

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import StarPilotEntity


async def async_setup_entry(hass: HomeAssistant, entry: Any, add: AddConfigEntryEntitiesCallback) -> None:
    add([CarLocation(entry.runtime_data, "location")])


class CarLocation(StarPilotEntity, TrackerEntity):
    _attr_source_type = SourceType.GPS
    _attr_name = None

    @property
    def latitude(self) -> float | None:
        return self.coordinator.last_location[0] if self.coordinator.last_location else None

    @property
    def longitude(self) -> float | None:
        return self.coordinator.last_location[1] if self.coordinator.last_location else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        at = self.coordinator.located_at
        return {"located_at": dt_util.utc_from_timestamp(at) if at else None}
