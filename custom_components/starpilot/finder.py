"""Looks for commas on the home network while someone is setting one up."""

from __future__ import annotations

import asyncio

from homeassistant.components import zeroconf
from homeassistant.core import HomeAssistant
from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

SERVICE = "_sp-galaxy._tcp.local."


async def nearby(hass: HomeAssistant, seconds: float = 3) -> list[str]:
    network = (await zeroconf.async_get_async_instance(hass)).zeroconf
    names: set[str] = set()

    def heard(zeroconf: Zeroconf, service_type: str, name: str, state_change: ServiceStateChange) -> None:
        if state_change is not ServiceStateChange.Removed:
            names.add(name)

    browser = AsyncServiceBrowser(network, SERVICE, handlers=[heard])
    await asyncio.sleep(seconds)
    await browser.async_cancel()
    services = [AsyncServiceInfo(SERVICE, name) for name in names]
    await asyncio.gather(*(service.async_request(network, 2000) for service in services))
    return list(dict.fromkeys(address for service in services for address in service.parsed_addresses(IPVersion.V4Only)))
