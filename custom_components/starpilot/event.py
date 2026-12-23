"""Finished drives, kept in the logbook."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import StarPilotEntity


async def async_setup_entry(hass: HomeAssistant, entry: Any, add: AddConfigEntryEntitiesCallback) -> None:
    add([FinishedDrive(entry.runtime_data, "drive")])


class FinishedDrive(StarPilotEntity, EventEntity):
    _attr_event_types = ["finished"]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.on_drive(self._finished))

    @callback
    def _finished(self, card: dict[str, Any]) -> None:
        self._trigger_event("finished", {key: value for key, value in card.items() if key != "route"})
        self.async_write_ha_state()
