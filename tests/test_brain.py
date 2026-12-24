from datetime import date, datetime, timedelta

import pytest

from custom_components.starpilot.brain import Habits, Health, Home, Journey, distance, energy_used, morning_nudges
from custom_components.starpilot.model import Status

HOME = Home((45.0, -75.0), 100)


def at(meters, *, state="driving", destination=None, remaining=None, prediction=None, confidence=0.0):
    return Status(state=state, location=(45.0 + meters / 111195, -75.0), live=True, destination=destination, remaining=remaining,
                  prediction=prediction, confidence=confidence)


def drive_home(journey, start=8000, speed=14, step=15, **fields):
    seen, now, gap = [], 1000.0, start
    while gap > 0:
        for event in journey.update(now, at(gap, **fields), HOME, local=False, lead=300):
            seen.append((event, gap))
        now, gap = now + step, gap - speed * step
    return seen


def test_approaching_and_home_happen_once():
    seen = drive_home(Journey(away=True))
    assert [event for event, _ in seen] == ["approaching", "home"]
    assert 2000 < seen[0][1] < 4000


def test_another_destination_is_not_a_trip_home():
    seen = drive_home(Journey(away=True), destination=(45.0, -74.9), remaining=100)
    assert [event for event, _ in seen] == ["home"]


def test_a_route_home_uses_its_own_time():
    journey = Journey(away=True)
    assert journey.update(0, at(20000, destination=(45.0, -75.0), remaining=900), HOME, local=False, lead=300) == []
    assert journey.update(15, at(19000, destination=(45.0, -75.0), remaining=290), HOME, local=False, lead=300) == ["approaching"]


def test_driving_past_does_not_repeat():
    journey, events = Journey(away=True), []
    for index, gap in enumerate([4000, 3800, 3600, 3400, 3200, 3000, 2800, 3000, 2800, 2600, 2400]):
        events += journey.update(index * 15.0, at(gap), HOME, local=False, lead=300)
    assert events == ["approaching"]


def test_leaving_needs_distance_and_the_first_sight_is_silent():
    journey = Journey()
    assert journey.update(0, at(5000, state="parked"), HOME, local=False, lead=300) == []
    assert journey.away is True
    journey = Journey(away=False)
    assert journey.update(1000, at(0), HOME, local=True, lead=300) == []
    assert journey.update(1015, at(180), HOME, local=False, lead=300) == []
    assert journey.update(1030, at(400), HOME, local=False, lead=300) == ["left"]
    assert journey.departed_at == 1000


def test_distances_can_be_chosen():
    home = Home((45.0, -75.0), 100, near=500, left=1000)
    journey = Journey(away=False)
    assert journey.update(0, at(900), home, local=False, lead=300) == []
    assert journey.update(15, at(1050), home, local=False, lead=300) == ["left"]
    assert journey.update(30, at(600, state="parked"), home, local=False, lead=300) == []
    assert journey.update(45, at(450), home, local=False, lead=300) == ["home"]
    assert (Home((45.0, -75.0), 400).reach, Home((45.0, -75.0), 400).edge) == (400, 550)
    assert Home((45.0, -75.0), 400, left=200).edge == 450


def test_a_car_without_internet_left_when_it_vanished_driving():
    journey = Journey(away=False)
    journey.update(0, at(0), HOME, local=True, lead=300)
    assert journey.update(60, None, HOME, local=False, lead=300) == []
    assert journey.update(200, None, HOME, local=False, lead=300) == ["left"]
    assert journey.update(4000, at(0), HOME, local=True, lead=300) == ["home"]


def test_a_parked_car_going_to_sleep_did_not_leave():
    journey = Journey(away=False)
    journey.update(0, at(0, state="parked"), HOME, local=True, lead=300)
    assert journey.update(9000, None, HOME, local=False, lead=300) == []
    assert journey.away is False


def test_usual_leave_time():
    habits, monday = Habits(), datetime(2026, 11, 2, 7, 40)
    for week in range(3):
        for day in range(5):
            habits.left(monday + timedelta(weeks=week, days=day, minutes=day))
            habits.finished(1500)
    usual = habits.usual(date(2026, 11, 24))
    assert usual is not None and usual[0].hour == 7 and 40 <= usual[0].minute <= 44 and usual[1] == 1500
    assert habits.usual(date(2026, 11, 28)) is None


def test_alerts_wait_then_clear():
    health = Health()
    hot = Status(state="parked", temperature=99, voltage=11.2, free_gib=50)
    assert health.update(0, hot, 11.8) == []
    assert health.update(130, hot, 11.8) == ["hot"]
    assert health.update(700, hot, 11.8) == ["battery"]
    assert health.update(760, hot, 11.8) == []
    health.update(800, Status(state="driving", temperature=60, voltage=14, free_gib=50), 11.8)
    assert health.active == set()


@pytest.mark.parametrize(("unit", "average", "expected"), [("l_100km", 8, 8), ("mpg_us", 29.4, 2.11), ("mpg_uk", 35.3, 8.0), ("kwh_100km", 16, 16)])
def test_energy(unit, average, expected):
    assert energy_used(100_000, average, unit) == pytest.approx(expected, abs=0.02)


def test_nudges():
    assert morning_nudges(temperature_c=-4, condition="sunny", plugged_in=False) == ["The car isn't plugged in.", "Allow time to scrape the windshield."]
    assert morning_nudges(temperature_c=12, condition="rainy", plugged_in=None) == []


def test_distance():
    assert distance((45, -75), (46, -75)) == pytest.approx(111195, rel=0.001)
