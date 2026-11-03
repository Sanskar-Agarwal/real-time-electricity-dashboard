from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from nem_dashboard.config import Settings


def make_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_defaults_track_the_whole_nem_over_a_local_broker() -> None:
    settings = make_settings()
    assert settings.regions == ()
    assert settings.mqtt_host == "localhost"
    assert settings.mqtt_topic_prefix == "nem/v1"
    assert settings.api_key is None


def test_regions_are_read_from_a_comma_separated_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REGIONS", "nsw, VIC1,nsw")
    assert make_settings().regions == ("NSW1", "VIC1")


def test_unknown_region_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REGIONS", "WA")
    with pytest.raises(ValidationError, match="unknown NEM region"):
        make_settings()


@pytest.mark.parametrize("prefix", ["", "/", "nem/+", "nem/#"])
def test_topic_prefix_rejects_empty_or_wildcard_values(prefix: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(mqtt_topic_prefix=prefix)


def test_topic_prefix_is_trimmed_of_slashes() -> None:
    assert make_settings(mqtt_topic_prefix="/grid/live/").mqtt_topic_prefix == "grid/live"


def test_api_key_is_secret_but_retrievable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENELECTRICITY_API_KEY", "oe_test_key")
    settings = make_settings()
    assert "oe_test_key" not in repr(settings)
    assert settings.api_key == "oe_test_key"


def test_log_level_is_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "debug")
    assert make_settings().log_level == "DEBUG"
