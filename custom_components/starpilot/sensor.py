"""Sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfElectricPotential, UnitOfInformation, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import StarPilotCoordinator
from .entity import StarPilotEntity


@dataclass(frozen=True, kw_only=True)
class Description(SensorEntityDescription):
    value: Callable[[StarPilotCoordinator], Any]
    attributes: Callable[[StarPilotCoordinator], dict[str, Any] | None] | None = None


def _reading(name: str) -> Callable[[StarPilotCoordinator], Any]:
    return lambda car: getattr(car.data, name) if car.data else None


def _time(value: float | None) -> datetime | None:
    return dt_util.utc_from_timestamp(value) if value else None


def _leave(car: StarPilotCoordinator) -> str | None:
    leave = car.leave_today(dt_util.now())
    return leave[0].strftime("%H:%M") if leave else None


SENSORS = (
    Description(key="state", device_class=SensorDeviceClass.ENUM, options=["driving", "standby", "parked", "asleep"],
                value=lambda car: (car.data.state if car.data else "asleep")),
    Description(key="eta_home", device_class=SensorDeviceClass.DURATION, native_unit_of_measurement=UnitOfTime.MINUTES,
                value=lambda car: None if car.journey.eta is None else round(car.journey.eta / 60)),
    Description(key="last_drive", device_class=SensorDeviceClass.DURATION, native_unit_of_measurement=UnitOfTime.MINUTES,
                value=lambda car: car.card["minutes"] if car.card else None,
                attributes=lambda car: {key: value for key, value in car.card.items() if key != "route"} if car.card else None),
    Description(key="last_seen", device_class=SensorDeviceClass.TIMESTAMP, entity_category=EntityCategory.DIAGNOSTIC,
                value=lambda car: _time(car.last_seen)),
    Description(key="usual_leave", value=_leave),
    Description(key="car_battery", device_class=SensorDeviceClass.VOLTAGE, native_unit_of_measurement=UnitOfElectricPotential.VOLT,
                state_class=SensorStateClass.MEASUREMENT, entity_category=EntityCategory.DIAGNOSTIC, value=_reading("voltage")),
    Description(key="temperature", device_class=SensorDeviceClass.TEMPERATURE, native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                state_class=SensorStateClass.MEASUREMENT, entity_category=EntityCategory.DIAGNOSTIC, value=_reading("temperature")),
    Description(key="free_storage", device_class=SensorDeviceClass.DATA_SIZE, native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
                entity_category=EntityCategory.DIAGNOSTIC, value=_reading("free_gib")),
    Description(key="offload", device_class=SensorDeviceClass.ENUM, options=["idle", "copying", "paused", "blocked"],
                entity_category=EntityCategory.DIAGNOSTIC, value=lambda car: car.offload_state["state"],
                attributes=lambda car: {"detail": car.offload_state.get("detail"), "finished": _time(car.offload_state.get("finished"))}),
)


async def async_setup_entry(hass: HomeAssistant, entry: Any, add: AddConfigEntryEntitiesCallback) -> None:
    add(StarPilotSensor(entry.runtime_data, description) for description in SENSORS)


class StarPilotSensor(StarPilotEntity, SensorEntity):
    entity_description: Description

    def __init__(self, coordinator: StarPilotCoordinator, description: Description) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self.entity_description.attributes(self.coordinator) if self.entity_description.attributes else None
