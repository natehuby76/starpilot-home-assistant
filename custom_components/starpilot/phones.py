"""Linked phones. Messages are sealed end to end, so neither the comma nor any relay can read or forge them."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable
import json
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAX_PHONES = 8
MAX_AGE_SECONDS = 90
UNUSED_SECONDS = 3600
PHONE_ID = re.compile(r"[0-9a-f]{16}\Z")
REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z")
ACTIONS = ("sync", "garage_open", "garage_close", "lights_off", "arrival", "dismiss")


def _cipher(key: bytes, direction: str) -> ChaCha20Poly1305:
    return ChaCha20Poly1305(HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=f"starpilot-home/1/{direction}".encode()).derive(key))


def seal(key: bytes, phone: str, direction: str, message: dict[str, Any]) -> str:
    nonce = secrets.token_bytes(12)
    plain = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode()
    return base64.b64encode(nonce + _cipher(key, direction).encrypt(nonce, plain, phone.encode())).decode()


def unseal(key: bytes, phone: str, direction: str, sealed: str) -> dict[str, Any] | None:
    try:
        raw = base64.b64decode(sealed, validate=True)
        if len(raw) < 28:
            return None
        value = json.loads(_cipher(key, direction).decrypt(raw[:12], raw[12:], phone.encode()))
        return value if isinstance(value, dict) else None
    except (InvalidTag, ValueError, binascii.Error, UnicodeError, RecursionError):
        return None


class Phones:
    def __init__(self, rows: dict[str, dict[str, Any]] | None = None, *, clock: Callable[[], float] = time.time) -> None:
        self.rows = {phone: row for phone, row in (rows or {}).items()
                     if PHONE_ID.match(phone) and isinstance(row, dict) and isinstance(row.get("key"), str)}
        self._clock = clock
        self._handled: dict[str, float] = {}
        self._sequence = 0
        self._started = clock()

    def _key(self, phone: str) -> bytes:
        return base64.urlsafe_b64decode(self.rows[phone]["key"] + "=")

    def link(self, name: str | None = None) -> str:
        self.prune()
        if len(self.rows) >= MAX_PHONES:
            raise ValueError("Too many linked phones")
        if name is None:
            taken = {row.get("name") for row in self.rows.values()}
            name = next(name for name in ("Phone", *(f"Phone {number}" for number in range(2, MAX_PHONES + 2))) if name not in taken)
        phone = secrets.token_hex(8)
        self.rows[phone] = {"name": name.strip()[:40] or "Phone", "key": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="),
                            "added": self._clock(), "seen": None}
        return phone

    def unlink(self, phone: str) -> None:
        self.rows.pop(phone, None)

    def prune(self) -> bool:
        """A link that no phone ever picked up stops working after an hour."""
        now = self._clock()
        stale = [phone for phone, row in self.rows.items() if row.get("seen") is None and now - row.get("added", 0) > UNUSED_SECONDS]
        for phone in stale:
            del self.rows[phone]
        return bool(stale)

    def uri(self, phone: str, *, home: str, hooks: list[str]) -> str:
        fields = [("v", "1"), ("id", phone), ("key", self.rows[phone]["key"]), ("home", home[:40]), *(("hook", hook) for hook in hooks[:2])]
        return "starpilot://home-link?" + urlencode(fields)

    def seal_all(self, message: dict[str, Any]) -> dict[str, str]:
        return {phone: self.seal(phone, message) for phone in self.rows}

    def seal(self, phone: str, message: dict[str, Any]) -> str:
        self._sequence = max(self._sequence + 1, int(self._clock() * 1000))
        return seal(self._key(phone), phone, "to-phone", {"v": 1, "seq": self._sequence, "at": round(self._clock()), "home": message})

    def open(self, phone: Any, sealed: Any) -> dict[str, Any] | None:
        """A fresh request from a linked phone, at most once."""
        if not isinstance(phone, str) or phone not in self.rows or not isinstance(sealed, str) or len(sealed) > 4096:
            return None
        message = unseal(self._key(phone), phone, "to-home", sealed)
        if message is None or message.get("v") != 1 or message.get("action") not in ACTIONS:
            return None
        now, sent, request = self._clock(), message.get("at"), message.get("id")
        if isinstance(sent, bool) or not isinstance(sent, (int, float)) or abs(now - sent) > MAX_AGE_SECONDS:
            return None
        if sent < self._started - 1:
            # Requests handled before a restart are forgotten, so older ones are refused.
            return None
        if not isinstance(request, str) or REQUEST_ID.match(request) is None:
            return None
        self._handled = {key: at for key, at in self._handled.items() if now - at <= 2 * MAX_AGE_SECONDS + 30}
        if request in self._handled:
            return None
        self._handled[request] = now
        self.rows[phone]["seen"] = now
        return message
