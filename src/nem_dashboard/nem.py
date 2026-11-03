"""Constants and time helpers for Australia's National Electricity Market (NEM)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

NETWORK_CODE = "NEM"

#: NEM market time is AEST (UTC+10) all year round; it does not observe daylight saving.
NEM_TZ = timezone(timedelta(hours=10), name="AEST")

#: Dispatch interval length. Facility and market data are published at this resolution.
INTERVAL = timedelta(minutes=5)

#: Market regions, using the AEMO region codes that the OpenElectricity API expects.
REGIONS: tuple[str, ...] = ("NSW1", "QLD1", "SA1", "TAS1", "VIC1")


def normalise_region(value: str) -> str:
    """Accept ``"nsw"``, ``"NSW"`` or ``"NSW1"`` and return the AEMO code ``"NSW1"``."""
    code = value.strip().upper()
    if not code.endswith("1"):
        code = f"{code}1"
    if code not in REGIONS:
        raise ValueError(f"unknown NEM region {value!r}; expected one of {', '.join(REGIONS)}")
    return code


def region_label(region: str) -> str:
    """Display name for a region code, e.g. ``"NSW1"`` -> ``"NSW"``."""
    return region.removesuffix("1")


def to_network_time(value: datetime) -> datetime:
    """Convert an aware datetime to NEM market time."""
    if value.tzinfo is None:
        raise ValueError("expected a timezone-aware datetime")
    return value.astimezone(NEM_TZ)


def format_api_datetime(value: datetime) -> str:
    """Format a datetime the way the API expects: naive, in network-local time."""
    return to_network_time(value).replace(tzinfo=None).isoformat(timespec="seconds")


def parse_api_datetime(value: str) -> datetime:
    """Parse an API timestamp. Naive values are network-local, per the API docs."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=NEM_TZ)
    return to_network_time(parsed)
