"""Group OpenElectricity fuel technologies into the categories shown on the dashboard."""

from __future__ import annotations

from types import MappingProxyType

_GROUP_OF_FUELTECH = {
    "coal_black": "coal",
    "coal_brown": "coal",
    "gas_ccgt": "gas",
    "gas_ocgt": "gas",
    "gas_recip": "gas",
    "gas_steam": "gas",
    "gas_wcmg": "gas",
    "distillate": "distillate",
    "hydro": "hydro",
    "hydro_and_storage": "hydro",
    "pumps": "pumps",
    "wind": "wind",
    "wind_offshore": "wind",
    "solar": "solar",
    "solar_utility": "solar",
    "solar_thermal": "solar",
    "solar_rooftop": "solar",
    "battery": "battery",
    "battery_charging": "battery",
    "battery_discharging": "battery",
    "bioenergy_biogas": "bioenergy",
    "bioenergy_biomass": "bioenergy",
}

#: Display order for fuel groups, dispatchable thermal first, as in most NEM fuel-mix charts.
FUEL_GROUPS: tuple[str, ...] = (
    "coal",
    "gas",
    "distillate",
    "bioenergy",
    "hydro",
    "wind",
    "solar",
    "battery",
    "pumps",
    "other",
)

FUEL_GROUP_LABELS = MappingProxyType(
    {
        "coal": "Coal",
        "gas": "Gas",
        "distillate": "Distillate",
        "bioenergy": "Bioenergy",
        "hydro": "Hydro",
        "wind": "Wind",
        "solar": "Solar",
        "battery": "Battery",
        "pumps": "Pumped hydro",
        "other": "Other",
    }
)

#: Battery and pumped-hydro output is stored energy, so it is not counted as renewable.
RENEWABLE_GROUPS = frozenset({"bioenergy", "hydro", "wind", "solar"})

#: Fuel technologies whose units draw power from the grid rather than supply it.
LOAD_FUELTECHS = frozenset({"battery_charging", "pumps"})


def fuel_group(fueltech: str | None) -> str:
    """Map an OpenElectricity ``fueltech_id`` to a dashboard fuel group."""
    return _GROUP_OF_FUELTECH.get(fueltech or "", "other")
