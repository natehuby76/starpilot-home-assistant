"""Copies finished drive logs off the comma while the car is parked at home."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import re
import shutil
from typing import Any

from homeassistant.core import HomeAssistant

from .client import GalaxyClient

ROUTE = re.compile(r"[A-Za-z0-9|_-]{8,80}\Z")
SEGMENT = re.compile(r"[A-Za-z0-9|_-]{8,90}--[0-9]{1,6}\Z")
KEEP_FREE_BYTES = 5 * 1024**3
MAX_DONE = 2000


class OffloadStopped(Exception):
    """The car started, or the destination cannot take more."""


def _prepare(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder).free < KEEP_FREE_BYTES:
        raise OffloadStopped("The log folder is nearly full")


async def copy_file(hass: HomeAssistant, client: GalaxyClient, segment: str, folder: Path, kind: str) -> bool:
    for name in (f"{kind}.zst", f"{kind}.bz2"):
        target = folder / name
        if await hass.async_add_executor_job(target.is_file):
            return True
        partial = folder / f".{name}.part"
        handle = await hass.async_add_executor_job(partial.open, "wb")
        found = False
        try:
            found = await client.download(segment, name, lambda chunk, out=handle: hass.async_add_executor_job(out.write, chunk))
        finally:
            await hass.async_add_executor_job(handle.close)
            if not found:
                await hass.async_add_executor_job(lambda path=partial: path.unlink(missing_ok=True))
        if found:
            await hass.async_add_executor_job(partial.replace, target)
            return True
    return False


async def run(hass: HomeAssistant, client: GalaxyClient, root: Path, *, full: bool, done: list[str],
              allowed: Callable[[], bool], progress: Callable[[int, int], None]) -> list[str]:
    """Returns the drives copied this time. Drives copied before are never fetched again."""
    listing = await client.recordings()
    routes = [row for row in listing.get("routes", []) if isinstance(row, dict) and isinstance(row.get("routeId"), str)
              and ROUTE.match(row["routeId"]) and row["routeId"] not in done and isinstance(row.get("segments"), list)]
    copied: list[str] = []
    for index, route in enumerate(routes):
        progress(index, len(routes))
        folder = root / route["routeId"].replace("|", "_")
        complete = True
        for segment in route["segments"]:
            if not allowed():
                raise OffloadStopped("The car started")
            name = segment.get("segmentName") if isinstance(segment, dict) else None
            files: Any = segment.get("files") if isinstance(segment, dict) else None
            if not isinstance(name, str) or SEGMENT.match(name) is None or not isinstance(files, dict):
                continue
            target = folder / name.rsplit("--", 1)[1]
            await hass.async_add_executor_job(_prepare, target)
            for kind in ("qlog", "rlog") if full else ("qlog",):
                if files.get(kind) is True:
                    complete = await copy_file(hass, client, name, target, kind) and complete
        if complete:
            done.append(route["routeId"])
            copied.append(route["routeId"])
    del done[:-MAX_DONE]
    progress(len(routes), len(routes))
    return copied
