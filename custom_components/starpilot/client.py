"""Talks to Galaxy on the comma: directly at home, through the car's own Galaxy tunnel when away."""

from __future__ import annotations

import asyncio
from http.cookies import CookieError, SimpleCookie
import ipaddress
import json
import re
import time
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import PORT, TUNNEL_ORIGIN

DEVICE_ID = re.compile(r"[0-9a-f]{32}\Z")
SLUG = re.compile(r"[A-Za-z0-9]{16}\Z")
TOKEN = re.compile(r"[A-Za-z0-9%_.=~-]{16,512}\Z")
MAX_BODY = 4 * 1024 * 1024
LAN_RETRY_SECONDS = 25


class GalaxyError(Exception):
    """The comma could not be reached or answered with something unusable."""


class GalaxyMissing(GalaxyError):
    """This StarPilot version does not have the requested page."""


class WrongDevice(GalaxyError):
    """A different comma answered."""


def private_host(host: str) -> str:
    address = ipaddress.ip_address(host)
    if address.version != 4 or not address.is_private or address.is_loopback or address.is_unspecified:
        raise ValueError("Not a home network address")
    return str(address)


class GalaxyClient:
    def __init__(self, session: aiohttp.ClientSession, host: str | None, device: str | None = None,
                 tunnel: dict[str, str] | None = None, *, clock=time.monotonic) -> None:
        self._session = session
        self.host = host
        self.device = device
        self.tunnel = tunnel if self._valid_tunnel(tunnel) else None
        self._clock = clock
        self._cookie: str | None = None
        self._verified_tunnel = False
        self._lan_retry = 0.0
        self.local = False

    @staticmethod
    def _valid_tunnel(value: Any) -> bool:
        return (isinstance(value, dict) and isinstance(value.get("slug"), str) and SLUG.match(value["slug"]) is not None
                and isinstance(value.get("token"), str) and TOKEN.match(value["token"]) is not None)

    def set_host(self, host: str) -> None:
        if host != self.host:
            self.host, self._cookie = host, None
        self._lan_retry = 0.0

    async def _send(self, base: str, path: str, *, method: str, cookie: str | None, origin: str, payload: Any,
                    timeout: float) -> tuple[int, bytes, Any]:
        headers = {"Accept": "application/json"}
        if cookie:
            headers["Cookie"] = f"galaxy_session={cookie}"
        body = None
        if method != "GET":
            headers.update({"Origin": origin, "Content-Type": "application/json"})
            body = json.dumps(payload, separators=(",", ":")).encode()
        try:
            async with self._session.request(method, base + path, headers=headers, data=body, allow_redirects=False,
                                             timeout=aiohttp.ClientTimeout(total=timeout)) as response:
                raw = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    raw += chunk
                    if len(raw) > MAX_BODY:
                        raise GalaxyError("The comma sent too much data")
                return response.status, bytes(raw), response.headers
        except (aiohttp.ClientError, TimeoutError, OSError) as error:
            raise GalaxyError(f"{type(error).__name__} while contacting the comma") from error

    @staticmethod
    def _json(raw: bytes) -> dict[str, Any]:
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as error:
            raise GalaxyError("The comma sent an unreadable answer") from error
        if not isinstance(value, dict):
            raise GalaxyError("The comma sent an unexpected answer")
        return value

    @property
    def _lan(self) -> str:
        if self.host is None:
            raise GalaxyError("No home address for the comma")
        return f"http://{private_host(self.host)}:{PORT}"

    async def _lan_cookie(self) -> str:
        if self._cookie is not None:
            return self._cookie
        base = self._lan
        status, raw, headers = await self._send(base, "/data/runtime.json", method="GET", cookie=None, origin=base, payload=None, timeout=5)
        runtime = self._json(raw) if status == 200 else {}
        device = runtime.get("device")
        if runtime.get("monitor") != "local" or not isinstance(device, str) or DEVICE_ID.match(device) is None:
            raise GalaxyError("That address is not a comma running Galaxy")
        if self.device is not None and device != self.device:
            raise WrongDevice("A different comma answered at the saved address")
        status, raw, headers = await self._send(base, "/api/auth/session", method="GET", cookie=None, origin=base, payload=None, timeout=5)
        if status != 200 or self._json(raw).get("localAccess") is not True:
            raise GalaxyError("The comma did not allow a home network session")
        cookie: SimpleCookie = SimpleCookie()
        for value in headers.getall("Set-Cookie", []):
            try:
                cookie.load(value)
            except CookieError:
                continue
        if "galaxy_session" not in cookie:
            raise GalaxyError("The comma did not open a session")
        self.device, self._cookie = device, cookie["galaxy_session"].value
        return self._cookie

    async def _via_lan(self, path: str, method: str, payload: Any, timeout: float) -> tuple[int, bytes]:
        for attempt in range(2):
            cookie = await self._lan_cookie()
            base = self._lan
            status, raw, _ = await self._send(base, path, method=method, cookie=cookie, origin=base, payload=payload, timeout=timeout)
            if status == 401 and attempt == 0:
                self._cookie = None
                continue
            return status, raw
        raise GalaxyError("The comma did not accept the session")

    async def _via_tunnel(self, path: str, method: str, payload: Any, timeout: float) -> tuple[int, bytes]:
        if self.tunnel is None:
            raise GalaxyError("The Galaxy tunnel is not set up on this comma")
        base = f"{TUNNEL_ORIGIN}/{self.tunnel['slug']}"
        if not self._verified_tunnel:
            status, raw, _ = await self._send(base, "/data/runtime.json", method="GET", cookie=self.tunnel["token"],
                                              origin=TUNNEL_ORIGIN, payload=None, timeout=15)
            if status != 200:
                raise GalaxyError("The car is offline")
            if self._json(raw).get("device") != self.device:
                raise WrongDevice("A different comma answered on the tunnel")
            self._verified_tunnel = True
        status, raw, _ = await self._send(base, path, method=method, cookie=self.tunnel["token"], origin=TUNNEL_ORIGIN,
                                          payload=payload, timeout=max(timeout, 15))
        return status, raw

    async def request(self, path: str, *, method: str = "GET", payload: Any = None, timeout: float = 10,
                      local_only: bool = False) -> dict[str, Any]:
        failure: GalaxyError | None = None
        answer = None
        if self.host is not None and (local_only or self.local or self._clock() >= self._lan_retry):
            try:
                answer = await self._via_lan(path, method, payload, timeout)
                self.local = True
            except GalaxyError as error:
                failure = error
                self.local, self._cookie = False, None
                self._lan_retry = self._clock() + LAN_RETRY_SECONDS
        if answer is None and not local_only:
            try:
                answer = await self._via_tunnel(path, method, payload, timeout)
            except GalaxyError as error:
                self._verified_tunnel = False
                raise failure if self.tunnel is None and failure is not None else error from error
        if answer is None:
            raise failure or GalaxyError("The comma is not on the home network")
        status, raw = answer
        if status in (404, 405):
            raise GalaxyMissing(f"Not available on this StarPilot version: {path.split('?')[0]}")
        if status != 200:
            raise GalaxyError(f"The comma answered with HTTP {status}")
        return self._json(raw)

    async def identify(self) -> str:
        await self._lan_cookie()
        assert self.device is not None
        self.local = True
        return self.device

    async def refresh_tunnel(self) -> bool | None:
        """The tunnel link is only ever learned over the home network. None when it could not be read."""
        try:
            value = await self.request("/api/galaxy/session", local_only=True)
        except GalaxyError:
            return None
        tunnel = {"slug": value.get("slug"), "token": value.get("sessionToken")}
        self.tunnel = tunnel if value.get("paired") is True and self._valid_tunnel(tunnel) else None
        self._verified_tunnel = False
        return self.tunnel is not None

    async def status(self) -> dict[str, Any]:
        """One status document, assembled from older pages when this StarPilot version predates it."""
        try:
            return {**await self.request("/api/home/status"), "mailbox": True}
        except GalaxyMissing:
            pass

        async def optional(path: str) -> dict[str, Any]:
            try:
                return await self.request(path)
            except GalaxyError:
                return {}

        state = await self.request("/api/device/state")
        navigation, system, drives = await asyncio.gather(optional("/api/navigation/status"), optional("/api/system/summary"),
                                                          optional("/api/drives/stats"))
        instruction = navigation.get("instruction") if isinstance(navigation.get("instruction"), dict) else {}
        destination = navigation.get("destination") if isinstance(navigation.get("destination"), dict) else None
        location = navigation.get("location") if isinstance(navigation.get("location"), dict) else None
        vitals = system.get("vitals") if isinstance(system.get("vitals"), dict) else {}
        storage = system.get("storage") if isinstance(system.get("storage"), dict) else {}
        return {
            "schemaVersion": 1,
            "mailbox": False,
            "device": self.device,
            "state": state.get("state"),
            "location": {**location, "live": not location.get("lastKnown", False)} if location else None,
            "trip": {**destination, "remainingSeconds": instruction.get("remainingDurationSeconds"),
                     "remainingMeters": instruction.get("remainingDistanceMeters"),
                     "arrived": navigation.get("status") == "arrived"} if destination else None,
            "prediction": None,
            "health": {**vitals, "batteryVoltage": system.get("batteryVoltage"), "freeGiB": storage.get("freeGiB"),
                       "totalGiB": storage.get("totalGiB")},
            "lastDrive": drives.get("lastDrive"),
            "requests": [],
        }

    async def publish(self, phones: dict[str, str]) -> list[dict[str, str]]:
        answer = await self.request("/api/home/publish", method="POST", payload={"phones": phones})
        requests = answer.get("requests")
        return requests if isinstance(requests, list) else []

    async def check_updates(self) -> None:
        await self.request("/api/software/action", method="POST", payload={"action": "check"}, timeout=30, local_only=True)

    async def recordings(self) -> dict[str, Any]:
        return await self.request("/api/recordings/local", timeout=30, local_only=True)

    async def download(self, segment: str, filename: str, write) -> bool:
        """Stream one closed log over the home network. False when the comma no longer has it."""
        cookie = await self._lan_cookie()
        url = f"{self._lan}/api/recordings/files/{quote(segment, safe='')}/{quote(filename, safe='')}"
        try:
            async with self._session.get(url, headers={"Cookie": f"galaxy_session={cookie}"}, allow_redirects=False,
                                         timeout=aiohttp.ClientTimeout(total=600, sock_read=30)) as response:
                if response.status == 401:
                    self._cookie = None
                    raise GalaxyError("The comma session expired")
                if response.status == 404:
                    return False
                if response.status != 200:
                    raise GalaxyError(f"The comma answered with HTTP {response.status}")
                expected, received = response.content_length, 0
                async for chunk in response.content.iter_chunked(262144):
                    received += len(chunk)
                    await write(chunk)
                if expected is not None and received != expected:
                    raise GalaxyError("The log download was cut short")
                return True
        except (aiohttp.ClientError, TimeoutError, OSError) as error:
            raise GalaxyError(f"{type(error).__name__} while downloading a log") from error
