import asyncio
from pathlib import Path
import re
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from homeassistant.config_entries import SOURCE_USER, SOURCE_ZEROCONF, FlowType
from homeassistant.data_entry_flow import EVENT_DATA_ENTRY_FLOW_PROGRESSED, FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.setup import async_setup_component
from ipaddress import ip_address
import pytest
from pytest_homeassistant_custom_component.common import async_capture_events, async_mock_service

from custom_components.starpilot.const import DOMAIN
from custom_components.starpilot.coordinator import StarPilotCoordinator
from custom_components.starpilot.phones import seal, unseal

from .conftest import DEVICE, HOME, drive, entry


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr("custom_components.starpilot.config_flow.LINK_CHECK_SECONDS", 0.01)


@pytest.fixture
def clock(monkeypatch):
    now = [time.time()]
    monkeypatch.setattr(StarPilotCoordinator, "now", staticmethod(lambda: now[0]))
    return now


@pytest.fixture
def calls(home):
    return {name: async_mock_service(home, *name.split(".")) for name in
            ("cover.open_cover", "cover.close_cover", "homeassistant.turn_on", "homeassistant.turn_off", "climate.set_temperature",
             "notify.mobile_app_phone", "script.turn_on")}


def announced(address):
    return ZeroconfServiceInfo(ip_address=ip_address(address), ip_addresses=[ip_address(address)], port=8082,
                               hostname="comma.local.", type="_sp-galaxy._tcp.local.", name="x", properties={})


async def start(hass, **options):
    config = entry(**options)
    config.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done()
    return config


def place(comma, meters, state="driving"):
    comma.state = state
    comma.location = {"latitude": HOME[0] + meters / 111195, "longitude": HOME[1], "live": True}


async def step(hass, config, clock, seconds=15):
    clock[0] += seconds
    await config.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def away(hass, config, comma, clock, meters=8000):
    """Follows the car as if through the tunnel, where the home network no longer proves it is home."""
    client = config.runtime_data.client
    real = client.request

    async def remote(path, **kwargs):
        answer = await real(path, **kwargs)
        client.local = False
        return answer

    client.request = remote
    place(comma, meters)
    await step(hass, config, clock)


async def finish_setup(home, done, from_frontend=True, linked=True):
    assert done["type"] is FlowResultType.CREATE_ENTRY
    kind, flow_id = done["next_flow"]
    assert kind is FlowType.OPTIONS_FLOW
    entry_id = done["result"].entry_id
    flow = home.config_entries.options.async_get(flow_id)
    assert flow["step_id"] == "choices"
    if from_frontend:
        flow = await home.config_entries.options.async_init(entry_id)
        flow_id = flow["flow_id"]
        assert flow["step_id"] == "choices"
    flow = await home.config_entries.options.async_configure(flow_id)
    assert len(done["result"].runtime_data.phones.rows) == 1
    picked = {key.schema: key.description["suggested_value"] for key in flow["data_schema"].schema}
    assert picked == {"garage_doors": ["cover.garage"], "arrival_lights": ["light.porch"], "arrival_climate": ["climate.hall"], "notify": ["mobile_app_phone"]}
    with patch("custom_components.starpilot.config_flow.get_url", return_value="http://ha"):
        flow = await home.config_entries.options.async_configure(flow_id, {**picked, "arrival_lights": []})
    assert flow["type"] is FlowResultType.SHOW_PROGRESS and flow["step_id"] == "scan"
    await asyncio.sleep(0.05)
    assert len(home.config_entries.options.async_progress()) == 1
    options = done["result"].options
    if linked:
        moved = async_capture_events(home, EVENT_DATA_ENTRY_FLOW_PROGRESSED)
        next(iter(done["result"].runtime_data.phones.rows.values()))["seen"] = 1
        await home.async_block_till_done()
        assert [event.data["flow_id"] for event in moved] == [flow_id]
        flow = await home.config_entries.options.async_configure(flow_id)
        assert flow["reason"] == "linked"
    else:
        home.config_entries.options.async_abort(flow_id)
    await home.async_block_till_done()
    assert options["arrival_lights"] == [] and options["garage_doors"] == ["cover.garage"] and options["left_behind_lights"]
    assert home.states.get("binary_sensor.starpilot_at_home").state == "on"
    assert home.states.get("sensor.starpilot_state").state == "parked"
    assert home.states.get("device_tracker.starpilot").state == "home"
    assert not home.config_entries.options.async_progress()
    menu = await home.config_entries.options.async_init(done["result"].entry_id)
    assert menu["type"] is FlowResultType.MENU


@pytest.mark.parametrize("addresses", [["192.168.1.50"], ["8.8.8.8", "192.168.1.50"]])
async def test_setup_finds_the_comma_by_itself(home, comma, addresses):
    async_mock_service(home, "notify", "mobile_app_phone")
    with patch("custom_components.starpilot.config_flow.nearby", return_value=addresses):
        flow = await home.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    await finish_setup(home, flow)
    with patch("custom_components.starpilot.config_flow.nearby", return_value=addresses):
        again = await home.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert again["reason"] == "already_configured"


@pytest.mark.parametrize(("from_frontend", "linked"), [(True, True), (False, True), (True, False)])
async def test_setup_from_a_discovered_comma(home, comma, from_frontend, linked):
    async_mock_service(home, "notify", "mobile_app_phone")
    flow = await home.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=announced("192.168.1.50"))
    assert flow["step_id"] == "confirm"
    await finish_setup(home, await home.config_entries.flow.async_configure(flow["flow_id"], {}), from_frontend, linked)


async def test_setup_by_address_while_a_discovery_waits(home, comma):
    async_mock_service(home, "notify", "mobile_app_phone")
    await home.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=announced("192.168.1.50"))
    with patch("custom_components.starpilot.config_flow.nearby", return_value=[]):
        flow = await home.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert flow["type"] is FlowResultType.FORM and flow["step_id"] == "user"
    await finish_setup(home, await home.config_entries.flow.async_configure(flow["flow_id"], {"host": "192.168.1.50"}))
    assert not home.config_entries.flow.async_progress()


async def test_discovery_updates_the_address_of_a_known_car(home, comma):
    config = await start(home)
    flow = await home.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=announced("192.168.1.77"))
    assert flow["reason"] == "already_configured" and config.data["host"] == "192.168.1.77"


async def test_a_different_comma_is_refused(home, comma):
    config = await start(home)
    comma.device = "f" * 32
    config.runtime_data.client._cookie = None
    await config.runtime_data.async_refresh()
    assert config.runtime_data.data is None


async def test_coming_home(home, comma, calls, clock):
    config = await start(home)
    arriving = async_capture_events(home, "starpilot_arriving")
    await away(home, config, comma, clock)
    assert home.states.get("binary_sensor.starpilot_at_home").state == "off"
    gap = 6000
    while gap > 1000 and not arriving:
        place(comma, gap)
        await step(home, config, clock)
        gap -= 210
    assert len(arriving) == 1
    assert calls["homeassistant.turn_on"][0].data["entity_id"] == ["light.porch"]
    assert calls["climate.set_temperature"][0].data["temperature"] == 21
    assert not calls["cover.open_cover"]
    offer = calls["notify.mobile_app_phone"][-1].data
    action = offer["data"]["actions"][0]
    assert action["title"] == "Open garage" and action["authenticationRequired"] is True

    home.bus.async_fire("mobile_app_notification_action", {"action": "starpilot_0000_garage_open"})
    await home.async_block_till_done()
    assert not calls["cover.open_cover"]
    home.bus.async_fire("mobile_app_notification_action", {"action": action["action"]})
    await home.async_block_till_done()
    assert calls["cover.open_cover"][0].data["entity_id"] == ["cover.garage"]
    home.bus.async_fire("mobile_app_notification_action", {"action": action["action"]})
    await home.async_block_till_done()
    assert len(calls["cover.open_cover"]) == 1

    place(comma, 0)
    await step(home, config, clock)
    assert home.states.get("binary_sensor.starpilot_at_home").state == "on"
    assert len(calls["homeassistant.turn_on"]) == 1


async def test_lights_stay_off_by_day_and_an_off_thermostat_stays_off(home, comma, calls):
    config = await start(home)
    home.states.async_set("sun.sun", "above_horizon")
    home.states.async_set("climate.hall", "off", {"temperature": 16})
    await config.runtime_data.run_arrival()
    assert not calls["homeassistant.turn_on"] and not calls["climate.set_temperature"]


async def test_left_behind(home, comma, calls, clock):
    home.states.async_set("cover.garage", "open", {"friendly_name": "Garage"})
    home.states.async_set("light.kitchen", "on", {"friendly_name": "Kitchen"})
    config = await start(home)
    await away(home, config, comma, clock, 500)
    sent = calls["notify.mobile_app_phone"][-1].data
    assert "Garage is open" in sent["message"] and "Kitchen is on" in sent["message"]
    close, lights = (action["action"] for action in sent["data"]["actions"])
    home.bus.async_fire("mobile_app_notification_action", {"action": close})
    await home.async_block_till_done()
    assert calls["cover.close_cover"][0].data["entity_id"] == ["cover.garage"]
    home.bus.async_fire("mobile_app_notification_action", {"action": lights})
    await home.async_block_till_done()
    assert calls["homeassistant.turn_off"][0].data["entity_id"] == ["light.kitchen"]
    assert config.runtime_data.offer is None


async def test_lights_are_not_mentioned_while_someone_is_home(home, comma, calls, clock):
    home.states.async_set("light.kitchen", "on")
    home.states.async_set("person.driver", "home", {"device_trackers": ["device_tracker.phone"]})
    home.states.async_set("person.other", "home", {"device_trackers": ["device_tracker.other"]})
    config = await start(home)
    await away(home, config, comma, clock, 500)
    assert not calls["notify.mobile_app_phone"]


async def test_drive_card(home, comma, clock):
    config = await start(home)
    events = async_capture_events(home, "starpilot_drive_finished")
    comma.last_drive = drive("first")
    await step(home, config, clock)
    assert not events
    comma.last_drive = drive("second")
    await step(home, config, clock)
    await step(home, config, clock)
    assert len(events) == 1 and events[0].data["takeovers"] == 2 and events[0].data["energy"] == 1.2
    assert home.states.get("event.starpilot_drives").attributes["assisted_percent"] == 75
    assert "route" not in home.states.get("event.starpilot_drives").attributes


async def test_an_older_starpilot_still_works(home, comma):
    comma.modern = False
    config = await start(home)
    assert config.runtime_data.data.state == "parked" and config.runtime_data.data.mailbox is False


async def test_phone_through_the_car(home, comma, calls, clock):
    config = await start(home)
    car = config.runtime_data
    phone = car.phones.link("Phone")
    key = car.phones._key(phone)
    await step(home, config, clock, 0)
    box = unseal(key, phone, "to-phone", comma.boxes[phone])
    assert box["home"]["doors"] == [{"id": "cover.garage", "name": "Garage", "state": "closed"}]
    request = {"v": 1, "id": "1" * 32, "at": time.time(), "action": "garage_open", "target": "cover.garage"}
    comma.requests = [{"phone": phone, "sealed": seal(key, phone, "to-home", request)}]
    await step(home, config, clock, 0)
    assert len(calls["cover.open_cover"]) == 1
    request = {**request, "id": "2" * 32, "target": "cover.secret"}
    comma.requests = [{"phone": phone, "sealed": seal(key, phone, "to-home", request)}]
    await step(home, config, clock, 0)
    assert len(calls["cover.open_cover"]) == 1


async def test_linking_and_the_webhook(home, comma, calls, hass_client_no_auth):
    await home.config.async_update(internal_url="http://192.168.1.10:8123", external_url="https://example.org")
    config = await start(home)
    flow = await home.config_entries.options.async_init(config.entry_id)
    assert "unlink" not in flow["menu_options"]
    with patch("custom_components.starpilot.config_flow.get_url", return_value="http://ha"):
        flow = await home.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "link"})
        assert flow["step_id"] == "scan"
    uri = config.runtime_data.phones.uri(next(iter(config.runtime_data.phones.rows)), home=home.config.location_name, hooks=config.runtime_data.hooks())
    fields = parse_qs(urlsplit(uri).query)
    assert [urlsplit(hook).scheme for hook in fields["hook"]] == ["http", "https"]
    phone, web = fields["id"][0], await hass_client_no_auth()
    page = await web.get(flow["description_placeholders"]["page"].removeprefix("http://ha"))
    assert page.status == 200 and phone in await page.text()
    code = await web.get(flow["description_placeholders"]["code"])
    assert code.status == 200 and code.content_type == "image/svg+xml" and b"<svg" in await code.read()
    assert (await web.get(f"/api/starpilot/link/{'x' * 43}")).status == 404
    assert (await web.get(f"/api/starpilot/link/{'x' * 43}/code.svg")).status == 404

    key = config.runtime_data.phones._key(phone)
    hook = urlsplit(fields["hook"][0]).path

    async def ask(action, number, **extra):
        body = {"v": 1, "id": number * 32, "at": time.time(), "action": action, **extra}
        return await web.post(hook, json={"phone": phone, "sealed": seal(key, phone, "to-home", body)})

    answer = await (await ask("sync", "1")).json()
    assert unseal(key, phone, "to-phone", answer["sealed"])["home"]["car"]["atHome"] is True
    assert (await (await ask("garage_open", "2", target="cover.garage")).json())["done"] is True
    assert len(calls["cover.open_cover"]) == 1
    assert (await ask("garage_open", "2", target="cover.garage")).status == 403
    assert (await web.post(hook, json={"phone": phone, "sealed": "AAAA"})).status == 403
    assert (await web.post(hook, data=b"no")).status == 400
    await home.async_block_till_done()
    flow = await home.config_entries.options.async_configure(flow["flow_id"])
    assert flow["reason"] == "linked"


async def test_every_options_page_saves(home, comma, tmp_path):
    config = await start(home)
    home.config.allowlist_external_dirs = {str(tmp_path)}
    pages = {"arrival": {"arrival_enabled": True, "arrival_minutes": 7, "arrival_temperature": 20},
             "garage": {"left_behind_enabled": False},
             "briefing": {"briefing_enabled": True, "briefing_minutes": 30, "leave_time": "07:30:00"},
             "drives": {"consumption": 30, "consumption_unit": "mpg_us", "battery_low": 12},
             "timing": {"arrival_minutes": 9, "home_distance": 300, "left_distance": 800, "drive_minutes": 5, "offload_wait": 10},
             "offload": {"offload_enabled": True, "offload_folder": str(tmp_path), "offload_full_logs": False, "offload_check_updates": False}}
    for page, data in pages.items():
        flow = await home.config_entries.options.async_init(config.entry_id)
        flow = await home.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": page})
        done = await home.config_entries.options.async_configure(flow["flow_id"], data)
        await home.async_block_till_done()
        assert done["type"] is FlowResultType.CREATE_ENTRY, page
        assert data.items() <= config.options.items()
    assert "garage_doors" not in config.options and config.runtime_data.options["garage_doors"] == []


async def test_event_timing(home, comma, clock):
    config = await start(home, home_distance=500, left_distance=1000, drive_minutes=5)
    left, drives = async_capture_events(home, "starpilot_left"), async_capture_events(home, "starpilot_drive_finished")
    await away(home, config, comma, clock, 800)
    assert not left
    place(comma, 1100)
    await step(home, config, clock)
    assert len(left) == 1
    comma.state = "parked"
    for route, minutes in (("first", 20), ("short", 3), ("long", 6)):
        comma.last_drive = drive(route, minutes=minutes)
        await step(home, config, clock)
    assert len(drives) == 1 and drives[0].data["minutes"] == 6
    flow = await home.config_entries.options.async_init(config.entry_id)
    flow = await home.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "timing"})
    flow = await home.config_entries.options.async_configure(flow["flow_id"], {
        "arrival_minutes": 5, "home_distance": 500, "left_distance": 520, "drive_minutes": 0, "offload_wait": 2})
    assert flow["errors"] == {"left_distance": "left_too_close"}


async def test_offload_waits_as_long_as_chosen(home, comma, clock, tmp_path):
    home.config.allowlist_external_dirs = {str(tmp_path)}
    config = await start(home, offload_enabled=True, offload_folder=str(tmp_path), offload_wait=10)
    finished = async_capture_events(home, "starpilot_offload_finished")
    comma.routes = [{"routeId": "2026-01-01--10-00-00", "segments": [{"segmentName": "2026-01-01--10-00-00--0", "files": {"qlog": True}}]}]
    comma.files = {("2026-01-01--10-00-00--0", "qlog.zst"): b"q"}
    await step(home, config, clock, 500)
    await home.async_block_till_done(wait_background_tasks=True)
    assert not finished
    await step(home, config, clock, 130)
    await home.async_block_till_done(wait_background_tasks=True)
    assert len(finished) == 1


async def test_briefing(home, comma, calls, freezer):
    freezer.move_to("2026-11-24 07:15:00-08:00")
    home.states.async_set("weather.home", "snowy", {"temperature": -3, "temperature_unit": "°C"})
    home.states.async_set("binary_sensor.plug", "off")
    config = await start(home, leave_time="07:30:00", weather="weather.home", plug_sensor="binary_sensor.plug")
    car = config.runtime_data
    car.journey.away = False
    await car._minute(None)
    await car._minute(None)
    sent = calls["notify.mobile_app_phone"]
    assert len(sent) == 1 and "plugged in" in sent[0].data["message"] and "snow" in sent[0].data["message"]
    assert sent[0].data["title"] == "Leaving around 07:30"


async def test_offload(home, comma, calls, clock, tmp_path):
    home.config.allowlist_external_dirs = {str(tmp_path)}
    comma.routes = [{"routeId": "2026-01-01--10-00-00", "segments": [
        {"segmentName": "2026-01-01--10-00-00--0", "files": {"qlog": True, "rlog": True}},
        {"segmentName": "../../escape--1", "files": {"qlog": True}}]}]
    comma.files = {("2026-01-01--10-00-00--0", "qlog.zst"): b"q" * 100000, ("2026-01-01--10-00-00--0", "rlog.bz2"): b"r"}
    config = await start(home, offload_enabled=True, offload_folder=str(tmp_path), offload_full_logs=True, offload_script="script.train")
    finished = async_capture_events(home, "starpilot_offload_finished")
    await step(home, config, clock, 130)
    await home.async_block_till_done(wait_background_tasks=True)
    names = sorted(str(path.relative_to(tmp_path)) for path in Path(tmp_path).rglob("*") if path.is_file())
    assert names == [f"{DEVICE[:8]}/2026-01-01--10-00-00/0/qlog.zst", f"{DEVICE[:8]}/2026-01-01--10-00-00/0/rlog.bz2"]
    assert comma.updates == ["check"] and len(finished) == 1
    assert calls["script.turn_on"][0].data["variables"]["drives"] == ["2026-01-01--10-00-00"]
    await step(home, config, clock, 30000)
    await home.async_block_till_done(wait_background_tasks=True)
    assert len(finished) == 1


async def test_offload_stops_when_the_car_starts(home, comma, clock, tmp_path):
    home.config.allowlist_external_dirs = {str(tmp_path)}
    comma.routes = [{"routeId": "2026-01-01--10-00-00", "segments": [{"segmentName": "2026-01-01--10-00-00--0", "files": {"qlog": True}}]}]
    config = await start(home, offload_enabled=True, offload_folder=str(tmp_path))
    comma.state = "driving"
    await config.runtime_data.async_refresh()
    config.runtime_data.start_offload()
    await home.async_block_till_done(wait_background_tasks=True)
    assert config.runtime_data.offload_state["state"] == "paused"
    assert not config.runtime_data._offloaded


async def test_restart_keeps_what_matters_and_diagnostics_hide_it(home, comma, hass_client):
    from homeassistant.components.diagnostics import DOMAIN as DIAGNOSTICS
    from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry

    assert await async_setup_component(home, DIAGNOSTICS, {})
    config = await start(home)
    phone = config.runtime_data.phones.link("Phone")
    key, webhook_id = config.runtime_data.phones.rows[phone]["key"], config.runtime_data.webhook_id
    text = str(await get_diagnostics_for_config_entry(home, hass_client, config))
    assert not re.search(rf"{key}|{webhook_id}|{phone}|45\.0|-75\.0|192\.168|cover\.", text)
    assert await home.config_entries.async_reload(config.entry_id)
    assert phone in config.runtime_data.phones.rows and config.runtime_data.webhook_id == webhook_id
    assert await home.config_entries.async_remove(config.entry_id)
