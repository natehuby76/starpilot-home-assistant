"""A short-lived page that hands a phone link to the StarPilot app when the QR code is on the same phone."""

from __future__ import annotations

from html import escape
import secrets
import time

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import DOMAIN

LIFETIME = 600
KEY = f"{DOMAIN}_links"

PAGE = """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><meta name=referrer content=no-referrer>
<title>Link StarPilot</title><style>body{{font:17px -apple-system,system-ui,sans-serif;background:#0b0918;color:#f3effc;display:grid;place-items:center;
min-height:90vh;text-align:center;margin:24px}}a{{display:inline-block;margin-top:20px;padding:15px 28px;border-radius:16px;background:#7558b0;color:#fff;
text-decoration:none;font-weight:600}}p{{color:#c3b8d6;max-width:21em}}</style><main><h1>Link this phone</h1>
<p>This opens the StarPilot app and connects it to your home.</p><a href="{uri}">Open StarPilot</a></main>"""


def offer_link(hass: HomeAssistant, uri: str) -> str:
    links: dict[str, tuple[float, str]] = hass.data.setdefault(KEY, {})
    now = time.monotonic()
    for token in [token for token, row in links.items() if now - row[0] > LIFETIME]:
        del links[token]
    token = secrets.token_urlsafe(32)
    links[token] = (now, uri)
    return f"/api/{DOMAIN}/link/{token}"


class LinkView(HomeAssistantView):
    url = f"/api/{DOMAIN}/link/{{token}}"
    name = f"api:{DOMAIN}:link"
    requires_auth = False

    async def get(self, request: web.Request, token: str) -> web.Response:
        row = request.app[KEY_HASS].data.get(KEY, {}).get(token)
        if row is None or time.monotonic() - row[0] > LIFETIME:
            return web.Response(status=404, text="This link has expired. Start again from the StarPilot options.")
        return web.Response(text=PAGE.format(uri=escape(row[1], quote=True)), content_type="text/html",
                            headers={"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
