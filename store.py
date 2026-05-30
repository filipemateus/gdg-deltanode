"""
app/store.py — in-memory sensor store, status engine, and trend computation (spec §9).

🔒 All mutations are guarded by asyncio.Lock — the MQTT consumer, status-sweep task,
   and REST/WS request handlers all share this store. Critical sections are kept small.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from app.models import Reading, Sensor, Status, TelemetryIn, Trend
from app.registry import build_initial_store

logger = logging.getLogger(__name__)

# Trend dead-band: changes smaller than this (in metres) are "steady"
TREND_EPSILON: float = 0.02


class SensorStore:
    """
    Thread-safe (asyncio-safe) in-memory store for the 6 registry sensors.

    - `_sensors`   : dict[sensor_id, Sensor]  — source of truth for REST + WS snapshots
    - `_last_seen` : dict[sensor_id, datetime | None]  — used ONLY by the status sweep
                     (not part of the public Sensor model)
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._sensors: dict[str, Sensor] = build_initial_store()
        self._last_seen: dict[str, datetime | None] = {
            sid: None for sid in self._sensors
        }

    # ── public reads ─────────────────────────────────────────────────────────

    async def get_all(self) -> list[Sensor]:
        async with self._lock:
            return list(self._sensors.values())

    async def get_one(self, sensor_id: str) -> Sensor | None:
        async with self._lock:
            return self._sensors.get(sensor_id)

    # ── public writes ────────────────────────────────────────────────────────

    async def apply_reading(
        self,
        sensor_id: str,
        telemetry: TelemetryIn,
        now: datetime,
    ) -> Sensor | None:
        """
        Validate sensor identity, compute trend, update the store.

        Returns the updated Sensor on success, or None if sensor_id is unknown
        (caller must drop the frame — fail secure).

        🔒 sensor_id is looked up in the allow-list dict — never used to build
           paths, queries, or dynamic expressions.
        """
        async with self._lock:
            sensor = self._sensors.get(sensor_id)
            if sensor is None:
                return None

            trend = self._compute_trend(sensor.last_reading, telemetry.water_level_m)

            reading = Reading(
                timestamp=telemetry.timestamp if telemetry.timestamp is not None else now,
                water_level_m=telemetry.water_level_m,
                temperature_c=telemetry.temperature_c,
                humidity_pct=telemetry.humidity_pct,
                air_pressure_hpa=telemetry.air_pressure_hpa,
                trend=trend,
            )

            updated = sensor.model_copy(
                update={"last_reading": reading, "status": Status.online}
            )
            self._sensors[sensor_id] = updated
            self._last_seen[sensor_id] = now
            return updated

    async def sweep_status(
        self,
        stale_after: int,
        offline_after: int,
        now: datetime,
    ) -> list[tuple[str, Status]]:
        """
        Recompute status for every sensor from elapsed time since last_seen.

        Returns (sensor_id, new_status) pairs **only for sensors whose status changed**,
        so callers broadcast status messages only on transitions (spec §9).

        Thresholds (seconds):
          < stale_after    → online
          < offline_after  → stale
          ≥ offline_after  → offline
        """
        transitions: list[tuple[str, Status]] = []

        async with self._lock:
            for sid, sensor in self._sensors.items():
                last = self._last_seen[sid]

                if last is None:
                    new_status = Status.offline
                else:
                    age_s = (now - last).total_seconds()
                    if age_s < stale_after:
                        new_status = Status.online
                    elif age_s < offline_after:
                        new_status = Status.stale
                    else:
                        new_status = Status.offline

                if new_status != sensor.status:
                    updated = sensor.model_copy(update={"status": new_status})
                    self._sensors[sid] = updated
                    transitions.append((sid, new_status))
                    logger.info(
                        "sensor_status_transition sensor_id=%s old=%s new=%s",
                        sid,
                        sensor.status.value,
                        new_status.value,
                    )

        return transitions

    async def register_sensor(self, sensor: Sensor) -> bool:
        """
        Add a new sensor to the store at runtime.
        Returns False if the sensor_id already exists (idempotency guard).
        🔒 sensor_id must be server-generated before calling this method.
        """
        async with self._lock:
            if sensor.id in self._sensors:
                return False
            self._sensors[sensor.id] = sensor
            self._last_seen[sensor.id] = None
        logger.info("sensor_registered id=%s", sensor.id)
        return True

    # ── private helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _compute_trend(prev: Reading | None, new_level: float) -> Trend:
        """Rising / falling / stable within TREND_EPSILON dead-band."""
        if prev is None:
            return Trend.stable
        delta = new_level - prev.water_level_m
        if delta > TREND_EPSILON:
            return Trend.rising
        if delta < -TREND_EPSILON:
            return Trend.falling
        return Trend.stable


# ── Module-level singleton ────────────────────────────────────────────────────
# Shared by the MQTT consumer task, status-sweep task, and request handlers.
store = SensorStore()
