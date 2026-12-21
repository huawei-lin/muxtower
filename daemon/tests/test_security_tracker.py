"""The incident tracker: pure, in bounded memory, on a fake clock (made-up addresses: 203.0.113.x, 198.51.100.x,
2001:db8::/32)."""

from datetime import UTC, datetime, timedelta

from muxtower.security.models import (
    DISTINCT_CAP,
    KEPT_ADDRESSES,
    AddressKind,
    FailureKind,
    IncidentState,
)
from muxtower.security.tracker import Address, Tracker, resumed
from muxtower.security.windows import Ring, address_key, step_of

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
A = Address("203.0.113.7", AddressKind.INTERNET)
B = Address("198.51.100.20", AddressKind.INTERNET)
TOKEN = FailureKind.DEVICE_TOKEN


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def fail(tracker: Tracker, n: int, start: float = 0, every: float = 1, address: Address = A) -> list[bool]:
    return [tracker.failed(TOKEN, address, at(start + i * every)) for i in range(n)]


def test_nine_in_ten_minutes_stay_quiet_and_the_tenth_opens() -> None:
    tracker = Tracker()
    assert fail(tracker, 9, every=60) == [False] * 9
    assert tracker.incident is None
    assert tracker.failed(TOKEN, A, at(9 * 60)) is True
    incident = tracker.snapshot(at(9 * 60))
    assert incident is not None and incident.attempts == 10 and incident.opened_at == T0


def test_ten_within_the_window_open_however_spread() -> None:
    tracker = Tracker()
    assert fail(tracker, 10, every=66)[-1] is True  # ten span 594 s
    assert tracker.incident is not None


def test_ten_spread_over_more_than_ten_minutes_do_not_open() -> None:
    tracker = Tracker()
    assert not any(fail(tracker, 30, every=70))  # any ten span 630 s
    assert tracker.incident is None


def test_steps_at_100_and_1000_wake_once_each() -> None:
    tracker = Tracker()
    woke = fail(tracker, 1000, every=0.1)
    assert [i + 1 for i, w in enumerate(woke) if w] == [10, 100, 1000]
    assert step_of(9) == 0 and step_of(10) == 10 and step_of(999) == 100 and step_of(1000) == 1000


def test_closes_after_an_hour_of_quiet_not_before() -> None:
    tracker = Tracker()
    fail(tracker, 10)
    last = at(9)
    assert tracker.tick(last + timedelta(seconds=3599)) == []
    ended = tracker.tick(last + timedelta(seconds=3600))
    assert len(ended) == 1 and ended[0].state is IncidentState.CLOSED
    assert ended[0].closed_at == last + timedelta(hours=1)
    assert tracker.incident is None


def test_a_failure_after_the_quiet_hour_ends_the_old_incident_first() -> None:
    tracker = Tracker()
    fail(tracker, 10)
    fail(tracker, 10, start=5000)
    ended = tracker.tick(at(5010))
    assert len(ended) == 1 and ended[0].attempts == 10
    assert tracker.incident is not None and tracker.incident.attempts == 10


def test_peak_in_ten_minutes_and_the_last_hour() -> None:
    tracker = Tracker()
    fail(tracker, 50, every=1)  # 50 within a minute
    fail(tracker, 20, start=1800, every=1)
    incident = tracker.snapshot(at(1830))
    assert incident is not None
    assert incident.peak_10min == 50 and incident.attempts == 70
    assert incident.attempts_last_hour == 70
    later = tracker.snapshot(at(3700))
    assert later is not None and later.attempts_last_hour == 20


def test_addresses_are_counted_by_ip_and_ipv6_by_its_64() -> None:
    assert address_key("2001:db8:1:2::5") == address_key("2001:db8:1:2:ffff::1") == "2001:db8:1:2::/64"
    assert address_key("::ffff:203.0.113.9") == "203.0.113.9"
    assert address_key("not an address <b>") == "invalid"
    assert address_key("203.0.113.9") == "203.0.113.9"


def test_the_65th_address_goes_to_other_attempts() -> None:
    tracker = Tracker()
    for i in range(KEPT_ADDRESSES + 6):
        tracker.failed(TOKEN, Address(f"198.51.100.{i}", AddressKind.INTERNET), at(i))
    incident = tracker.snapshot(at(100))
    assert incident is not None
    assert len(incident.addresses) == KEPT_ADDRESSES
    assert incident.other_attempts == 6
    assert incident.addresses_distinct == KEPT_ADDRESSES + 6 and not incident.addresses_capped


def test_distinct_addresses_stop_at_the_cap_and_memory_stays_bounded() -> None:
    tracker = Tracker()
    for i in range(100_000):
        address = Address(f"10.{i >> 16 & 255}.{i >> 8 & 255}.{i & 255}", AddressKind.PRIVATE)
        tracker.failed(TOKEN, address, at(i * 0.001))
    incident = tracker.incident
    assert incident is not None
    assert len(incident.addresses) == KEPT_ADDRESSES and len(incident.distinct) == DISTINCT_CAP
    assert incident.capped and incident.attempts == 100_000
    assert len(incident.window.counts) == 60 and len(incident.hour.counts) == 60
    snap = tracker.snapshot(at(100))
    assert snap is not None and snap.addresses_capped and snap.addresses_distinct == DISTINCT_CAP


def test_counts_by_kind() -> None:
    tracker = Tracker()
    fail(tracker, 8)
    tracker.failed(FailureKind.PAIR_CODE, B, at(8))
    tracker.failed(FailureKind.PAIR_CODE, B, at(9))
    incident = tracker.snapshot(at(10))
    assert incident is not None
    assert {k.kind: k.attempts for k in incident.by_kind} == {TOKEN: 8, FailureKind.PAIR_CODE: 2}
    assert [a.address for a in incident.addresses] == ["203.0.113.7", "198.51.100.20"]


def test_resumed_counts_on_from_what_was_stored() -> None:
    tracker = Tracker()
    fail(tracker, 30)
    stored = tracker.snapshot(at(30))
    assert stored is not None
    stored = stored.model_copy(update={"incident_id": 4})
    again = Tracker()
    again.resume(stored)
    assert again.failed(TOKEN, B, at(40)) is False
    snap = again.snapshot(at(41))
    assert snap is not None and snap.incident_id == 4 and snap.attempts == 31 and snap.addresses_distinct == 2
    assert resumed(stored).peak == stored.peak_10min


def test_ring_drops_old_buckets_and_ignores_a_clock_going_back() -> None:
    ring = Ring(6, 10)
    ring.add(0)
    ring.add(15)
    assert ring.sum(59) == 2
    assert ring.sum(65) == 1  # the bucket of 0 s is gone
    ring.add(30)  # earlier than the newest bucket: counted in it
    assert ring.sum(65) == 2
    assert ring.sum(1000) == 0
