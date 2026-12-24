"""Follows one car and runs the home side of its trips."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from pathlib import Path
import secrets
from typing import Any

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

import aiohttp

from . import offload
from .brain import Habits, Health, Home, Journey, drive_card, morning_nudges
from .client import GalaxyClient, GalaxyError, WrongDevice
from .const import (
    CONF_DEVICE, DEFAULTS, DOMAIN, EVENT_ARRIVING, EVENT_DRIVE, EVENT_HOME, EVENT_LEFT, EVENT_OFFLOAD, OFFER_SECONDS,
    OPT_ARRIVAL, OPT_ARRIVAL_CLIMATE, OPT_ARRIVAL_LIGHTS, OPT_ARRIVAL_SCENE, OPT_ARRIVAL_TEMPERATURE, OPT_BATTERY_LOW,
    OPT_BRIEFING, OPT_BRIEFING_LEAD, OPT_DRIVE_MINUTES, OPT_GARAGE, OPT_HOME_DISTANCE, OPT_LEAD, OPT_LEAVE_TIME, OPT_LEFT_BEHIND,
    OPT_LEFT_DISTANCE, OPT_LEFT_LIGHTS, OPT_NOTIFY, OPT_OFFLOAD_WAIT,
    OPT_OFFLOAD, OPT_OFFLOAD_FOLDER, OPT_OFFLOAD_FULL, OPT_OFFLOAD_SCRIPT, OPT_OFFLOAD_UPDATE, OPT_PLUG_SENSOR,
    OPT_TRAVEL_SENSOR, OPT_WEATHER,
)
from .model import Status
from .phones import Phones

_LOGGER = logging.getLogger(__name__)

POLL_HOME = timedelta(seconds=20)
POLL_AWAY = timedelta(seconds=15)
POLL_OFFER = timedelta(seconds=3)
POLL_LOST = timedelta(seconds=30)
TUNNEL_REFRESH_SECONDS = 6 * 3600
OFFLOAD_RETRY_SECONDS = 1800
OFFLOAD_AGAIN_SECONDS = 6 * 3600

ALERTS = {
    "hot": ("Your comma is overheating", "It is very hot. Park in the shade or give it some air."),
    "battery": ("Your car battery is getting low", "The comma is drawing from a low battery while parked. Unplug it if the car will sit."),
    "storage": ("Your comma is almost full", "It has stopped freeing space by itself. Check Recordings in Galaxy."),
}


class StarPilotCoordinator(DataUpdateCoordinator[Status | None]):
    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=entry.title, update_interval=POLL_HOME, always_update=True)
        self.options = {**DEFAULTS, **entry.options}
        self.store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}", private=True, atomic_writes=True)
        self.client = GalaxyClient(async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar()), entry.data.get("host"),
                                   entry.data[CONF_DEVICE])
        self.phones = Phones()
        self.journey = Journey()
        self.habits = Habits()
        self.health = Health()
        self.webhook_id = ""
        self.last_location: tuple[float, float] | None = None
        self.located_at: float | None = None
        self.last_seen: float | None = None
        self.card: dict[str, Any] | None = None
        self.briefing: dict[str, Any] | None = None
        self.offer: dict[str, Any] | None = None
        self.offload_state: dict[str, Any] = {"state": "idle", "detail": None, "finished": None}
        self._route: str | None = None
        self._left_at: float | None = None
        self._offloaded: list[str] = []
        self._offload_task: asyncio.Task[None] | None = None
        self._offload_after = 0.0
        self._home_since: float | None = None
        self._briefed: str | None = None
        self._arrival_ran = False
        self._tunnel_checked = 0.0
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._drive_listeners: list[Any] = []

    # Lifecycle

    async def async_start(self) -> None:
        saved = await self.store.async_load() or {}
        self.phones = Phones(saved.get("phones"))
        self.habits = Habits(saved.get("departures"))
        self.journey = Journey(saved.get("away") if isinstance(saved.get("away"), bool) else None)
        self.webhook_id = saved.get("webhook") or secrets.token_hex(32)
        self.client = GalaxyClient(self.client._session, self.client.host, self.client.device, saved.get("tunnel"))
        location = saved.get("location")
        if isinstance(location, list) and len(location) == 2:
            self.last_location = (location[0], location[1])
        self.located_at, self.last_seen = saved.get("located_at"), saved.get("last_seen")
        self.card, self._route = saved.get("card"), saved.get("route")
        self._offloaded = [row for row in saved.get("offloaded", []) if isinstance(row, str)]
        self._briefed, self._left_at = saved.get("briefed"), saved.get("left_at")
        await self._save_now()
        webhook.async_register(self.hass, DOMAIN, self.name, self.webhook_id, self._webhook, allowed_methods=["POST"], local_only=False)
        self._unsubscribe = [
            lambda: webhook.async_unregister(self.hass, self.webhook_id),
            async_track_time_interval(self.hass, self._minute, timedelta(minutes=1)),
            self.hass.bus.async_listen("mobile_app_notification_action", self._notification_action),
        ]

    async def async_stop(self) -> None:
        for remove in self._unsubscribe:
            remove()
        self._unsubscribe.clear()
        if self._offload_task is not None:
            self._offload_task.cancel()
        await self._save_now()

    @callback
    def _document(self) -> dict[str, Any]:
        return {"phones": self.phones.rows, "departures": self.habits.rows, "away": self.journey.away, "webhook": self.webhook_id,
                "tunnel": self.client.tunnel, "location": list(self.last_location) if self.last_location else None,
                "located_at": self.located_at, "last_seen": self.last_seen, "card": self.card, "route": self._route,
                "offloaded": self._offloaded, "briefed": self._briefed, "left_at": self._left_at}

    @callback
    def save(self) -> None:
        self.store.async_delay_save(self._document, 15)

    async def _save_now(self) -> None:
        await self.store.async_save(self._document())

    @staticmethod
    def now() -> float:
        return dt_util.utcnow().timestamp()

    def home(self) -> Home:
        zone = self.hass.states.get("zone.home")
        attributes = zone.attributes if zone else {}
        return Home((attributes.get("latitude", self.hass.config.latitude), attributes.get("longitude", self.hass.config.longitude)),
                    float(attributes.get("radius", 100)), self.options.get(OPT_HOME_DISTANCE), self.options.get(OPT_LEFT_DISTANCE))

    @property
    def at_home(self) -> bool | None:
        return None if self.journey.away is None else not self.journey.away

    # Polling

    async def _async_update_data(self) -> Status | None:
        now = self.now()
        status: Status | None = None
        try:
            status = Status.parse(await self.client.status())
        except WrongDevice as error:
            _LOGGER.warning("%s", error)
        except GalaxyError as error:
            _LOGGER.debug("The car is unreachable: %s", error)
        if status is not None:
            self.last_seen = now
            if status.location is not None:
                self.last_location = status.location
                self.located_at = now if status.live else status.located_at or self.located_at
        for event in self.journey.update(now, status, self.home(), local=self.client.local, lead=60 * float(self.options[OPT_LEAD])):
            await self._trip_event(event, now)
        if status is not None:
            await self._checkup(now, status)
            self._note_drive(status)
            if self.client.local and now - self._tunnel_checked > TUNNEL_REFRESH_SECONDS:
                await self._refresh_tunnel(now)
        if self.offer and now >= self.offer["expires"]:
            self._clear_offer()
        self._consider_offload(now, status)
        if status is not None and status.mailbox:
            await self._exchange(status)
        self.update_interval = (POLL_OFFER if (self.offer or self.journey.approaching) and status is not None else POLL_LOST if status is None
                                else POLL_AWAY if self.journey.away or status.state != "parked" else POLL_HOME)
        self.save()
        return status

    async def _refresh_tunnel(self, now: float) -> None:
        paired = await self.client.refresh_tunnel()
        if paired is None:
            return
        self._tunnel_checked = now
        issue = f"no_tunnel_{self.config_entry.entry_id}"
        if paired:
            ir.async_delete_issue(self.hass, DOMAIN, issue)
        else:
            ir.async_create_issue(self.hass, DOMAIN, issue, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                                  translation_key="no_tunnel", translation_placeholders={"name": self.name})

    async def _exchange(self, status: Status) -> None:
        for request in status.requests:
            await self._phone_request(request.get("phone"), request.get("sealed"))
        if self.phones.prune():
            self.save()
        if not self.phones.rows:
            return
        try:
            for request in await self.client.publish(self.phones.seal_all(self.snapshot())):
                if isinstance(request, dict):
                    await self._phone_request(request.get("phone"), request.get("sealed"))
        except GalaxyError as error:
            _LOGGER.debug("Could not update the phones: %s", error)

    async def _checkup(self, now: float, status: Status) -> None:
        for alert in self.health.update(now, status, float(self.options[OPT_BATTERY_LOW])):
            title, message = ALERTS[alert]
            await self._notify(title, message, tag=f"health_{alert}")

    # Trips

    async def _trip_event(self, event: str, now: float) -> None:
        data = {"entry_id": self.config_entry.entry_id, "name": self.name}
        if event == "left":
            self._left_at = self.journey.departed_at or now
            self.habits.left(dt_util.as_local(dt_util.utc_from_timestamp(self._left_at)))
            self._home_since = None
            self._offload_after = 0.0
            self._arrival_ran = False
            self._clear_offer()
            self.hass.bus.async_fire(EVENT_LEFT, data)
            if self.options[OPT_LEFT_BEHIND]:
                await self._left_behind(now)
        elif event == "approaching":
            self.hass.bus.async_fire(EVENT_ARRIVING, {**data, "eta_seconds": round(self.journey.eta or 0)})
            await self._arrive(now, already_home=False)
        elif event == "home":
            offered = self.offer is not None and self.offer["kind"] == "garage"
            self.hass.bus.async_fire(EVENT_HOME, data)
            if not offered:
                await self._arrive(now, already_home=True)

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> bool:
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
            return True
        except (HomeAssistantError, ValueError, TypeError) as error:
            _LOGGER.warning("Could not run %s.%s: %s", domain, service, error)
            return False

    def _state(self, entity: str) -> str | None:
        state = self.hass.states.get(entity)
        return state.state if state else None

    def _name(self, entity: str) -> str:
        state = self.hass.states.get(entity)
        return state.name if state else entity

    async def run_arrival(self) -> None:
        """Everything except the garage, which always waits for a tap."""
        sun = self._state("sun.sun")
        lights = [light for light in self.options[OPT_ARRIVAL_LIGHTS] if self._state(light) == STATE_OFF]
        if lights and sun != "above_horizon":
            await self._call("homeassistant", "turn_on", {ATTR_ENTITY_ID: lights})
        if climate := self.options[OPT_ARRIVAL_CLIMATE]:
            for entity in climate:
                state = self.hass.states.get(entity)
                if state is None or state.state in (STATE_OFF, "unavailable", "unknown"):
                    continue
                celsius = float(self.options[OPT_ARRIVAL_TEMPERATURE])
                unit = self.hass.config.units.temperature_unit
                target = TemperatureConverter.convert(celsius, UnitOfTemperature.CELSIUS, unit)
                if state.attributes.get("target_temp_low") is not None and state.attributes.get("temperature") is None:
                    continue
                await self._call("climate", "set_temperature", {ATTR_ENTITY_ID: entity, "temperature": round(target * 2) / 2})
        if scene := self.options.get(OPT_ARRIVAL_SCENE):
            await self._call("homeassistant", "turn_on", {ATTR_ENTITY_ID: scene})

    async def _arrive(self, now: float, *, already_home: bool) -> None:
        if not self.options[OPT_ARRIVAL]:
            return
        if not (already_home and self._arrival_ran):
            await self.run_arrival()
        self._arrival_ran = not already_home
        doors = [door for door in self.options[OPT_GARAGE] if self._state(door) == "closed"]
        if doors:
            title = "You're home" if already_home else "Almost home"
            await self._make_offer("garage", doors, now, title, "Open the garage?")

    async def _left_behind(self, now: float) -> None:
        doors = [door for door in self.options[OPT_GARAGE] if self._state(door) in ("open", "opening")]
        someone = self._someone_home()
        lights = [] if someone else [light for light in self.options[OPT_LEFT_LIGHTS] if self._state(light) == STATE_ON]
        if not doors and not lights:
            return
        left = [f"{self._name(door)} is open" for door in doors]
        if lights:
            left.append(f"{self._name(lights[0])} is on" if len(lights) == 1 else f"{len(lights)} lights are on")
        await self._make_offer("left_behind", [*doors, *lights], now, "Left something on?", ". ".join(left) + ".")

    def _someone_home(self) -> bool:
        """Anyone but the driver, who is taken to be the person whose phone gets the car's notifications."""
        phones = {service.removeprefix("mobile_app_") for service in self.options[OPT_NOTIFY]}
        tracked = {state: [row.split(".", 1)[-1] for row in state.attributes.get("device_trackers") or []]
                   for state in self.hass.states.async_all("person")}
        tracked = {state: trackers for state, trackers in tracked.items() if trackers}
        return len(tracked) > 1 and any(state.state == "home" and not phones.intersection(trackers) for state, trackers in tracked.items())

    async def _make_offer(self, kind: str, entities: list[str], now: float, title: str, message: str) -> None:
        self.offer = {"id": secrets.token_hex(8), "kind": kind, "entities": entities, "title": title, "message": message,
                      "expires": now + OFFER_SECONDS}
        actions = []
        if kind == "garage":
            actions.append(("garage_open", "Open garage"))
        else:
            if any(entity.startswith("cover.") for entity in entities):
                actions.append(("garage_close", "Close garage"))
            if any(not entity.startswith("cover.") for entity in entities):
                actions.append(("lights_off", "Turn off lights"))
        await self._notify(title, message, tag="offer", actions=[
            {"action": f"{DOMAIN}_{self.offer['id']}_{action}", "title": label, "authenticationRequired": True} for action, label in actions])

    @callback
    def _clear_offer(self) -> None:
        if self.offer is None:
            return
        self.offer = None
        self.hass.async_create_task(self._notify("", "clear_notification", tag="offer"))

    # Confirmed actions

    async def act(self, action: str, target: str | None = None) -> bool:
        """Runs only what a person tapped, and only on the doors and lights chosen in the options."""
        if action in ("garage_open", "garage_close"):
            allowed = self.options[OPT_GARAGE]
            doors = [target] if target in allowed else self.offer["entities"] if self.offer and target is None else []
            doors = [door for door in doors if door in allowed]
            if not doors:
                return False
            done = await self._call("cover", "open_cover" if action == "garage_open" else "close_cover", {ATTR_ENTITY_ID: doors})
            if done and self.offer:
                await self._finish_offer(doors)
            return done
        if action == "lights_off":
            lights = [light for light in self.options[OPT_LEFT_LIGHTS] if self._state(light) == STATE_ON]
            done = not lights or await self._call("homeassistant", "turn_off", {ATTR_ENTITY_ID: lights})
            if done and self.offer:
                await self._finish_offer(lights)
            return done
        if action == "arrival":
            await self.run_arrival()
            return True
        if action == "dismiss":
            self._clear_offer()
            return True
        return action == "sync"

    async def _finish_offer(self, handled: list[str]) -> None:
        assert self.offer is not None
        remaining = [entity for entity in self.offer["entities"] if entity not in handled]
        if remaining:
            self.offer = {**self.offer, "entities": remaining}
        else:
            self._clear_offer()

    async def _phone_request(self, phone: Any, sealed: Any) -> bool:
        message = self.phones.open(phone, sealed)
        if message is None:
            return False
        action, target, offer = message["action"], message.get("target"), message.get("offer")
        if offer is not None and (self.offer is None or offer != self.offer["id"]):
            _LOGGER.debug("Ignored an answer to an offer that already ended")
            return False
        done = await self.act(action, target if isinstance(target, str) else None)
        if action != "sync":
            _LOGGER.info("%s asked for %s: %s", self.phones.rows[phone]["name"], action, "done" if done else "not possible")
        self.save()
        return done

    async def _webhook(self, hass: HomeAssistant, webhook_id: str, request: Any) -> Any:
        from aiohttp import web

        if (request.content_length or 0) > 8192:
            return web.Response(status=413)
        try:
            body = await request.json()
        except ValueError:
            return web.Response(status=400)
        phone = body.get("phone") if isinstance(body, dict) else None
        sealed = body.get("sealed") if isinstance(body, dict) else None
        known = isinstance(phone, str) and phone in self.phones.rows
        before = self.phones.rows[phone].get("seen") if known else None
        done = await self._phone_request(phone, sealed)
        if not known or phone not in self.phones.rows or (not done and self.phones.rows[phone].get("seen") == before):
            return web.Response(status=403)
        return web.json_response({"done": done, "sealed": self.phones.seal(phone, self.snapshot())})

    async def _notification_action(self, event: Event) -> None:
        action = event.data.get("action")
        if self.offer is None or not isinstance(action, str):
            return
        prefix = f"{DOMAIN}_{self.offer['id']}_"
        if action.startswith(prefix):
            await self.act(action.removeprefix(prefix))
            await self.async_request_refresh()

    async def _notify(self, title: str, message: str, *, tag: str, actions: list[dict[str, Any]] | None = None) -> None:
        for service in self.options[OPT_NOTIFY]:
            if self.hass.services.has_service("notify", service):
                data: dict[str, Any] = {"tag": f"{DOMAIN}_{self.config_entry.entry_id}_{tag}"}
                if actions:
                    data["actions"] = actions
                    data["push"] = {"interruption-level": "time-sensitive"}
                await self._call("notify", service, {**({"title": title} if title else {}), "message": message, "data": data})

    # Linking

    def hooks(self) -> list[str]:
        """Ways a phone can reach this home without the car. The nearest address first."""
        path = webhook.async_generate_path(self.webhook_id)
        urls: list[str] = []
        for wanted in ({"allow_external": False, "allow_cloud": False}, {"allow_internal": False, "require_ssl": True}):
            try:
                urls.append(get_url(self.hass, **wanted) + path)
            except NoURLAvailableError:
                continue
        return list(dict.fromkeys(urls))

    # Morning

    def leave_today(self, now: datetime) -> tuple[datetime, float | None] | None:
        usual = self.habits.usual(now.date())
        if saved := self.options.get(OPT_LEAVE_TIME):
            chosen = dt_util.parse_time(saved)
            if chosen is None or now.weekday() >= 5:
                return None
            return now.replace(hour=chosen.hour, minute=chosen.minute, second=0, microsecond=0), usual[1] if usual else None
        if usual is None:
            return None
        return now.replace(hour=usual[0].hour, minute=usual[0].minute, second=0, microsecond=0), usual[1]

    async def _minute(self, _: datetime) -> None:
        now = dt_util.now()
        if not self.options[OPT_BRIEFING] or self._briefed == now.date().isoformat() or self.journey.away is not False:
            return
        leave = self.leave_today(now)
        if leave is None or not leave[0] - timedelta(minutes=int(self.options[OPT_BRIEFING_LEAD])) <= now < leave[0]:
            return
        self._briefed = now.date().isoformat()
        await self.send_briefing()

    async def _forecast(self) -> tuple[float | None, str | None]:
        entity = self.options.get(OPT_WEATHER)
        state = self.hass.states.get(entity) if entity else None
        if state is None or state.state in ("unavailable", "unknown"):
            return None, None
        temperature, unit = state.attributes.get("temperature"), state.attributes.get("temperature_unit")
        if not isinstance(temperature, (int, float)) or unit not in (UnitOfTemperature.CELSIUS, UnitOfTemperature.FAHRENHEIT):
            return None, state.state
        return TemperatureConverter.convert(temperature, unit, UnitOfTemperature.CELSIUS), state.state

    async def send_briefing(self) -> None:
        now = dt_util.now()
        leave = self.leave_today(now)
        lines = []
        commute = self._state(self.options[OPT_TRAVEL_SENSOR]) if self.options.get(OPT_TRAVEL_SENSOR) else None
        try:
            minutes: float | None = float(commute) if commute is not None else None
        except ValueError:
            minutes = None
        if minutes is not None:
            lines.append(f"The drive is {round(minutes)} min right now.")
        elif leave and leave[1]:
            lines.append(f"The drive usually takes {round(leave[1] / 60)} min.")
        celsius, condition = await self._forecast()
        if celsius is not None:
            unit = self.hass.config.units.temperature_unit
            shown = round(TemperatureConverter.convert(celsius, UnitOfTemperature.CELSIUS, unit))
            lines.append(f"It's {shown}{unit}" + (f" and {condition.replace('-', ' ').replace('_', ' ')}." if condition else "."))
        plug = self._state(self.options[OPT_PLUG_SENSOR]) if self.options.get(OPT_PLUG_SENSOR) else None
        lines += morning_nudges(temperature_c=celsius, condition=condition, plugged_in={STATE_ON: True, STATE_OFF: False}.get(plug or ""))
        lines += [ALERTS[alert][0] + "." for alert in sorted(self.health.active)]
        title = f"Leaving around {leave[0].strftime('%H:%M')}" if leave else "Before you drive"
        self.briefing = {"at": self.now(), "title": title, "lines": lines or ["Nothing needs your attention."]}
        await self._notify(title, " ".join(self.briefing["lines"]), tag="briefing")
        self.async_update_listeners()

    # Drives and logs

    @callback
    def on_drive(self, listener: Any) -> CALLBACK_TYPE:
        self._drive_listeners.append(listener)
        return lambda: self._drive_listeners.remove(listener)

    @callback
    def _note_drive(self, status: Status) -> None:
        if status.drive is None or status.state == "driving" or status.drive.route == self._route:
            return
        first, self._route = self._route is None, status.drive.route
        if self._left_at is not None and status.drive.start <= self._left_at + 600 and status.drive.end >= self._left_at:
            self.habits.finished(status.drive.end - self._left_at)
        if status.drive.seconds < 60 * float(self.options[OPT_DRIVE_MINUTES]):
            return
        self.card = drive_card(status.drive, self.options)
        if first:
            return
        self.hass.bus.async_fire(EVENT_DRIVE, {"entry_id": self.config_entry.entry_id, "name": self.name, **self.card})
        for listener in list(self._drive_listeners):
            listener(self.card)

    @callback
    def _consider_offload(self, now: float, status: Status | None) -> None:
        settled = status is not None and status.state == "parked" and self.client.local and self.journey.away is False
        if not settled:
            self._home_since = None
            return
        self._home_since = self._home_since or now
        if self.options[OPT_OFFLOAD] and now - self._home_since >= 60 * float(self.options[OPT_OFFLOAD_WAIT]) and now >= self._offload_after:
            self.start_offload()

    @callback
    def start_offload(self) -> None:
        if self._offload_task is not None and not self._offload_task.done():
            return
        self._offload_after = self.now() + OFFLOAD_RETRY_SECONDS
        self._offload_task = self.config_entry.async_create_background_task(self.hass, self._offload(), f"{DOMAIN} offload")

    async def _offload(self) -> None:
        root = Path(self.options[OPT_OFFLOAD_FOLDER])
        issue = f"offload_folder_{self.config_entry.entry_id}"
        if not self.hass.config.is_allowed_path(str(root)):
            ir.async_create_issue(self.hass, DOMAIN, issue, is_fixable=False, severity=ir.IssueSeverity.ERROR,
                                  translation_key="offload_folder", translation_placeholders={"folder": str(root)})
            self.offload_state = {**self.offload_state, "state": "blocked", "detail": "folder"}
            self.async_update_listeners()
            return
        ir.async_delete_issue(self.hass, DOMAIN, issue)

        def progress(done: int, total: int) -> None:
            self.offload_state = {**self.offload_state, "state": "copying", "detail": f"{done} of {total}"}
            self.async_update_listeners()

        def allowed() -> bool:
            return self.client.local and self.data is not None and self.data.state == "parked"

        try:
            copied = await offload.run(self.hass, self.client, root / self.client.device[:8], full=self.options[OPT_OFFLOAD_FULL],
                                       done=self._offloaded, allowed=allowed, progress=progress)
            if self.options[OPT_OFFLOAD_UPDATE]:
                try:
                    await self.client.check_updates()
                except GalaxyError as error:
                    _LOGGER.debug("The update check was not accepted: %s", error)
        except (offload.OffloadStopped, GalaxyError, OSError) as error:
            _LOGGER.info("Copying drive logs paused: %s", error)
            self.offload_state = {**self.offload_state, "state": "paused", "detail": str(error)}
            self.save()
            self.async_update_listeners()
            return
        self._offload_after = self.now() + OFFLOAD_AGAIN_SECONDS
        self.offload_state = {"state": "idle", "detail": None, "finished": self.now(), "drives": len(copied)}
        self.save()
        self.async_update_listeners()
        if copied:
            folder = str(root / self.client.device[:8])
            data = {"folder": folder, "drives": [route.replace("|", "_") for route in copied]}
            self.hass.bus.async_fire(EVENT_OFFLOAD, {"entry_id": self.config_entry.entry_id, "name": self.name, **data})
            if script := self.options.get(OPT_OFFLOAD_SCRIPT):
                await self._call("script", "turn_on", {ATTR_ENTITY_ID: script, "variables": data})

    # What the phone and dashboard show

    def snapshot(self) -> dict[str, Any]:
        status = self.data
        leave = self.leave_today(dt_util.now())
        offer = None
        if self.offer:
            offer = {key: self.offer[key] for key in ("id", "kind", "title", "message", "expires")}
            offer["entities"] = [{"id": entity, "name": self._name(entity), "door": entity.startswith("cover.")} for entity in self.offer["entities"]]
        return {
            "name": self.hass.config.location_name,
            "car": {"name": self.name, "state": status.state if status else None, "atHome": self.at_home, "lastSeen": self.last_seen,
                    "latitude": self.last_location[0] if self.last_location else None,
                    "longitude": self.last_location[1] if self.last_location else None, "locatedAt": self.located_at,
                    "etaSeconds": round(self.journey.eta) if self.journey.eta is not None else None, "approaching": self.journey.approaching},
            "doors": [{"id": door, "name": self._name(door), "state": self._state(door)} for door in self.options[OPT_GARAGE]],
            "offer": offer,
            "drive": self.card,
            "health": {"alerts": sorted(self.health.active), "voltage": status.voltage if status else None,
                       "temperature": status.temperature if status else None, "freeGiB": status.free_gib if status else None},
            "briefing": self.briefing if self.briefing and self.now() - self.briefing["at"] < 6 * 3600 else None,
            "usualLeave": leave[0].strftime("%H:%M") if leave else None,
            "offload": self.offload_state if self.options[OPT_OFFLOAD] else None,
            "notifies": bool(self.options[OPT_NOTIFY]),
            "metric": self.hass.config.units.length_unit == "km",
        }
