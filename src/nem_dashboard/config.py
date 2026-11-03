"""Runtime configuration, read from environment variables or a local ``.env`` file."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from nem_dashboard.nem import normalise_region


class Settings(BaseSettings):
    """All tunables for the publisher and the dashboard.

    Every field maps to an upper-case environment variable of the same name,
    e.g. ``mqtt_host`` is read from ``MQTT_HOST``.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # OpenElectricity API
    openelectricity_api_key: SecretStr | None = None
    openelectricity_base_url: str = "https://api.openelectricity.org.au/v4"
    regions: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(), description="Regions to track, e.g. 'NSW1,VIC1'. Empty tracks the whole NEM."
    )
    poll_seconds: float = Field(30.0, gt=0, description="How often to check for a new interval.")
    facility_refetch_seconds: float = Field(
        60.0, ge=0, description="Minimum gap between facility fetches while waiting on data."
    )
    backfill_minutes: int = Field(
        60, ge=5, le=8 * 24 * 60, description="History to publish on start-up (API cap: 8 days)."
    )
    registry_refresh_hours: float = Field(12.0, gt=0)
    request_spacing_seconds: float = Field(0.5, ge=0, description="Throttle between API calls.")
    http_timeout_seconds: float = Field(30.0, gt=0)
    http_max_retries: int = Field(5, ge=0)

    # MQTT
    mqtt_host: str = "localhost"
    mqtt_port: int = Field(1883, gt=0, lt=65536)
    mqtt_username: str | None = None
    mqtt_password: SecretStr | None = None
    mqtt_tls: bool = False
    mqtt_topic_prefix: str = "nem/v1"
    mqtt_qos: Literal[0, 1, 2] = 1
    mqtt_keepalive_seconds: int = Field(60, ge=5)

    # Dashboard
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = Field(8050, gt=0, lt=65536)
    dashboard_refresh_seconds: float = Field(2.0, gt=0)
    history_hours: float = Field(6.0, gt=0, le=48)

    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["text", "json"] = "text"

    @field_validator("regions", mode="before")
    @classmethod
    def _split_regions(cls, value: object) -> object:
        if isinstance(value, str):
            value = [part for part in value.split(",") if part.strip()]
        if isinstance(value, list | tuple):
            return tuple(dict.fromkeys(normalise_region(str(part)) for part in value))
        return value

    @field_validator("mqtt_topic_prefix")
    @classmethod
    def _check_topic_prefix(cls, value: str) -> str:
        value = value.strip("/")
        if not value or any(char in value for char in "+#"):
            raise ValueError("MQTT_TOPIC_PREFIX must be non-empty and contain no wildcards")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @property
    def api_key(self) -> str | None:
        """The API key as plain text, or ``None`` when unset."""
        if self.openelectricity_api_key is None:
            return None
        return self.openelectricity_api_key.get_secret_value() or None
