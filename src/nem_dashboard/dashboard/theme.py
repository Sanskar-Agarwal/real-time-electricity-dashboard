"""Colour tokens for light and dark mode.

Series colours come from a validated categorical palette: fuel classes take
slots 1-3, which stay distinguishable under colour-vision deficiency even
when every pair sits side by side on the map, and regions take slots 4-8 so
no colour means two things on the same page. Dark mode uses the palette's
own dark steps rather than inverting the light ones.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

FONT_FAMILY = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'


@dataclass(frozen=True, slots=True)
class Theme:
    name: Literal["light", "dark"]
    surface: str
    text: str
    text_secondary: str
    text_muted: str
    grid: str
    axis: str
    map_style: str
    classes: Mapping[str, str]
    regions: Mapping[str, str]


LIGHT = Theme(
    name="light",
    surface="#fcfcfb",
    text="#0b0b0b",
    text_secondary="#52514e",
    text_muted="#898781",
    grid="#e1e0d9",
    axis="#c3c2b7",
    map_style="carto-positron",
    classes=MappingProxyType(
        {"storage": "#2a78d6", "fossil": "#eb6834", "renewable": "#1baf7a", "other": "#898781"}
    ),
    regions=MappingProxyType(
        {
            "NSW1": "#eda100",
            "QLD1": "#e87ba4",
            "SA1": "#008300",
            "TAS1": "#6250d6",
            "VIC1": "#e34948",
        }
    ),
)

DARK = Theme(
    name="dark",
    surface="#1a1a19",
    text="#f0efec",
    text_secondary="#c3c2b7",
    text_muted="#898781",
    grid="#2c2c2a",
    axis="#383835",
    map_style="carto-darkmatter",
    classes=MappingProxyType(
        {"storage": "#3987e5", "fossil": "#d95926", "renewable": "#199e70", "other": "#898781"}
    ),
    regions=MappingProxyType(
        {
            "NSW1": "#c98500",
            "QLD1": "#d55181",
            "SA1": "#008300",
            "TAS1": "#9085e9",
            "VIC1": "#e66767",
        }
    ),
)


def theme_for(name: str | None) -> Theme:
    return DARK if name == "dark" else LIGHT
