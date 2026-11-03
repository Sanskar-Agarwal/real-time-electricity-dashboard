"""Pure aggregations over a live snapshot: everything the dashboard displays.

Kept free of Dash and Plotly so the numbers can be unit-tested directly.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from nem_dashboard.fuels import FUEL_CLASSES, RENEWABLE_GROUPS, fuel_class
from nem_dashboard.live_state import Snapshot
from nem_dashboard.models import FacilityReading, MarketReading
from nem_dashboard.nem import INTERVAL, NEM_TZ, REGIONS

#: Readings this far behind the newest interval no longer count as "current";
#: a facility that stops reporting drops out instead of freezing its last value.
STALE_AFTER = timedelta(minutes=15)

#: The newest interval is only charted once it has this share of the previous
#: interval's facilities, so a half-received burst never shows as a dip.
COMPLETE_SHARE = 0.8

#: The feed counts as delayed once the newest interval is this old.
DELAYED_AFTER = timedelta(minutes=20)

INTERVAL_HOURS = INTERVAL.total_seconds() / 3600


def _in_region(reading_region: str, region: str | None) -> bool:
    return region is None or reading_region == region


def current_facilities(snapshot: Snapshot, region: str | None = None) -> list[FacilityReading]:
    """Latest reading per facility, dropping stale ones, largest output first."""
    if not snapshot.facilities:
        return []
    newest = max(r.timestamp for r in snapshot.facilities.values())
    readings = [
        r
        for r in snapshot.facilities.values()
        if r.timestamp >= newest - STALE_AFTER and _in_region(r.network_region, region)
    ]
    return sorted(readings, key=lambda r: (-r.power_mw, r.facility_name))


@dataclass(frozen=True, slots=True)
class Kpis:
    generation_mw: float | None
    demand_mw: float | None
    renewable_share: float | None
    intensity_t_per_mwh: float | None
    price_per_mwh: float | None
    latest_interval: datetime | None
    facilities_reporting: int


def _intensity(emissions_t: float, generation_mw: float) -> float | None:
    """Emissions intensity (t/MWh) of one interval's output."""
    energy_mwh = generation_mw * INTERVAL_HOURS
    return emissions_t / energy_mwh if energy_mwh > 0 else None


def _weighted_price(readings: list[MarketReading]) -> float | None:
    priced = [r for r in readings if r.price_per_mwh is not None]
    weights = [max(r.demand_mw or 0.0, 0.0) for r in priced]
    if not priced:
        return None
    if sum(weights) <= 0:
        return sum(r.price_per_mwh or 0.0 for r in priced) / len(priced)
    return sum((r.price_per_mwh or 0.0) * w for r, w in zip(priced, weights, strict=True)) / sum(
        weights
    )


def kpis(snapshot: Snapshot, region: str | None = None) -> Kpis:
    facilities = current_facilities(snapshot, region)
    market = [r for r in snapshot.market.values() if _in_region(r.network_region, region)]

    generation = sum(max(r.power_mw, 0.0) for r in facilities) if facilities else None
    renewable = sum(max(r.power_mw, 0.0) for r in facilities if r.fuel_group in RENEWABLE_GROUPS)
    emissions = sum(r.emissions_t for r in facilities)
    demands = [r.demand_mw for r in market if r.demand_mw is not None]

    return Kpis(
        generation_mw=generation,
        demand_mw=sum(demands) if demands else None,
        renewable_share=renewable / generation if generation else None,
        intensity_t_per_mwh=_intensity(emissions, generation) if generation else None,
        price_per_mwh=_weighted_price(market),
        latest_interval=max((r.timestamp for r in facilities), default=None),
        facilities_reporting=len(facilities),
    )


def generation_by_class(
    snapshot: Snapshot, region: str | None = None
) -> tuple[list[datetime], dict[str, list[float]]]:
    """Generation (MW) per fuel class for each complete interval in the history window."""
    times = sorted(snapshot.facility_history)
    if len(times) > 1:
        newest, previous = (
            snapshot.facility_history[times[-1]],
            snapshot.facility_history[times[-2]],
        )
        if len(newest) < COMPLETE_SHARE * len(previous):
            times = times[:-1]

    series: dict[str, list[float]] = {name: [] for name in FUEL_CLASSES}
    for stamp in times:
        totals: defaultdict[str, float] = defaultdict(float)
        for point in snapshot.facility_history[stamp].values():
            if _in_region(point.region, region):
                totals[fuel_class(point.fuel_group)] += max(point.power_mw, 0.0)
        for name in FUEL_CLASSES:
            series[name].append(totals[name])
    return times, {name: values for name, values in series.items() if any(values)}


def generation_by_fuel(facilities: list[FacilityReading]) -> list[tuple[str, float]]:
    """Current generation (MW) per fuel group, largest first; idle groups are omitted."""
    totals: defaultdict[str, float] = defaultdict(float)
    for reading in facilities:
        totals[reading.fuel_group] += max(reading.power_mw, 0.0)
    return sorted(((g, mw) for g, mw in totals.items() if mw > 0), key=lambda item: -item[1])


def price_series(
    snapshot: Snapshot, region: str | None = None
) -> dict[str, tuple[list[datetime], list[float]]]:
    """Spot price history per region, in region order."""
    result: dict[str, tuple[list[datetime], list[float]]] = {}
    for code in REGIONS:
        if not _in_region(code, region):
            continue
        history = snapshot.market_history.get(code, {})
        points = [(t, r.price_per_mwh) for t, r in sorted(history.items())]
        priced = [(t, p) for t, p in points if p is not None]
        if priced:
            result[code] = ([t for t, _ in priced], [p for _, p in priced])
    return result


@dataclass(frozen=True, slots=True)
class RegionRow:
    region: str
    price_per_mwh: float | None
    demand_mw: float | None
    generation_mw: float | None
    renewable_share: float | None
    intensity_t_per_mwh: float | None


def region_rows(snapshot: Snapshot) -> list[RegionRow]:
    rows = []
    for code in REGIONS:
        stats = kpis(snapshot, code)
        if stats.generation_mw is None and code not in snapshot.market:
            continue
        rows.append(
            RegionRow(
                region=code,
                price_per_mwh=stats.price_per_mwh,
                demand_mw=stats.demand_mw,
                generation_mw=stats.generation_mw,
                renewable_share=stats.renewable_share,
                intensity_t_per_mwh=stats.intensity_t_per_mwh,
            )
        )
    return rows


def facility_trend(snapshot: Snapshot, code: str) -> tuple[list[datetime], list[float]]:
    """Output history for one facility, for the detail panel's sparkline."""
    points = [
        (stamp, readings[code].power_mw)
        for stamp, readings in sorted(snapshot.facility_history.items())
        if code in readings
    ]
    return [t for t, _ in points], [p for _, p in points]


FeedState = Literal["live", "delayed", "offline", "waiting"]


@dataclass(frozen=True, slots=True)
class FeedHealth:
    state: FeedState
    detail: str


def feed_health(snapshot: Snapshot, *, connected: bool, now: datetime) -> FeedHealth:
    if not connected:
        return FeedHealth("offline", "Not connected to the MQTT broker")
    if snapshot.publisher is not None and snapshot.publisher.state == "offline":
        return FeedHealth("offline", "The publisher is offline")
    latest = max((r.timestamp for r in snapshot.facilities.values()), default=None)
    if latest is None:
        latest = max((r.timestamp for r in snapshot.market.values()), default=None)
    if latest is None:
        return FeedHealth("waiting", "Waiting for the first interval")
    age = now - latest
    interval = latest.astimezone(NEM_TZ).strftime("%H:%M %Z")
    if age > DELAYED_AFTER:
        return FeedHealth(
            "delayed", f"Last interval {interval}, {int(age.total_seconds() // 60)} min ago"
        )
    return FeedHealth("live", f"Interval {interval}")
