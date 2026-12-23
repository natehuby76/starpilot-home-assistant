import base64
import json
from pathlib import Path

from custom_components.starpilot.phones import Phones, seal, unseal

VECTOR = json.loads((Path(__file__).parent / "vector.json").read_text())


def request(phones, phone, action="garage_open", request_id="a" * 32, at=1000.0, **extra):
    return seal(phones._key(phone), phone, "to-home", {"v": 1, "id": request_id, "at": at, "action": action, **extra})


def phones(now):
    book = Phones(clock=lambda: now[0])
    return book, book.link("Phone")


def test_shared_vector_opens():
    key = base64.urlsafe_b64decode(VECTOR["key"] + "=")
    for direction in ("to-phone", "to-home"):
        assert unseal(key, VECTOR["phone"], direction, VECTOR[direction]["sealed"]) == VECTOR[direction]["message"]
    assert unseal(key, VECTOR["phone"], "to-home", VECTOR["to-phone"]["sealed"]) is None


def test_requests_work_once_while_fresh():
    now = [1000.0]
    book, phone = phones(now)
    sealed = request(book, phone)
    assert book.open(phone, sealed)["action"] == "garage_open"
    assert book.open(phone, sealed) is None
    now[0] = 1200.0
    assert book.open(phone, request(book, phone, request_id="b" * 32)) is None
    assert book.open(phone, request(book, phone, request_id="c" * 32, at=1200, action="unlock")) is None


def test_requests_from_before_a_restart_are_refused():
    now = [1000.0]
    book, phone = phones(now)
    sealed = request(book, phone)
    now[0] = 1030.0
    assert Phones(book.rows, clock=lambda: now[0]).open(phone, sealed) is None


def test_forged_and_foreign_requests_are_refused():
    now = [1000.0]
    book, phone = phones(now)
    other = book.link("Other")
    assert book.open(phone, request(book, other)) is None
    assert book.open("f" * 16, request(book, phone)) is None
    assert book.open(phone, "!!") is None
    book.unlink(phone)
    assert book.open(phone, "AAAA") is None


def test_unused_links_expire_and_used_ones_stay():
    now = [1000.0]
    book, phone = phones(now)
    used = book.link("Used")
    book.open(used, request(book, used))
    now[0] += 3700
    assert book.prune() is True
    assert list(book.rows) == [used] and phone not in book.rows
