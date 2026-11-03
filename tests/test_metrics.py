from __future__ import annotations

from datetime import timedelta

import pytest

from nem_dashboard.live_state import Snapshot
from nem_dashboard.metrics import (
    current_facilities,
    facility_trend,
    feed_health,
    generation_by_class,
    generation_by_fuel,
    kpis,
    price_series,
    region_rows,
)
from nem_dashboard.models import PublisherStatus
from tests.factories import STEP, T0, facility, market, store_with

NOW = T0 + timedelta(minutes=8)


@pytest.fixture
def snapshot() -> Snapshot:
    return store_with(
        facility("COAL", power=1000, emissions=80),
        facility("WIND", group="wind", power=300),
        facility("BATT", region="SA1", group="battery", power=-50),
        facility("SOLAR", region="QLD1", group="solar", power=0),
        facility("OLD", power=999, at=T0 - timedelta(minutes=30)),
        market("NSW1", price=100, demand=7000),
        market("SA1", price=-20, demand=1000),
    ).snapshot()


def test_current_facilities_drop_stale_readings_and_sort_by_output(snapshot: Snapshot) -> None:
    codes = [r.facility_code for r in current_facilities(snapshot)]
    assert codes == ["COAL", "WIND", "SOLAR", "BATT"]
    assert [r.facility_code for r in current_facilities(snapshot, "SA1")] == ["BATT"]


def test_kpis_for_the_whole_nem(snapshot: Snapshot) -> None:
    stats = kpis(snapshot)
    assert stats.generation_mw == 1300  # charging batteries are load, not negative generation
    assert stats.demand_mw == 8000
    assert stats.renewable_share == pytest.approx(300 / 1300)
    # 80 t over one 5-minute interval of 1,300 MW (108.3 MWh).
    assert stats.intensity_t_per_mwh == pytest.approx(80 / (1300 / 12))
    assert stats.price_per_mwh == pytest.approx((100 * 7000 - 20 * 1000) / 8000)
    assert stats.facilities_reporting == 4
    assert stats.latest_interval == T0


def test_kpis_without_generation_avoid_dividing_by_zero(snapshot: Snapshot) -> None:
    stats = kpis(snapshot, "SA1")
    assert stats.generation_mw == 0
    assert stats.renewable_share is None
    assert stats.intensity_t_per_mwh is None
    assert stats.price_per_mwh == -20


def test_kpis_with_no_data_at_all() -> None:
    stats = kpis(store_with().snapshot())
    assert stats.generation_mw is None
    assert stats.demand_mw is None
    assert stats.price_per_mwh is None


def test_unweighted_price_when_demand_is_missing() -> None:
    snapshot = store_with(
        market("NSW1", price=100, demand=None), market("VIC1", price=50, demand=None)
    ).snapshot()
    assert kpis(snapshot).price_per_mwh == 75


def test_generation_by_class_skips_a_half_received_interval() -> None:
    readings = [
        facility(code, group=group, power=power, at=T0 + step * STEP)
        for step in range(2)
        for code, group, power in [("C", "coal", 500), ("W", "wind", 200), ("B", "battery", -20)]
    ]
    readings.append(facility("C", power=510, at=T0 + 2 * STEP))  # 1 of 3 facilities so far
    times, series = generation_by_class(store_with(*readings).snapshot())
    assert times == [T0, T0 + STEP]
    assert series == {"fossil": [500, 500], "renewable": [200, 200]}  # storage only charged


def test_generation_by_fuel_omits_idle_groups(snapshot: Snapshot) -> None:
    assert generation_by_fuel(current_facilities(snapshot)) == [("coal", 1000), ("wind", 300)]


def test_price_series_follow_region_order_and_skip_gaps() -> None:
    snapshot = store_with(
        market("VIC1", price=90),
        market("NSW1", price=100),
        market("NSW1", price=None, at=T0 + STEP),
        market("NSW1", price=110, at=T0 + 2 * STEP),
    ).snapshot()
    series = price_series(snapshot)
    assert list(series) == ["NSW1", "VIC1"]
    assert series["NSW1"] == ([T0, T0 + 2 * STEP], [100.0, 110.0])
    assert list(price_series(snapshot, "VIC1")) == ["VIC1"]


def test_region_rows_cover_regions_with_data(snapshot: Snapshot) -> None:
    rows = {row.region: row for row in region_rows(snapshot)}
    assert set(rows) == {"NSW1", "QLD1", "SA1"}
    assert rows["NSW1"].generation_mw == 1300
    assert rows["QLD1"].price_per_mwh is None


def test_facility_trend() -> None:
    snapshot = store_with(
        facility("A", power=10), facility("A", power=20, at=T0 + STEP), facility("B")
    ).snapshot()
    assert facility_trend(snapshot, "A") == ([T0, T0 + STEP], [10, 20])
    assert facility_trend(snapshot, "missing") == ([], [])


class TestFeedHealth:
    def test_live(self, snapshot: Snapshot) -> None:
        health = feed_health(snapshot, connected=True, now=NOW)
        assert (health.state, health.detail) == ("live", "Interval 12:00 AEST")

    def test_delayed(self, snapshot: Snapshot) -> None:
        health = feed_health(snapshot, connected=True, now=T0 + timedelta(minutes=45))
        assert health.state == "delayed"
        assert "45 min ago" in health.detail

    def test_broker_down(self, snapshot: Snapshot) -> None:
        assert feed_health(snapshot, connected=False, now=NOW).state == "offline"

    def test_publisher_down(self) -> None:
        status = PublisherStatus(state="offline", updated_at=T0, version="1.0.0")
        snapshot = store_with(facility("A"), status).snapshot()
        health = feed_health(snapshot, connected=True, now=NOW)
        assert (health.state, health.detail) == ("offline", "The publisher is offline")

    def test_waiting_for_data(self) -> None:
        assert feed_health(store_with().snapshot(), connected=True, now=NOW).state == "waiting"

    def test_market_data_alone_counts(self) -> None:
        snapshot = store_with(market()).snapshot()
        assert feed_health(snapshot, connected=True, now=NOW).state == "live"
