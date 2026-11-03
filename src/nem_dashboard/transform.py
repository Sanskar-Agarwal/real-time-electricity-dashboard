"""Turn raw API payloads into the facility registry and per-interval readings.

This is the "clean" stage of the original notebook, reworked for a stream:
facility metadata is normalised once into a registry, and each batch of
per-unit series is rolled up to one reading per facility and interval.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Sequence
from datetime import datetime
from typing import Any

from nem_dashboard.fuels import LOAD_FUELTECHS, fuel_group
from nem_dashboard.models import (
    Facility,
    FacilityReading,
    FacilityRegistry,
    MarketReading,
    Unit,
)
from nem_dashboard.nem import parse_api_datetime

log = logging.getLogger(__name__)

JsonDict = dict[str, Any]

FACILITY_METRICS = ("power", "emissions")
MARKET_METRICS = ("price", "demand")


def _as_float(value: object) -> float | None:
    """Coerce API numbers (sometimes strings) to float; anything else becomes ``None``."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _parse_unit(raw: JsonDict) -> Unit | None:
    code = raw.get("code")
    if not code:
        return None
    fuel_tech = str(raw.get("fueltech_id") or "other")
    dispatch_type = str(raw.get("dispatch_type") or "").upper()
    return Unit(
        code=str(code),
        fuel_tech=fuel_tech,
        status=str(raw.get("status_id") or ""),
        capacity_mw=_as_float(raw.get("capacity_registered")),
        is_load=dispatch_type == "LOAD" or fuel_tech in LOAD_FUELTECHS,
    )


def _parse_facility(raw: JsonDict) -> Facility | None:
    code, region = raw.get("code"), raw.get("network_region")
    units = tuple(u for u in map(_parse_unit, raw.get("units") or []) if u is not None)
    if not code or not region or not units:
        return None

    operating = [u for u in units if u.status == "operating"] or list(units)
    generating = [u for u in operating if not u.is_load] or operating
    main_unit = max(generating, key=lambda u: u.capacity_mw or 0.0)
    capacity = sum(u.capacity_mw for u in generating if u.capacity_mw)

    location = raw.get("location") or {}
    return Facility(
        code=str(code),
        name=str(raw.get("name") or code),
        region=str(region),
        latitude=_as_float(location.get("lat")),
        longitude=_as_float(location.get("lng")),
        fuel_tech=main_unit.fuel_tech,
        fuel_group=fuel_group(main_unit.fuel_tech),
        capacity_mw=round(capacity, 1) if capacity else None,
        units=units,
    )


def build_registry(
    raw_facilities: Iterable[JsonDict], regions: Sequence[str] = ()
) -> FacilityRegistry:
    """Normalise ``/facilities`` entries, optionally keeping only some regions."""
    facilities = []
    for raw in raw_facilities:
        facility = _parse_facility(raw)
        if facility is None:
            log.debug("Skipping facility without code, region or units: %s", raw.get("code"))
        elif not regions or facility.region in regions:
            facilities.append(facility)
    return FacilityRegistry(facilities)


def _iter_points(
    series: Iterable[JsonDict], metrics: Collection[str]
) -> Iterator[tuple[str, JsonDict, datetime, float]]:
    """Yield ``(metric, result, timestamp, value)`` for every usable point of ``metrics``."""
    for entry in series:
        metric = str(entry.get("metric") or "")
        if metric not in metrics:
            continue
        for result in entry.get("results") or []:
            for point in result.get("data") or []:
                if not isinstance(point, list | tuple) or len(point) != 2:
                    continue
                stamp, raw_value = point
                value = _as_float(raw_value)
                if value is None or not isinstance(stamp, str):
                    continue
                try:
                    timestamp = parse_api_datetime(stamp)
                except ValueError:
                    log.debug("Skipping point with malformed timestamp %r", stamp)
                    continue
                yield metric, result, timestamp, value


def _grouping(result: JsonDict, *keys: str) -> str | None:
    """Read a grouping value from ``columns``, falling back to the result name suffix."""
    columns = result.get("columns") or {}
    for key in keys:
        if columns.get(key):
            return str(columns[key])
    name = str(result.get("name") or "")
    _, _, suffix = name.partition("_")
    return suffix or None


def build_facility_readings(
    series: Iterable[JsonDict], registry: FacilityRegistry
) -> list[FacilityReading]:
    """Sum per-unit power and emissions into one reading per facility and interval."""
    totals: defaultdict[tuple[str, datetime], dict[str, float]] = defaultdict(dict)
    unknown_units: set[str] = set()

    for metric, result, timestamp, value in _iter_points(series, FACILITY_METRICS):
        unit_code = _grouping(result, "unit_code")
        match = registry.unit(unit_code) if unit_code else None
        if match is None:
            unknown_units.add(unit_code or "?")
            continue
        facility, unit = match
        if metric == "power" and unit.is_load:
            # Normalise loads to negative output whatever sign the API reports.
            value = -abs(value)
        bucket = totals[(facility.code, timestamp)]
        bucket[metric] = bucket.get(metric, 0.0) + value

    if unknown_units:
        log.debug("Ignored data for %d units missing from the registry", len(unknown_units))

    readings = []
    for (code, timestamp), values in sorted(totals.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        meta = registry.get(code)
        if meta is None or "power" not in values:
            continue
        readings.append(
            FacilityReading(
                facility_code=meta.code,
                facility_name=meta.name,
                network_region=meta.region,
                fuel_tech=meta.fuel_tech,
                fuel_group=meta.fuel_group,
                latitude=meta.latitude,
                longitude=meta.longitude,
                capacity_mw=meta.capacity_mw,
                timestamp=timestamp,
                power_mw=round(values["power"], 3),
                emissions_t=round(max(0.0, values.get("emissions", 0.0)), 4),
                unit_codes=meta.unit_codes,
            )
        )
    return readings


def build_market_readings(series: Iterable[JsonDict]) -> list[MarketReading]:
    """Join price and demand series into one reading per region and interval."""
    values: defaultdict[tuple[str, datetime], dict[str, float]] = defaultdict(dict)
    for metric, result, timestamp, value in _iter_points(series, MARKET_METRICS):
        region = _grouping(result, "region", "network_region")
        if region:
            values[(region, timestamp)][metric] = value

    return [
        MarketReading(
            network_region=region,
            timestamp=timestamp,
            price_per_mwh=metrics.get("price"),
            demand_mw=metrics.get("demand"),
        )
        for (region, timestamp), metrics in sorted(
            values.items(), key=lambda kv: (kv[0][1], kv[0][0])
        )
    ]
