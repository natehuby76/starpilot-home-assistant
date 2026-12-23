"""Binary sensors."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import StarPilotEntity


async def async_setup_entry(hass: HomeAssistant, entry: Any, add: AddConfigEntryEntitiesCallback) -> None:
    add([AtHome(entry.runtime_data, "at_home"), Arriving(entry.runtime_data, "arriving"), NeedsAttention(entry.runtime_data, "needs_attention")])


class AtHome(StarPilotEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PRESENCE

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.at_home


class Arriving(StarPilotEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool:
        return self.coordinator.journey.approaching


class NeedsAttention(StarPilotEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.health.active)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"alerts": sorted(self.coordinator.health.active)}
