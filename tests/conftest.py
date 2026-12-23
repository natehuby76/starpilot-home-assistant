import json
import time

import pytest
from aiohttp import web

from custom_components.starpilot import client as client_module
from custom_components.starpilot.const import CONF_DEVICE, DOMAIN
from pytest_homeassistant_custom_component.common import MockConfigEntry

DEVICE = "0123456789abcdef0123456789abcdef"
HOME = (45.0, -75.0)


class FakeComma:
    """A comma running Galaxy, with the pages the integration uses."""

    def __init__(self):
        self.device = DEVICE
        self.state = "parked"
        self.location = {"latitude": HOME[0], "longitude": HOME[1], "live": True}
        self.trip = None
        self.prediction = None
        self.health = {"batteryVoltage": 12.6, "cpuTempC": 50, "freeGiB": 60, "totalGiB": 100}
        self.last_drive = None
        self.modern = True
        self.requests = []
        self.boxes = {}
        self.paired = False
        self.sessions = 0
        self.updates = []
        self.routes = []
        self.files = {}

    def app(self):
        app = web.Application()
        app.router.add_get("/data/runtime.json", self.runtime)
        app.router.add_get("/api/auth/session", self.session)
        app.router.add_get("/api/galaxy/session", self.tunnel)
        app.router.add_get("/api/home/status", self.status)
        app.router.add_post("/api/home/publish", self.publish)
        app.router.add_get("/api/device/state", self.old_state)
        app.router.add_post("/api/software/action", self.software)
        app.router.add_get("/api/recordings/local", self.recordings)
        app.router.add_get("/api/recordings/files/{segment}/{name}", self.file)
        return app

    def allowed(self, request):
        if request.cookies.get("galaxy_session") != f"session-{self.sessions}":
            raise web.HTTPUnauthorized

    async def runtime(self, request):
        return web.json_response({"monitor": "local", "device": self.device})

    async def session(self, request):
        self.sessions += 1
        response = web.json_response({"localAccess": True})
        response.set_cookie("galaxy_session", f"session-{self.sessions}")
        return response

    async def tunnel(self, request):
        self.allowed(request)
        return web.json_response({"paired": self.paired, "slug": "abc123def456", "sessionToken": "t" * 40})

    async def status(self, request):
        self.allowed(request)
        if not self.modern:
            raise web.HTTPNotFound
        return web.json_response({"schemaVersion": 1, "device": self.device, "state": self.state, "location": self.location, "trip": self.trip,
                                  "prediction": self.prediction, "health": self.health, "lastDrive": self.last_drive, "requests": self.requests})

    async def publish(self, request):
        self.allowed(request)
        assert request.headers["Origin"].startswith("http://")
        self.boxes = (await request.json())["phones"]
        pending, self.requests = self.requests, []
        return web.json_response({"requests": pending})

    async def old_state(self, request):
        self.allowed(request)
        return web.json_response({"state": self.state})

    async def software(self, request):
        self.allowed(request)
        self.updates.append(json.loads(await request.text())["action"])
        return web.json_response({})

    async def recordings(self, request):
        self.allowed(request)
        return web.json_response({"routes": self.routes})

    async def file(self, request):
        self.allowed(request)
        data = self.files.get((request.match_info["segment"], request.match_info["name"]))
        if data is None:
            raise web.HTTPNotFound
        return web.Response(body=data)


@pytest.fixture(autouse=True)
def _integrations(enable_custom_integrations):
    return


@pytest.fixture
async def comma(aiohttp_server, monkeypatch, socket_enabled):
    fake = FakeComma()
    server = await aiohttp_server(fake.app())
    monkeypatch.setattr(client_module, "PORT", server.port)
    monkeypatch.setattr(client_module, "private_host", lambda host: "127.0.0.1")
    fake.server = server
    return fake


@pytest.fixture
async def home(hass):
    hass.config.latitude, hass.config.longitude = HOME
    hass.states.async_set("zone.home", "0", {"latitude": HOME[0], "longitude": HOME[1], "radius": 100})
    hass.states.async_set("sun.sun", "below_horizon")
    hass.states.async_set("cover.garage", "closed", {"device_class": "garage", "friendly_name": "Garage"})
    hass.states.async_set("light.porch", "off", {"friendly_name": "Porch"})
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Kitchen"})
    hass.states.async_set("climate.hall", "heat", {"temperature": 16})
    return hass


def entry(**options):
    chosen = {"garage_doors": ["cover.garage"], "arrival_lights": ["light.porch"], "left_behind_lights": ["light.kitchen", "light.porch"],
              "arrival_climate": ["climate.hall"], "notify": ["mobile_app_phone"], **options}
    return MockConfigEntry(domain=DOMAIN, title="StarPilot", unique_id=DEVICE, data={"host": "192.168.1.50", CONF_DEVICE: DEVICE}, options=chosen)


def drive(route="route-1", start=None, minutes=20, meters=15000):
    start = start or time.time() - minutes * 60
    return {"routeId": route, "complete": True, "startTime": start, "endTime": start + minutes * 60, "distanceMeters": meters,
            "durationSeconds": minutes * 60, "engagedSeconds": minutes * 45, "takeovers": 2, "distractedMoments": 0}
