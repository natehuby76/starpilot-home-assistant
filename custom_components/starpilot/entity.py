"""Shared entity base."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_DEVICE, DOMAIN
from .coordinator import StarPilotCoordinator


class StarPilotEntity(CoordinatorEntity[StarPilotCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: StarPilotCoordinator, key: str) -> None:
        super().__init__(coordinator)
        device = coordinator.config_entry.data[CONF_DEVICE]
        self._attr_translation_key = key
        self._attr_unique_id = f"{device}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device)}, name=coordinator.name, manufacturer="comma.ai", model="StarPilot")

    @property
    def available(self) -> bool:
        """Last known values stay useful while the car sleeps."""
        return True
