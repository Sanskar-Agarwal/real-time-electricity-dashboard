from __future__ import annotations

import threading
from datetime import timedelta

from nem_dashboard.live_state import HistoryPoint, LiveStore
from nem_dashboard.models import PublisherStatus
from tests.factories import STEP, T0, facility, market, store_with


def test_valid_payloads_update_state_and_bump_the_version() -> None:
    store = LiveStore(now=lambda: T0)
    store.handle("nem/v1/facility/NSW1/BAYSW", facility("BAYSW").to_bytes())
    snapshot = store.snapshot()
    assert snapshot.version == 1
    assert snapshot.facilities["BAYSW"].power_mw == 100.0
    assert snapshot.last_message_at == T0
    assert snapshot.messages_received == 1


def test_malformed_payloads_are_counted_and_ignored() -> None:
    store = LiveStore()
    store.handle("nem/v1/facility/NSW1/X", b'{"kind": "facility"}')
    store.handle("nem/v1/market/NSW1", b"not json")
    snapshot = store.snapshot()
    assert snapshot.version == 0
    assert snapshot.messages_rejected == 2
    assert snapshot.facilities == {}


def test_late_readings_join_history_without_replacing_the_latest() -> None:
    store = store_with(facility("A", power=50, at=T0 + STEP), facility("A", power=40, at=T0))
    snapshot = store.snapshot()
    assert snapshot.facilities["A"].power_mw == 50
    assert snapshot.facility_history[T0]["A"] == HistoryPoint("NSW1", "coal", 40, 0.0)


def test_replayed_retained_messages_are_idempotent() -> None:
    reading = facility("A", power=50)
    store = store_with(reading, reading)
    assert store.snapshot().facility_history == {T0: {"A": HistoryPoint("NSW1", "coal", 50, 0.0)}}


def test_history_is_pruned_to_the_window() -> None:
    store = LiveStore(history=timedelta(minutes=10))
    for step in range(5):
        store.apply(facility("A", at=T0 + step * STEP))
        store.apply(market(at=T0 + step * STEP))
    snapshot = store.snapshot()
    assert sorted(snapshot.facility_history) == [T0 + 2 * STEP, T0 + 3 * STEP, T0 + 4 * STEP]
    assert len(snapshot.market_history["NSW1"]) == 3


def test_market_and_status_messages() -> None:
    status = PublisherStatus(state="online", updated_at=T0, version="1.0.0")
    store = store_with(market("SA1", price=-30), market("SA1", price=55, at=T0 + STEP), status)
    snapshot = store.snapshot()
    assert snapshot.market["SA1"].price_per_mwh == 55
    assert snapshot.publisher == status


def test_snapshots_are_copies() -> None:
    store = store_with(facility("A"))
    snapshot = store.snapshot()
    store.apply(facility("B"))
    assert set(snapshot.facilities) == {"A"}
    assert set(store.snapshot().facilities) == {"A", "B"}


def test_concurrent_writers_do_not_lose_updates() -> None:
    store = LiveStore()

    def write(prefix: str) -> None:
        for i in range(200):
            store.apply(facility(f"{prefix}{i}"))

    threads = [threading.Thread(target=write, args=(p,)) for p in "abcd"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert store.version == 800
    assert len(store.snapshot().facilities) == 800
