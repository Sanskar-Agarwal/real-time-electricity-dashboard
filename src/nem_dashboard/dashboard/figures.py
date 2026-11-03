"""Plotly figure builders. Each takes plain data and a theme and returns a figure."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

import plotly.graph_objects as go

from nem_dashboard.dashboard.theme import FONT_FAMILY, Theme
from nem_dashboard.fuels import FUEL_CLASS_LABELS, FUEL_CLASSES, FUEL_GROUP_LABELS, fuel_class
from nem_dashboard.models import FacilityReading
from nem_dashboard.nem import NEM_TZ, region_label

Metric = Literal["power", "emissions"]

#: Map centre (lat, lon) and zoom for the whole NEM and each region.
MAP_VIEWS: dict[str | None, tuple[float, float, float]] = {
    None: (-30.0, 146.0, 3.6),
    "NSW1": (-32.6, 148.0, 4.9),
    "QLD1": (-22.5, 146.5, 4.2),
    "SA1": (-32.8, 137.5, 4.7),
    "TAS1": (-42.0, 146.6, 5.9),
    "VIC1": (-37.3, 144.8, 5.7),
}

MIN_MARKER_PX = 8
MAX_MARKER_PX = 36

# Stacking order for the generation chart: baseload at the bottom.
STACK_ORDER = ("fossil", "renewable", "storage", "other")


def _rgba(hex_colour: str, alpha: float) -> str:
    red, green, blue = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({red},{green},{blue},{alpha})"


def local_times(stamps: Sequence[datetime]) -> list[datetime]:
    """Plotly ignores UTC offsets, so plot naive NEM market time."""
    return [stamp.astimezone(NEM_TZ).replace(tzinfo=None) for stamp in stamps]


def _layout(theme: Theme, **overrides: Any) -> dict[str, Any]:
    axis = {
        "gridcolor": theme.grid,
        "gridwidth": 1,
        "linecolor": theme.axis,
        "zerolinecolor": theme.axis,
        "tickfont": {"color": theme.text_muted},
        "title": {"font": {"color": theme.text_muted}},
    }
    layout: dict[str, Any] = {
        "paper_bgcolor": theme.surface,
        "plot_bgcolor": theme.surface,
        "font": {"family": FONT_FAMILY, "size": 12, "color": theme.text_secondary},
        "margin": {"l": 8, "r": 8, "t": 8, "b": 8},
        "hoverlabel": {
            "bgcolor": theme.surface,
            "bordercolor": theme.axis,
            "font": {"family": FONT_FAMILY, "color": theme.text},
        },
        "legend": {
            "orientation": "h",
            "x": 0,
            "xanchor": "left",
            "y": 1.02,
            "yanchor": "bottom",
            "bgcolor": "rgba(0,0,0,0)",
            "font": {"color": theme.text_secondary},
        },
        "xaxis": {**axis, "showgrid": False},
        "yaxis": {**axis, "zeroline": True},
    }
    layout.update(overrides)
    return layout


def empty_figure(message: str, theme: Theme, height: int = 300) -> go.Figure:
    note = {
        "text": message,
        "showarrow": False,
        "font": {"color": theme.text_muted, "size": 13},
        "xref": "paper",
        "yref": "paper",
        "x": 0.5,
        "y": 0.5,
    }
    figure = go.Figure()
    figure.update_layout(
        **_layout(
            theme,
            height=height,
            xaxis={"visible": False},
            yaxis={"visible": False},
            annotations=[note],
        )
    )
    return figure


def _utilisation(reading: FacilityReading) -> str:
    if not reading.capacity_mw:
        return "capacity not published"
    share = max(reading.power_mw, 0.0) / reading.capacity_mw
    return f"{share:.0%} of {reading.capacity_mw:,.0f} MW"


def facility_map(
    facilities: Sequence[FacilityReading], *, metric: Metric, region: str | None, theme: Theme
) -> go.Figure:
    """Bubble map: area tracks output (or emissions), colour tracks fuel class."""
    mapped = [r for r in facilities if r.latitude is not None and r.longitude is not None]

    def value(reading: FacilityReading) -> float:
        return max(reading.power_mw, 0.0) if metric == "power" else reading.emissions_t

    peak = max((value(r) for r in mapped), default=0.0) or 1.0
    figure = go.Figure()
    for class_name in FUEL_CLASSES:
        group = sorted(
            (r for r in mapped if fuel_class(r.fuel_group) == class_name),
            key=value,
            reverse=True,  # draw small bubbles last so they stay hoverable
        )
        if not group:
            continue
        figure.add_trace(
            go.Scattermap(
                lat=[r.latitude for r in group],
                lon=[r.longitude for r in group],
                mode="markers",
                name=FUEL_CLASS_LABELS[class_name],
                marker={
                    # Area, not radius, is proportional to the value.
                    "size": [
                        MIN_MARKER_PX + (MAX_MARKER_PX - MIN_MARKER_PX) * math.sqrt(value(r) / peak)
                        for r in group
                    ],
                    "color": theme.classes[class_name],
                    "opacity": 0.8,
                },
                customdata=[
                    [
                        r.facility_code,
                        r.facility_name,
                        FUEL_GROUP_LABELS.get(r.fuel_group, "Other"),
                        region_label(r.network_region),
                        r.power_mw,
                        _utilisation(r),
                        r.emissions_t,
                    ]
                    for r in group
                ],
                hovertemplate=(
                    "<b>%{customdata[1]}</b><br>"
                    "%{customdata[2]} · %{customdata[3]}<br>"
                    "Output %{customdata[4]:,.0f} MW · %{customdata[5]}<br>"
                    "Emissions %{customdata[6]:,.1f} tCO₂e this interval"
                    "<extra></extra>"
                ),
            )
        )

    lat, lon, zoom = MAP_VIEWS.get(region, MAP_VIEWS[None])
    figure.update_layout(
        **_layout(
            theme,
            margin={"l": 0, "r": 0, "t": 0, "b": 0},
            height=520,
            legend={
                "x": 0.01,
                "y": 0.99,
                "xanchor": "left",
                "yanchor": "top",
                "itemsizing": "constant",
                "bgcolor": _rgba(theme.surface, 0.85),
                "font": {"color": theme.text_secondary},
            },
        ),
        map={"style": theme.map_style, "center": {"lat": lat, "lon": lon}, "zoom": zoom},
        # Keep the reader's pan and zoom across live updates; reset when the region changes.
        uirevision=f"map-{region}",
    )
    return figure


def generation_area(
    times: Sequence[datetime], series: dict[str, list[float]], theme: Theme
) -> go.Figure:
    """Stacked generation by fuel class over the history window, in GW."""
    if not times:
        return empty_figure("History builds up as new intervals arrive", theme)
    x = local_times(times)
    figure = go.Figure()
    for class_name in STACK_ORDER:
        if class_name not in series:
            continue
        colour = theme.classes[class_name]
        figure.add_trace(
            go.Scatter(
                x=x,
                y=[mw / 1000 for mw in series[class_name]],
                name=FUEL_CLASS_LABELS[class_name],
                mode="lines",
                stackgroup="generation",
                line={"width": 2, "color": colour, "shape": "linear"},
                fillcolor=_rgba(colour, 0.14),
                hovertemplate="%{y:,.2f} GW",
            )
        )
    figure.update_layout(
        **_layout(theme, height=300, margin={"l": 8, "r": 8, "t": 28, "b": 8}),
        hovermode="x unified",
    )
    figure.update_xaxes(tickformat="%H:%M", hoverformat="%a %d %b, %H:%M AEST")
    figure.update_yaxes(ticksuffix=" GW", tickformat=",.1~f", rangemode="tozero")
    return figure


def fuel_bars_height(count: int) -> int:
    """Pixel height giving ~20 px bars, so the band's leftover stays air, not a thick block."""
    return 40 + 34 * max(count, 1)


def fuel_bars(rows: Sequence[tuple[str, float]], theme: Theme) -> go.Figure:
    """Current output per fuel group, largest first, coloured by fuel class."""
    if not rows:
        return empty_figure("No facilities reporting yet", theme)
    labels = [FUEL_GROUP_LABELS.get(group, "Other") for group, _ in rows]
    values = [mw for _, mw in rows]
    figure = go.Figure(
        go.Bar(
            x=values,
            y=labels,
            orientation="h",
            marker={
                "color": [theme.classes[fuel_class(group)] for group, _ in rows],
                "cornerradius": 4,
            },
            text=[f"{mw:,.0f} MW" for mw in values],
            textposition="outside",
            textfont={"color": theme.text_secondary},
            cliponaxis=False,
            hovertemplate="%{y}: %{x:,.0f} MW<extra></extra>",
        )
    )
    figure.update_layout(
        **_layout(
            theme, height=fuel_bars_height(len(rows)), margin={"l": 8, "r": 72, "t": 4, "b": 8}
        ),
        bargap=0.42,
        showlegend=False,
    )
    figure.update_xaxes(visible=False, rangemode="tozero")
    figure.update_yaxes(autorange="reversed", zeroline=False, showgrid=False, linecolor=theme.axis)
    return figure


def price_lines(series: dict[str, tuple[list[datetime], list[float]]], theme: Theme) -> go.Figure:
    """Spot price per region over the history window."""
    if not series:
        return empty_figure("Waiting for market data", theme)
    figure = go.Figure()
    for region, (times, prices) in series.items():
        figure.add_trace(
            go.Scatter(
                x=local_times(times),
                y=prices,
                name=region_label(region),
                mode="lines",
                line={"width": 2, "color": theme.regions.get(region, theme.text_muted)},
                hovertemplate="$%{y:,.2f}/MWh",
            )
        )
    figure.update_layout(
        **_layout(theme, height=300, margin={"l": 8, "r": 8, "t": 28, "b": 8}),
        hovermode="x unified",
    )
    figure.update_xaxes(tickformat="%H:%M", hoverformat="%a %d %b, %H:%M AEST")
    figure.update_yaxes(tickprefix="$", tickformat=",.0f")
    return figure


def sparkline(
    times: Sequence[datetime], values: Sequence[float], theme: Theme, colour: str
) -> go.Figure:
    """A compact trend line with an end marker, for the facility detail panel."""
    if len(values) < 2:
        return empty_figure("Trend appears after a few intervals", theme, height=96)
    x = local_times(times)
    figure = go.Figure(
        [
            go.Scatter(
                x=x,
                y=list(values),
                mode="lines",
                line={"width": 2, "color": colour},
                hovertemplate="%{x|%H:%M}: %{y:,.0f} MW<extra></extra>",
            ),
            go.Scatter(
                x=[x[-1]],
                y=[values[-1]],
                mode="markers",
                marker={"size": 8, "color": colour, "line": {"width": 2, "color": theme.surface}},
                hoverinfo="skip",
            ),
        ]
    )
    figure.update_layout(
        **_layout(theme, height=96, margin={"l": 0, "r": 6, "t": 6, "b": 0}), showlegend=False
    )
    figure.update_xaxes(visible=False)
    figure.update_yaxes(visible=False, rangemode="tozero")
    return figure
