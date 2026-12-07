"""MQTT plumbing shared by the publisher and the dashboard.

Topic layout (``<prefix>`` defaults to ``nem/v1``)::

    <prefix>/facility/<region>/<facility_code>   FacilityReading, retained
    <prefix>/market/<region>                     MarketReading, retained
    <prefix>/status/publisher                    PublisherStatus, retained (+ last will)

Readings are retained so a dashboard that connects mid-interval receives
the latest state of every facility immediately instead of waiting up to
five minutes for the next dispatch interval.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from nem_dashboard.config import Settings

log = logging.getLogger(__name__)

MessageHandler = Callable[[str, bytes], None]


def _segment(value: str) -> str:
    """Make a value safe to use as a single topic level."""
    return "".join("_" if char in "/+#" else char for char in value) or "_"


class Topics:
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix

    def facility(self, region: str, facility_code: str) -> str:
        return f"{self.prefix}/facility/{_segment(region)}/{_segment(facility_code)}"

    def market(self, region: str) -> str:
        return f"{self.prefix}/market/{_segment(region)}"

    @property
    def status(self) -> str:
        return f"{self.prefix}/status/publisher"

    @property
    def everything(self) -> str:
        return f"{self.prefix}/#"


def create_client(settings: Settings, role: str) -> mqtt.Client:
    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=f"nem-dashboard-{role}-{uuid.uuid4().hex[:8]}",
    )
    if settings.mqtt_username:
        password = settings.mqtt_password.get_secret_value() if settings.mqtt_password else None
        client.username_pw_set(settings.mqtt_username, password)
    if settings.mqtt_tls:
        client.tls_set()
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    return client


class MqttConnection:
    """A paho client whose network loop runs on a background thread and reconnects itself."""

    def __init__(self, settings: Settings, role: str, client: mqtt.Client | None = None) -> None:
        self._settings = settings
        self._client = client or create_client(settings, role)
        self._connected = threading.Event()
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set()

    def start(self, wait: float = 10.0) -> bool:
        """Connect in the background; returns whether the first connect finished in time."""
        settings = self._settings
        self._client.connect_async(
            settings.mqtt_host, settings.mqtt_port, keepalive=settings.mqtt_keepalive_seconds
        )
        self._client.loop_start()
        if self._connected.wait(wait):
            return True
        log.warning(
            "MQTT broker %s:%s not reachable yet; will keep retrying",
            settings.mqtt_host,
            settings.mqtt_port,
        )
        return False

    def stop(self) -> None:
        self._client.disconnect()
        self._client.loop_stop()
        self._connected.clear()

    def _connected_hook(self) -> None:
        """Called on every (re)connect; subclasses subscribe or announce themselves here."""

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            log.error("MQTT broker refused the connection: %s", reason_code)
            return
        log.info(
            "Connected to MQTT broker %s:%s", self._settings.mqtt_host, self._settings.mqtt_port
        )
        self._connected.set()
        self._connected_hook()

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.DisconnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        was_connected = self._connected.is_set()
        self._connected.clear()
        if was_connected and reason_code.is_failure:
            log.warning("Lost connection to MQTT broker (%s); reconnecting", reason_code)


class MqttPublisher(MqttConnection):
    def __init__(
        self,
        settings: Settings,
        *,
        will: tuple[str, bytes] | None = None,
        client: mqtt.Client | None = None,
    ) -> None:
        super().__init__(settings, "publisher", client)
        if will is not None:
            topic, payload = will
            self._client.will_set(topic, payload, qos=settings.mqtt_qos, retain=True)

    def publish(self, topic: str, payload: bytes, *, retain: bool = False) -> None:
        info = self._client.publish(topic, payload, qos=self._settings.mqtt_qos, retain=retain)
        if info.rc == mqtt.MQTT_ERR_NO_CONN:
            log.debug("Broker offline; %s queued for redelivery", topic)
        elif info.rc != mqtt.MQTT_ERR_SUCCESS:
            log.warning("Publishing to %s failed: %s", topic, mqtt.error_string(info.rc))


class MqttSubscriber(MqttConnection):
    def __init__(
        self,
        settings: Settings,
        handler: MessageHandler,
        *,
        client: mqtt.Client | None = None,
    ) -> None:
        super().__init__(settings, "dashboard", client)
        self._handler = handler
        self._topic = Topics(settings.mqtt_topic_prefix).everything
        self._client.on_message = self._on_message

    def _connected_hook(self) -> None:
        # Subscribing on every connect restores the subscription after a reconnect.
        self._client.subscribe(self._topic, qos=self._settings.mqtt_qos)
        log.info("Subscribed to %s", self._topic)

    def _on_message(self, client: mqtt.Client, userdata: Any, message: mqtt.MQTTMessage) -> None:
        try:
            # Paho can supply a mutable bytearray; handlers receive immutable bytes.
            self._handler(message.topic, bytes(message.payload))
        except Exception:
            log.exception("Failed to handle message on %s", message.topic)
