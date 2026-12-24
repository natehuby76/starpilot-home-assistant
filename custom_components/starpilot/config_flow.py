"""Setup and options."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import ipaddress
import re
import time
from typing import Any

import aiohttp
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntry, ConfigEntryState, ConfigFlow, ConfigFlowResult, FlowType, OptionsFlow
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector as sel
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.util import dt as dt_util

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol

from .brain import LEAVE_GAP
from .client import GalaxyClient, GalaxyError, WrongDevice, private_host
from .const import (
    CONF_DEVICE, DEFAULTS, DOMAIN, OPT_ARRIVAL, OPT_ARRIVAL_CLIMATE, OPT_ARRIVAL_LIGHTS, OPT_ARRIVAL_SCENE, OPT_ARRIVAL_TEMPERATURE,
    OPT_BATTERY_LOW, OPT_BRIEFING, OPT_BRIEFING_LEAD, OPT_CONSUMPTION, OPT_CONSUMPTION_UNIT, OPT_DRIVE_MINUTES, OPT_ENERGY_PRICE,
    OPT_GARAGE, OPT_HOME_DISTANCE, OPT_LEAD, OPT_LEFT_DISTANCE, OPT_OFFLOAD_WAIT,
    OPT_LEAVE_TIME, OPT_LEFT_BEHIND, OPT_LEFT_LIGHTS, OPT_NOTIFY, OPT_OFFLOAD, OPT_OFFLOAD_FOLDER, OPT_OFFLOAD_FULL,
    OPT_OFFLOAD_SCRIPT, OPT_OFFLOAD_UPDATE, OPT_PLUG_SENSOR, OPT_TRAVEL_SENSOR, OPT_WEATHER, UNIT_KWH100, UNIT_L100, UNIT_MPG_UK,
    UNIT_MPG_US,
)
from .finder import nearby
from .link import offer_link

OUTSIDE = re.compile(r"outside|outdoor|porch|driveway|garage|front|exterior|patio|entry", re.IGNORECASE)
SETUP = f"{DOMAIN}_setup"
SETUP_SECONDS = 900
LINK_CHECK_SECONDS = 0.5
LIGHTS = sel.EntitySelector(sel.EntitySelectorConfig(domain=["light", "switch"], multiple=True))


def suggest(hass: HomeAssistant) -> dict[str, Any]:
    """Sensible first choices from what this home already has. Everything can be changed in the options."""
    garage = [state.entity_id for state in hass.states.async_all("cover") if state.attributes.get("device_class") == "garage"]
    outside = [state.entity_id for state in hass.states.async_all("light") if OUTSIDE.search(state.name) or OUTSIDE.search(state.entity_id)]
    climate = hass.states.async_all("climate")
    weather = hass.states.async_all("weather")
    phones = [name for name in hass.services.async_services().get("notify", {}) if name.startswith("mobile_app_")]
    options: dict[str, Any] = {OPT_GARAGE: garage, OPT_ARRIVAL_LIGHTS: outside, OPT_LEFT_LIGHTS: [state.entity_id for state in hass.states.async_all("light")],
                               OPT_ARRIVAL_CLIMATE: [climate[0].entity_id] if len(climate) == 1 else [],
                               OPT_NOTIFY: phones if len(phones) == 1 else [],
                               OPT_CONSUMPTION_UNIT: UNIT_L100 if hass.config.units.length_unit == "km" else UNIT_MPG_US,
                               OPT_CONSUMPTION: 8.0 if hass.config.units.length_unit == "km" else 30.0}
    if weather:
        options[OPT_WEATHER] = weather[0].entity_id
    return options


def _client(hass: HomeAssistant, host: str, device: str | None = None) -> GalaxyClient:
    return GalaxyClient(async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar()), host, device)


def _number(low: float, high: float, step: float, unit: str | None = None) -> sel.NumberSelector:
    config = sel.NumberSelectorConfig(min=low, max=high, step=step, mode=sel.NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return sel.NumberSelector(config)


class StarPilotConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host = ""
        self._known = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> StarPilotOptionsFlow:
        return StarPilotOptionsFlow()

    async def _identify(self, host: str, device: str | None = None) -> tuple[str | None, str | None]:
        try:
            return await _client(self.hass, private_host(host), device).identify(), None
        except WrongDevice:
            return None, "wrong_device"
        except ValueError:
            return None, "not_home_address"
        except GalaxyError:
            return None, "cannot_connect"

    async def _find(self) -> str | None:
        """The first comma that answers and is not set up yet. One comma can announce several addresses."""

        async def check(host: str) -> tuple[str, str | None]:
            return host, (await self._identify(host))[0]

        checks = [asyncio.create_task(check(host)) for host in await nearby(self.hass)]
        try:
            for answer in asyncio.as_completed(checks):
                host, device = await answer
                if device in self._async_current_ids():
                    self._known = True
                elif device is not None:
                    self._host = host
                    return device
        finally:
            for task in checks:
                task.cancel()
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            reconfiguring = self.source == SOURCE_RECONFIGURE
            entry = self._get_reconfigure_entry() if reconfiguring else None
            device, error = await self._identify(host, entry.data[CONF_DEVICE] if entry else None)
            if device is not None:
                if entry:
                    return self.async_update_reload_and_abort(entry, data_updates={CONF_HOST: host})
                await self.async_set_unique_id(device, raise_on_progress=False)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                return self._create(host, device)
            errors["base"] = error or "cannot_connect"
            self._host = host
        elif self.source != SOURCE_RECONFIGURE:
            if device := await self._find():
                await self.async_set_unique_id(device, raise_on_progress=False)
                return self._create(self._host, device)
            if self._known:
                return self.async_abort(reason="already_configured")
        return self.async_show_form(step_id="user", data_schema=vol.Schema({vol.Required(CONF_HOST, default=self._host): str}), errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._host = self._get_reconfigure_entry().data[CONF_HOST]
        return await self.async_step_user()

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        host = next((str(address) for address in discovery_info.ip_addresses if isinstance(address, ipaddress.IPv4Address)), None)
        if host is None:
            return self.async_abort(reason="not_home_address")
        device, error = await self._identify(host)
        if device is None:
            return self.async_abort(reason=error or "cannot_connect")
        await self.async_set_unique_id(device)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._host = host
        self.context["title_placeholders"] = {"name": f"comma at {host}"}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._create(self._host, self.unique_id or "")
        self._set_confirm_only()
        return self.async_show_form(step_id="confirm", description_placeholders={"host": self._host})

    def _create(self, host: str, device: str) -> ConfigFlowResult:
        return self.async_create_entry(title="StarPilot", data={CONF_HOST: host, CONF_DEVICE: device}, options=suggest(self.hass))

    async def async_on_create_entry(self, result: ConfigFlowResult) -> ConfigFlowResult:
        """Setup carries straight on to linking a phone and checking what was chosen."""
        entry = result["result"]
        if entry.state is ConfigEntryState.LOADED:
            # The frontend may open its own options flow instead of this one, so both start from the same note.
            self.hass.data.setdefault(SETUP, {})[entry.entry_id] = (time.monotonic(), None)
            flow = await self.hass.config_entries.options.async_init(entry.entry_id)
            result["next_flow"] = (FlowType.OPTIONS_FLOW, flow["flow_id"])
        return result


class StarPilotOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._linking: str | None = None
        self._waiting: asyncio.Task[None] | None = None
        self._page: dict[str, str] = {}

    def _phones(self) -> sel.SelectSelector:
        names = {name for name in self.hass.services.async_services().get("notify", {}) if name.startswith("mobile_app_")}
        return sel.SelectSelector(sel.SelectSelectorConfig(
            options=sorted(names | set(self.config_entry.options.get(OPT_NOTIFY, []))), multiple=True, custom_value=False))

    def _form(self, step: str, fields: Mapping[Any, Any], last: bool | None = None) -> ConfigFlowResult:
        return self.async_show_form(step_id=step, last_step=last, data_schema=self.add_suggested_values_to_schema(
            vol.Schema(dict(fields)), {**DEFAULTS, **self.config_entry.options}))

    def _save(self, fields: tuple[str, ...], user_input: dict[str, Any]) -> ConfigFlowResult:
        """A cleared optional field is missing from the input, so it is removed rather than kept."""
        kept = {key: value for key, value in self.config_entry.options.items() if key not in fields}
        return self.async_create_entry(data={**kept, **user_input})

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        started, phone = self.hass.data.get(SETUP, {}).get(self.config_entry.entry_id, (None, None))
        if started is not None and time.monotonic() - started < SETUP_SECONDS:
            rows = self.config_entry.runtime_data.phones.rows
            if phone not in rows:
                phone = self._link()
                self.hass.data[SETUP][self.config_entry.entry_id] = (started, phone)
            self._linking = phone
            return await self.async_step_choices()
        menu = ["link", "arrival", "garage", "briefing", "drives", "offload", "timing"]
        if self.config_entry.runtime_data.phones.rows:
            menu.insert(1, "unlink")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_arrival(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fields = (OPT_ARRIVAL, OPT_LEAD, OPT_ARRIVAL_LIGHTS, OPT_ARRIVAL_CLIMATE, OPT_ARRIVAL_TEMPERATURE, OPT_ARRIVAL_SCENE)
        if user_input is not None:
            return self._save(fields, user_input)
        return self._form("arrival", {
            vol.Required(OPT_ARRIVAL): sel.BooleanSelector(),
            vol.Required(OPT_LEAD): _number(1, 30, 1, "min"),
            vol.Optional(OPT_ARRIVAL_LIGHTS): LIGHTS,
            vol.Optional(OPT_ARRIVAL_CLIMATE): sel.EntitySelector(sel.EntitySelectorConfig(domain="climate", multiple=True)),
            vol.Required(OPT_ARRIVAL_TEMPERATURE): _number(5, 30, 0.5, "°C"),
            vol.Optional(OPT_ARRIVAL_SCENE): sel.EntitySelector(sel.EntitySelectorConfig(domain=["scene", "script"])),
        })

    async def async_step_garage(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fields = (OPT_GARAGE, OPT_LEFT_BEHIND, OPT_LEFT_LIGHTS, OPT_NOTIFY)
        if user_input is not None:
            return self._save(fields, user_input)
        return self._form("garage", {
            vol.Optional(OPT_GARAGE): sel.EntitySelector(sel.EntitySelectorConfig(domain="cover", multiple=True)),
            vol.Required(OPT_LEFT_BEHIND): sel.BooleanSelector(),
            vol.Optional(OPT_LEFT_LIGHTS): LIGHTS,
            vol.Optional(OPT_NOTIFY): self._phones(),
        })

    async def async_step_briefing(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fields = (OPT_BRIEFING, OPT_BRIEFING_LEAD, OPT_LEAVE_TIME, OPT_WEATHER, OPT_TRAVEL_SENSOR, OPT_PLUG_SENSOR)
        if user_input is not None:
            return self._save(fields, user_input)
        return self._form("briefing", {
            vol.Required(OPT_BRIEFING): sel.BooleanSelector(),
            vol.Required(OPT_BRIEFING_LEAD): _number(5, 90, 5, "min"),
            vol.Optional(OPT_LEAVE_TIME): sel.TimeSelector(),
            vol.Optional(OPT_WEATHER): sel.EntitySelector(sel.EntitySelectorConfig(domain="weather")),
            vol.Optional(OPT_TRAVEL_SENSOR): sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", device_class="duration")),
            vol.Optional(OPT_PLUG_SENSOR): sel.EntitySelector(sel.EntitySelectorConfig(domain=["binary_sensor", "switch"])),
        })

    async def async_step_drives(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fields = (OPT_CONSUMPTION, OPT_CONSUMPTION_UNIT, OPT_ENERGY_PRICE, OPT_BATTERY_LOW)
        if user_input is not None:
            return self._save(fields, user_input)
        return self._form("drives", {
            vol.Required(OPT_CONSUMPTION): _number(1, 200, 0.1),
            vol.Required(OPT_CONSUMPTION_UNIT): sel.SelectSelector(sel.SelectSelectorConfig(
                options=[UNIT_L100, UNIT_MPG_US, UNIT_MPG_UK, UNIT_KWH100], translation_key="consumption_unit")),
            vol.Optional(OPT_ENERGY_PRICE): _number(0, 1000, 0.001),
            vol.Required(OPT_BATTERY_LOW): _number(11, 13, 0.1, "V"),
        })

    async def async_step_offload(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fields = (OPT_OFFLOAD, OPT_OFFLOAD_FOLDER, OPT_OFFLOAD_FULL, OPT_OFFLOAD_UPDATE, OPT_OFFLOAD_SCRIPT)
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input[OPT_OFFLOAD] or self.hass.config.is_allowed_path(user_input[OPT_OFFLOAD_FOLDER]):
                return self._save(fields, user_input)
            errors[OPT_OFFLOAD_FOLDER] = "folder_not_allowed"
        schema = vol.Schema({
            vol.Required(OPT_OFFLOAD): sel.BooleanSelector(),
            vol.Required(OPT_OFFLOAD_FOLDER): sel.TextSelector(),
            vol.Required(OPT_OFFLOAD_FULL): sel.BooleanSelector(),
            vol.Required(OPT_OFFLOAD_UPDATE): sel.BooleanSelector(),
            vol.Optional(OPT_OFFLOAD_SCRIPT): sel.EntitySelector(sel.EntitySelectorConfig(domain="script")),
        })
        return self.async_show_form(step_id="offload", errors=errors, data_schema=self.add_suggested_values_to_schema(
            schema, user_input or {**DEFAULTS, **self.config_entry.options}))

    async def async_step_timing(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fields = (OPT_LEAD, OPT_HOME_DISTANCE, OPT_LEFT_DISTANCE, OPT_DRIVE_MINUTES, OPT_OFFLOAD_WAIT)
        errors: dict[str, str] = {}
        if user_input is not None:
            near, left = user_input.get(OPT_HOME_DISTANCE), user_input.get(OPT_LEFT_DISTANCE)
            if near is None or left is None or left >= near + LEAVE_GAP:
                return self._save(fields, user_input)
            errors[OPT_LEFT_DISTANCE] = "left_too_close"
        schema = vol.Schema({
            vol.Required(OPT_LEAD): _number(1, 30, 1, "min"),
            vol.Optional(OPT_HOME_DISTANCE): _number(50, 2000, 10, "m"),
            vol.Optional(OPT_LEFT_DISTANCE): _number(100, 5000, 10, "m"),
            vol.Required(OPT_DRIVE_MINUTES): _number(0, 60, 1, "min"),
            vol.Required(OPT_OFFLOAD_WAIT): _number(0, 120, 1, "min"),
        })
        return self.async_show_form(step_id="timing", errors=errors, data_schema=self.add_suggested_values_to_schema(
            schema, user_input or {**DEFAULTS, **self.config_entry.options}))

    def _link(self) -> str:
        car = self.config_entry.runtime_data
        phone = car.phones.link()
        car.save()
        return phone

    async def async_step_link(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        try:
            self._linking = self._link()
        except ValueError:
            return self.async_abort(reason="too_many_phones")
        return await self.async_step_scan()

    async def async_step_choices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fields = (OPT_GARAGE, OPT_ARRIVAL_LIGHTS, OPT_ARRIVAL_CLIMATE, OPT_NOTIFY)
        if user_input is not None:
            self.hass.data[SETUP].pop(self.config_entry.entry_id, None)
            for flow in self.hass.config_entries.options.async_progress_by_handler(self.config_entry.entry_id):
                if flow["flow_id"] != self.flow_id:
                    self.hass.config_entries.options.async_abort(flow["flow_id"])
            kept = {key: value for key, value in self.config_entry.options.items() if key not in fields}
            self.hass.config_entries.async_update_entry(self.config_entry, options={**kept, **user_input})
            return await self.async_step_scan()
        return self._form("choices", {
            vol.Optional(OPT_GARAGE): sel.EntitySelector(sel.EntitySelectorConfig(domain="cover", multiple=True)),
            vol.Optional(OPT_ARRIVAL_LIGHTS): LIGHTS,
            vol.Optional(OPT_ARRIVAL_CLIMATE): sel.EntitySelector(sel.EntitySelectorConfig(domain="climate", multiple=True)),
            vol.Optional(OPT_NOTIFY): self._phones(),
        }, last=False)

    def _row(self) -> dict[str, Any] | None:
        return self.config_entry.runtime_data.phones.rows.get(self._linking)

    async def _wait(self) -> None:
        while (row := self._row()) is not None and not row.get("seen"):
            await asyncio.sleep(LINK_CHECK_SECONDS)

    async def async_step_scan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Moves on by itself as soon as the phone answers."""
        if self._waiting is None:
            if self._row() is None:
                return self.async_abort(reason="link_expired")
            self._waiting = self.hass.async_create_task(self._wait(), eager_start=False)
            self._page = self._offer()
        if self._waiting.done():
            return self.async_show_progress_done(next_step_id="linked")
        return self.async_show_progress(step_id="scan", progress_action="scan", progress_task=self._waiting, description_placeholders=self._page)

    async def async_step_linked(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_abort(reason="link_expired" if self._row() is None else "linked")

    def _offer(self) -> dict[str, str]:
        car = self.config_entry.runtime_data
        path = offer_link(self.hass, car.phones.uri(self._linking, home=self.hass.config.location_name, hooks=car.hooks()))
        try:
            page = get_url(self.hass, require_current_request=True) + path
        except NoURLAvailableError:
            page = path
        return {"page": page, "code": f"{path}/code.svg"}

    @staticmethod
    def _label(row: Mapping[str, Any]) -> str:
        return f"{row['name']}, added {dt_util.as_local(dt_util.utc_from_timestamp(row['added'])):%Y-%m-%d}" if row.get("added") else row["name"]

    async def async_step_unlink(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        car = self.config_entry.runtime_data
        if user_input is not None:
            for phone in user_input["phones"]:
                car.phones.unlink(phone)
            car.save()
            return self.async_abort(reason="unlinked")
        rows = [sel.SelectOptionDict(value=phone, label=self._label(row)) for phone, row in car.phones.rows.items()]
        return self.async_show_form(step_id="unlink", data_schema=vol.Schema({
            vol.Required("phones"): sel.SelectSelector(sel.SelectSelectorConfig(options=rows, multiple=True))}))
