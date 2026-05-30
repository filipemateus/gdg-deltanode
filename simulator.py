#!/usr/bin/env python3
"""
simulator.py — Delta Sensors MQTT simulator (spec §10).

Publishes realistic random-walk telemetry for all 6 registry sensors.
Acts as the "DePIN stand-in" — students can later swap this for a real
ESP32 publishing to the same topics with zero backend changes.

Usage:
    python simulator.py
    python simulator.py --broker localhost --port 1883 --interval 3
    python simulator.py --sensors sensor-canarias-01,sensor-foz-02

🔒 This is a demo tool for the workshop. The public HiveMQ broker is
   unauthenticated and cleartext — never use it for production data.
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("delta-simulator")

# ── Topic template ────────────────────────────────────────────────────────────

TOPIC_TEMPLATE = "delta/sensors/{sensor_id}/telemetry"

# ── Sensor initial states (Delta do Parnaíba baselines) ──────────────────────

@dataclass
class SensorState:
    sensor_id: str
    # Current simulated values
    water_level_m: float
    temperature_c: float
    humidity_pct: float
    air_pressure_hpa: float
    # Dropout control: epoch-seconds until which this sensor stays silent
    silent_until: float = field(default=0.0)


INITIAL_STATES: list[SensorState] = [
    SensorState("sensor-canarias-01",  water_level_m=1.50, temperature_c=28.0, humidity_pct=75.0, air_pressure_hpa=1010.0),
    SensorState("sensor-foz-02",       water_level_m=0.80, temperature_c=28.5, humidity_pct=80.0, air_pressure_hpa=1011.0),
    SensorState("sensor-tutoia-03",    water_level_m=1.10, temperature_c=27.8, humidity_pct=78.0, air_pressure_hpa=1010.5),
    SensorState("sensor-pedradosal-04",water_level_m=0.60, temperature_c=29.0, humidity_pct=82.0, air_pressure_hpa=1012.0),
    SensorState("sensor-staisabel-05", water_level_m=1.80, temperature_c=27.5, humidity_pct=74.0, air_pressure_hpa=1009.5),
    SensorState("sensor-lencois-06",   water_level_m=1.20, temperature_c=28.2, humidity_pct=77.0, air_pressure_hpa=1010.8),
]

# Dropout exercise: every DROPOUT_EVERY seconds, silence one random sensor
# for DROPOUT_DURATION seconds → exercises stale → offline → recovery in the UI (spec §14 AC-8)
DROPOUT_EVERY: int = 120     # seconds between dropout events
DROPOUT_DURATION: int = 90   # seconds a sensor stays silent


# ── Helpers ───────────────────────────────────────────────────────────────────

def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _random_walk(value: float, step: float, lo: float, hi: float) -> float:
    """Random-walk with soft boundary clamping."""
    return _clamp(value + random.uniform(-step, step), lo, hi)


def _build_payload(state: SensorState) -> str:
    """Construct a valid telemetry JSON payload string."""
    data = {
        "timestamp": datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "water_level_m": round(state.water_level_m, 3),
        "temperature_c": round(state.temperature_c, 2),
        "humidity_pct": round(state.humidity_pct, 1),
        "air_pressure_hpa": round(state.air_pressure_hpa, 2),
    }
    return json.dumps(data)


# ── paho-mqtt client factory ──────────────────────────────────────────────────

def _make_client(client_id: str) -> mqtt.Client:
    """
    Create a paho-mqtt client compatible with paho-mqtt 2.x.
    Falls back gracefully to 1.x API if CallbackAPIVersion is unavailable.
    """
    try:
        # paho-mqtt 2.x
        from paho.mqtt.enums import CallbackAPIVersion  # type: ignore[import]
        client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=True,
        )
    except (ImportError, AttributeError):
        # paho-mqtt 1.x fallback
        client = mqtt.Client(client_id=client_id, clean_session=True)
    return client


# ── Main loop ─────────────────────────────────────────────────────────────────

def run(
    broker: str,
    port: int,
    interval: float,
    sensor_ids: list[str],
    username: str = "",
    password: str = "",
) -> None:
    states = {s.sensor_id: s for s in INITIAL_STATES if s.sensor_id in sensor_ids}

    if not states:
        logger.error("No matching sensors for IDs: %s", sensor_ids)
        sys.exit(1)

    client_id = f"delta-sim-{random.randint(1000, 9999)}"
    client = _make_client(client_id)

    if username:
        client.username_pw_set(username, password or None)

    def on_connect(client, userdata, flags, *args):  # noqa: ANN001
        # Signature accepts both 1.x (rc as 4th arg) and 2.x (ReasonCode object)
        rc = args[0] if args else "?"
        logger.info("mqtt_connected rc=%s", rc)

    def on_disconnect(client, userdata, *args):  # noqa: ANN001
        rc = args[0] if args else "?"
        logger.warning("mqtt_disconnected rc=%s", rc)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect

    logger.info("connecting broker=%s:%d", broker, port)
    client.connect(broker, port, keepalive=60)
    client.loop_start()
    logger.info(
        "simulator_started sensors=%s interval=%.1fs",
        list(states.keys()),
        interval,
    )

    last_dropout_at = time.monotonic() - DROPOUT_EVERY  # trigger first dropout soon-ish

    try:
        while True:
            now_mono = time.monotonic()

            # ── Periodic random dropout (spec §10) ────────────────────────
            if now_mono - last_dropout_at >= DROPOUT_EVERY:
                target = random.choice(list(states.values()))
                target.silent_until = now_mono + DROPOUT_DURATION
                logger.info(
                    "sim_dropout_start sensor_id=%s duration=%ds",
                    target.sensor_id,
                    DROPOUT_DURATION,
                )
                last_dropout_at = now_mono

            for sid, state in states.items():
                if now_mono < state.silent_until:
                    continue  # sensor in deliberate dropout

                # ── Random-walk values (spec §10 ranges) ─────────────────
                state.water_level_m   = _random_walk(state.water_level_m,    0.05, -10.0,  20.0)
                state.temperature_c   = _random_walk(state.temperature_c,     0.2,  -5.0,  60.0)
                state.humidity_pct    = _random_walk(state.humidity_pct,      1.0,   0.0, 100.0)
                state.air_pressure_hpa = _random_walk(state.air_pressure_hpa, 0.3, 850.0, 1100.0)

                topic = TOPIC_TEMPLATE.format(sensor_id=sid)
                payload = _build_payload(state)
                result = client.publish(topic, payload, qos=0)
                if result.rc != 0:
                    logger.warning("mqtt_publish_failed sensor_id=%s rc=%d", sid, result.rc)
                else:
                    logger.debug("sim_published sensor_id=%s", sid)

            time.sleep(interval)

    except KeyboardInterrupt:
        logger.info("simulator_stopping")
    finally:
        client.loop_stop()
        client.disconnect()
        logger.info("simulator_stopped")


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> None:
    all_ids = [s.sensor_id for s in INITIAL_STATES]

    parser = argparse.ArgumentParser(
        description="Delta Sensors MQTT Simulator — publishes telemetry for the 6 registry sensors."
    )
    parser.add_argument(
        "--broker",
        default="broker.hivemq.com",
        help="MQTT broker hostname (default: broker.hivemq.com)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=1883,
        help="MQTT broker port (default: 1883)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=3.0,
        help="Publish interval in seconds (default: 3)",
    )
    parser.add_argument(
        "--sensors",
        default=",".join(all_ids),
        help="Comma-separated sensor IDs to simulate (default: all 6)",
    )
    parser.add_argument(
        "--username",
        default="",
        help="MQTT broker username (default: anonymous)",
    )
    parser.add_argument(
        "--password",
        default="",
        help="MQTT broker password — prefer env var BROKER_PASSWORD",
    )
    args = parser.parse_args()

    sensor_ids = [s.strip() for s in args.sensors.split(",") if s.strip()]
    run(
        broker=args.broker,
        port=args.port,
        interval=args.interval,
        sensor_ids=sensor_ids,
        username=args.username,
        password=args.password,
    )


if __name__ == "__main__":
    main()
