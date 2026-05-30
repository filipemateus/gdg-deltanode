"""
app/mqtt_consumer.py — aiomqtt async subscriber (spec §4 / §9).

Security design:
  🔒 Every MQTT frame is validated with TelemetryIn (Pydantic) before touching the store.
  🔒 sensor_id extracted from the topic is matched against the registry allow-list.
  🔒 Any parse failure, type error, or out-of-range value → drop frame, increment counter.
  🔒 The consumer loop NEVER crashes on a single bad frame — try/except per message.
  🔒 Logs contain counters and error types only — never raw payloads (no PII in logs).
  🔒 No eval / dynamic exec on payload data.
  🔒 Re-connects with exponential back-off on broker disconnect.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

import aiomqtt
from pydantic import ValidationError

from app.config import settings
from app.models import TelemetryIn
from app.store import store
from app.ws import manager

logger = logging.getLogger(__name__)

# Prometheus-style counters (in-memory; expose via /metrics stretch goal)
_frames_received: int = 0
_frames_dropped: int = 0

# Topic structure: delta/sensors/{sensor_id}/telemetry → 4 parts, index 2 = sensor_id
_TOPIC_PARTS = 4
_SENSOR_ID_INDEX = 2
_EXPECTED_SUFFIX = "telemetry"


# ── Public entry point ────────────────────────────────────────────────────────

async def mqtt_consumer_loop() -> None:
    """
    Main MQTT subscriber loop.  Called as an asyncio task in the FastAPI lifespan.
    Re-connects with capped exponential back-off on any MqttError.
    CancelledError re-raised cleanly on shutdown.
    """
    global _frames_received, _frames_dropped

    reconnect_delay = 2  # seconds — doubles on each failure, capped at 60

    while True:
        try:
            client_kwargs: dict = {
                "hostname": settings.BROKER_HOST,
                "port": settings.BROKER_PORT,
            }
            # 🔒 Only add credentials if provided — empty strings → anonymous (demo)
            if settings.BROKER_USERNAME:
                client_kwargs["username"] = settings.BROKER_USERNAME
            if settings.BROKER_PASSWORD:
                client_kwargs["password"] = settings.BROKER_PASSWORD

            logger.info(
                "mqtt_connecting host=%s port=%d",
                settings.BROKER_HOST,
                settings.BROKER_PORT,
            )

            async with aiomqtt.Client(**client_kwargs) as client:
                await client.subscribe(settings.MQTT_TOPIC, qos=0)
                logger.info("mqtt_subscribed topic=%s", settings.MQTT_TOPIC)
                reconnect_delay = 2  # reset on successful connect

                async for message in client.messages:
                    _frames_received += 1
                    await _handle_message(message)

        except aiomqtt.MqttError as exc:
            logger.error(
                "mqtt_error error_type=%s reconnecting_in=%ds",
                type(exc).__name__,
                reconnect_delay,
            )
            await asyncio.sleep(reconnect_delay)
            reconnect_delay = min(reconnect_delay * 2, 60)

        except asyncio.CancelledError:
            logger.info("mqtt_consumer_cancelled")
            raise  # propagate so the lifespan can clean up


# ── Per-message handler ───────────────────────────────────────────────────────

async def _handle_message(message: aiomqtt.Message) -> None:
    """
    Process one MQTT message.
    Any exception is caught and counted — the consumer loop must never crash.
    """
    global _frames_dropped

    try:
        # ── 1. Parse topic → sensor_id ────────────────────────────────────
        #    e.g. "delta/sensors/sensor-canarias-01/telemetry"
        topic_str = str(message.topic)
        parts = topic_str.split("/")

        if len(parts) != _TOPIC_PARTS or parts[_SENSOR_ID_INDEX + 1] != _EXPECTED_SUFFIX:
            _frames_dropped += 1
            logger.warning(
                "mqtt_drop_bad_topic frames_dropped=%d", _frames_dropped
            )
            return

        sensor_id = parts[_SENSOR_ID_INDEX]

        # ── 2. Decode + validate payload via Pydantic (the untrusted-input firewall)
        raw_payload = message.payload.decode("utf-8", errors="replace")
        telemetry = TelemetryIn.model_validate_json(raw_payload)

        # ── 3. Apply to store (also validates sensor_id against the registry) ──
        now = datetime.now(tz=timezone.utc)
        updated_sensor = await store.apply_reading(sensor_id, telemetry, now)

        if updated_sensor is None:
            # sensor_id not in registry allow-list → drop (fail secure)
            _frames_dropped += 1
            logger.warning(
                "mqtt_drop_unknown_sensor sensor_id=%s frames_dropped=%d",
                sensor_id,
                _frames_dropped,
            )
            return

        # ── 4. Fan-out "reading" WebSocket message ─────────────────────────
        #    Key is "last_reading" — frontend's onmessage reads msg.last_reading:
        #      upsertSensor({ id: msg.sensor_id, last_reading: msg.last_reading })
        #    Using "reading" (spec §8.2) would leave msg.last_reading=undefined → readings never shown.
        reading_payload = updated_sensor.last_reading.model_dump(mode="json")
        await manager.broadcast(
            {
                "type": "reading",
                "sensor_id": sensor_id,
                "last_reading": reading_payload,   # 🔒 frontend contract key
            }
        )

    except (ValidationError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        _frames_dropped += 1
        # Log type only — never log raw payload (could contain unexpected PII)
        logger.warning(
            "mqtt_drop_invalid_frame frames_dropped=%d error_type=%s",
            _frames_dropped,
            type(exc).__name__,
        )

    except Exception as exc:  # noqa: BLE001
        _frames_dropped += 1
        logger.error(
            "mqtt_drop_unexpected_error frames_dropped=%d error_type=%s",
            _frames_dropped,
            type(exc).__name__,
        )


def get_stats() -> dict:
    """Return frame counters for the /api/health or future /metrics endpoint."""
    return {
        "frames_received": _frames_received,
        "frames_dropped": _frames_dropped,
    }
