"""Buttons."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import StarPilotEntity


async def async_setup_entry(hass: HomeAssistant, entry: Any, add: AddConfigEntryEntitiesCallback) -> None:
    add([RunArrival(entry.runtime_data, "run_arrival"), SendBriefing(entry.runtime_data, "send_briefing"), CopyLogs(entry.runtime_data, "copy_logs")])


class RunArrival(StarPilotEntity, ButtonEntity):
    async def async_press(self) -> None:
        await self.coordinator.run_arrival()


class SendBriefing(StarPilotEntity, ButtonEntity):
    async def async_press(self) -> None:
        await self.coordinator.send_briefing()


class CopyLogs(StarPilotEntity, ButtonEntity):
    async def async_press(self) -> None:
        self.coordinator.start_offload()
