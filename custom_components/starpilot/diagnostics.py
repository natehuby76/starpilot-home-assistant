"""Diagnostics without places, keys or links."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    car = entry.runtime_data
    return {
        "connection": "home" if car.client.local else "tunnel" if car.data else "none",
        "tunnel_known": car.client.tunnel is not None,
        "mailbox": car.data.mailbox if car.data else None,
        "state": car.data.state if car.data else None,
        "located": car.last_location is not None,
        "at_home": car.at_home,
        "approaching": car.journey.approaching,
        "alerts": sorted(car.health.active),
        "phones": [{"seen": row.get("seen") is not None} for row in car.phones.rows.values()],
        "departures_learned": len(car.habits.rows),
        "offload": {key: value for key, value in car.offload_state.items() if key != "detail"},
        "drives_copied": len(car._offloaded),
        "options": {key: (len(value) if isinstance(value, list) else value if isinstance(value, (bool, int, float)) else value is not None)
                    for key, value in car.options.items()},
    }
