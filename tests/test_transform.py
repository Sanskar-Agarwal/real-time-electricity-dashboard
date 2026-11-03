from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from nem_dashboard.models import FacilityRegistry
from nem_dashboard.nem import NEM_TZ
from nem_dashboard.transform import (
    build_facility_readings,
    build_market_readings,
    build_registry,
)

T0 = datetime(2026, 11, 4, 0, 40, tzinfo=NEM_TZ)
T1 = datetime(2026, 11, 4, 0, 45, tzinfo=NEM_TZ)


class TestRegistry:
    def test_facilities_without_units_are_dropped(self, registry: FacilityRegistry) -> None:
        assert registry.codes() == ["BAYSW", "DAYDSF", "EXWF", "HPR", "YALLOURN"]

    def test_capacity_counts_operating_generators_only(self, registry: FacilityRegistry) -> None:
        capacities = {f.code: f.capacity_mw for f in registry}
        assert capacities == {
            "BAYSW": 1370.0,
            "HPR": 150.0,  # the charging unit is a load, not capacity
            "YALLOURN": 360.0,  # the retired unit is excluded
            "DAYDSF": 150.0,
            "EXWF": None,
        }

    def test_fuel_comes_from_the_largest_generating_unit(self, registry: FacilityRegistry) -> None:
        fuels = {f.code: (f.fuel_tech, f.fuel_group) for f in registry}
        assert fuels["HPR"] == ("battery_discharging", "battery")
        assert fuels["YALLOURN"] == ("coal_brown", "coal")
        assert fuels["DAYDSF"] == ("solar_utility", "solar")

    def test_missing_locations_are_kept_as_none(self, registry: FacilityRegistry) -> None:
        facility = registry.get("EXWF")
        assert facility is not None
        assert (facility.latitude, facility.longitude) == (None, None)

    def test_units_map_back_to_their_facility(self, registry: FacilityRegistry) -> None:
        match = registry.unit("HPRL1")
        assert match is not None
        facility, unit = match
        assert facility.code == "HPR"
        assert unit.is_load

    def test_region_filter(self, raw_facilities: list[dict[str, Any]]) -> None:
        assert build_registry(raw_facilities, regions=("NSW1", "SA1")).codes() == ["BAYSW", "HPR"]
        assert FacilityRegistry().codes(regions=("NSW1",)) == []


class TestFacilityReadings:
    @pytest.fixture
    def readings(
        self, facility_series: list[dict[str, Any]], registry: FacilityRegistry
    ) -> dict[tuple[str, datetime], Any]:
        rows = build_facility_readings(facility_series, registry)
        return {(r.facility_code, r.timestamp): r for r in rows}

    def test_units_are_summed_per_facility_and_interval(
        self, readings: dict[tuple[str, datetime], Any]
    ) -> None:
        bayswater = readings[("BAYSW", T0)]
        assert bayswater.power_mw == pytest.approx(992.25)
        assert bayswater.emissions_t == pytest.approx(73.8)
        assert bayswater.network_region == "NSW1"
        assert bayswater.unit_codes == ("BW01", "BW02")

    def test_null_and_malformed_points_are_skipped(
        self, readings: dict[tuple[str, datetime], Any]
    ) -> None:
        later = readings[("BAYSW", T1)]
        assert later.power_mw == pytest.approx(515.5)
        assert later.emissions_t == pytest.approx(38.4)

    def test_loads_count_as_negative_output(
        self, readings: dict[tuple[str, datetime], Any]
    ) -> None:
        assert readings[("HPR", T0)].power_mw == pytest.approx(50.0)
        assert readings[("HPR", T1)].power_mw == pytest.approx(-80.0)

    def test_idle_facilities_still_report_zero(
        self, readings: dict[tuple[str, datetime], Any]
    ) -> None:
        # Publishing zeros stops the map from freezing on the last non-zero value.
        solar = readings[("DAYDSF", T1)]
        assert solar.power_mw == 0.0
        assert solar.emissions_t == 0.0

    def test_unknown_units_are_ignored(self, readings: dict[tuple[str, datetime], Any]) -> None:
        assert {code for code, _ in readings} == {"BAYSW", "DAYDSF", "HPR"}

    def test_readings_are_in_chronological_order(
        self, facility_series: list[dict[str, Any]], registry: FacilityRegistry
    ) -> None:
        rows = build_facility_readings(facility_series, registry)
        assert [(r.timestamp, r.facility_code) for r in rows] == sorted(
            (r.timestamp, r.facility_code) for r in rows
        )
        assert len(rows) == 6


class TestMarketReadings:
    def test_price_and_demand_are_joined_per_region(
        self, market_series: list[dict[str, Any]]
    ) -> None:
        readings = build_market_readings(market_series)
        assert len(readings) == 10
        nsw = next(r for r in readings if r.network_region == "NSW1" and r.timestamp == T0)
        assert nsw.price_per_mwh == pytest.approx(104.89)
        assert nsw.demand_mw == pytest.approx(6924.92)

    def test_region_falls_back_to_the_series_name(self) -> None:
        series = [
            {
                "metric": "price",
                "results": [{"name": "price_SA1", "data": [["2026-11-04T00:40:00", -12.5]]}],
            }
        ]
        (reading,) = build_market_readings(series)
        assert reading.network_region == "SA1"
        assert reading.price_per_mwh == -12.5
        assert reading.demand_mw is None
        assert reading.timestamp == T0

    def test_unrelated_metrics_and_bad_timestamps_are_ignored(self) -> None:
        series = [
            {
                "metric": "curtailment",
                "results": [{"name": "x_NSW1", "data": [[T0.isoformat(), 1]]}],
            },
            {"metric": "price", "results": [{"name": "price_NSW1", "data": [["yesterday", 1]]}]},
        ]
        assert build_market_readings(series) == []
