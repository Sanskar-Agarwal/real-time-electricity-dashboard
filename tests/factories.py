"""Small builders for readings, so tests state only the fields they care about."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from nem_dashboard.live_state import LiveStore
from nem_dashboard.models import FacilityReading, MarketReading
from nem_dashboard.nem import NEM_TZ

T0 = datetime(2026, 11, 4, 12, 0, tzinfo=NEM_TZ)
STEP = timedelta(minutes=5)

_FUELS = {
    "coal": "coal_black",
    "gas": "gas_ccgt",
    "wind": "wind",
    "solar": "solar_utility",
    "hydro": "hydro",
    "battery": "battery_discharging",
}


def facility(
    code: str,
    *,
    region: str = "NSW1",
    group: str = "coal",
    power: float = 100.0,
    emissions: float = 0.0,
    at: datetime = T0,
    capacity: float | None = 500.0,
    located: bool = True,
) -> FacilityReading:
    return FacilityReading(
        facility_code=code,
        facility_name=code.title(),
        network_region=region,
        fuel_tech=_FUELS.get(group, "other"),
        fuel_group=group,
        latitude=-33.0 if located else None,
        longitude=150.0 if located else None,
        capacity_mw=capacity,
        timestamp=at,
        power_mw=power,
        emissions_t=emissions,
        unit_codes=(f"{code}1",),
    )


def market(
    region: str = "NSW1",
    *,
    price: float | None = 100.0,
    demand: float | None = 7000.0,
    at: datetime = T0,
) -> MarketReading:
    return MarketReading(network_region=region, timestamp=at, price_per_mwh=price, demand_mw=demand)


def store_with(*messages: Any, now: datetime = T0 + timedelta(minutes=8)) -> LiveStore:
    store = LiveStore(now=lambda: now)
    for message in messages:
        store.apply(message)
    return store
