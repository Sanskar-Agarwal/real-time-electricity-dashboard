from __future__ import annotations

from datetime import UTC, datetime

import pytest

from nem_dashboard.nem import (
    NEM_TZ,
    format_api_datetime,
    normalise_region,
    parse_api_datetime,
    region_label,
)


@pytest.mark.parametrize(("raw", "expected"), [("nsw", "NSW1"), ("SA", "SA1"), (" vic1 ", "VIC1")])
def test_normalise_region(raw: str, expected: str) -> None:
    assert normalise_region(raw) == expected


def test_normalise_region_rejects_other_networks() -> None:
    with pytest.raises(ValueError, match="unknown NEM region"):
        normalise_region("WEM")


def test_region_label_strips_the_aemo_suffix() -> None:
    assert region_label("QLD1") == "QLD"


def test_api_datetimes_are_naive_network_time() -> None:
    # 14:05 UTC is 00:05 the next day in AEST, regardless of Sydney daylight saving.
    assert format_api_datetime(datetime(2026, 11, 3, 14, 5, tzinfo=UTC)) == "2026-11-04T00:05:00"


def test_format_rejects_naive_datetimes() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        format_api_datetime(datetime(2026, 11, 4))  # noqa: DTZ001


def test_parse_keeps_offsets_and_assumes_network_time_for_naive_values() -> None:
    aware = parse_api_datetime("2026-11-04T00:40:00+10:00")
    naive = parse_api_datetime("2026-11-04T00:40:00")
    assert aware == naive
    assert aware.tzinfo == NEM_TZ
