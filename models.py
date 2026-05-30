"""
app/models.py — Pydantic v2 domain models.

🔒 TelemetryIn is the untrusted-input firewall: any frame from MQTT that fails
   Pydantic validation is dropped before it ever touches the store.

Timestamps: custom @field_serializer emits ISO-8601 UTC with 'Z' suffix
(spec §6: "Timestamps serialized as ISO-8601 UTC with Z").
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field, field_serializer


class SensorType(str, Enum):
    river = "river"
    sea = "sea"
    tide = "tide"


class Status(str, Enum):
    online = "online"
    stale = "stale"
    offline = "offline"


class Trend(str, Enum):
    rising = "rising"
    falling = "falling"
    stable = "stable"   # frontend sanitizeReading allowlist: ['rising','falling','stable']


class Reading(BaseModel):
    """A validated, enriched sensor reading — backend-computed trend included."""

    timestamp: datetime
    water_level_m: float = Field(ge=-10, le=20)
    temperature_c: float = Field(ge=-5, le=60)
    humidity_pct: float = Field(ge=0, le=100)
    air_pressure_hpa: float = Field(ge=850, le=1100)
    trend: Trend | None = None

    @field_serializer("timestamp")
    def _serialize_ts(self, dt: datetime, _info) -> str:  # noqa: ANN001
        """Always emit Z-suffixed UTC ISO-8601 string (frontend contract)."""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class TelemetryIn(BaseModel):
    """
    Raw inbound MQTT frame — UNTRUSTED INPUT.
    Pydantic range constraints are the validation firewall (spec §4.2 / §11).
    Out-of-range or wrong-type → ValidationError → frame is dropped.
    """

    timestamp: datetime | None = None          # optional; backend stamps if absent
    water_level_m: float = Field(ge=-10, le=20)
    temperature_c: float = Field(ge=-5, le=60)
    humidity_pct: float = Field(ge=0, le=100)
    air_pressure_hpa: float = Field(ge=850, le=1100)


class Sensor(BaseModel):
    """
    Full sensor record — the shape returned by REST and WebSocket (spec §6).
    Enum fields (type, status, trend) serialise as their string values in JSON mode.
    """

    id: str
    name: str
    type: SensorType
    lat: float
    lng: float
    status: Status = Status.offline
    last_reading: Reading | None = None


class SensorRegisterIn(BaseModel):
    """
    Validated input for POST /api/sensors — untrusted user data.
    🔒 sensor_id is always server-generated; this model accepts only
       the fields a user should supply.
    """

    name: str = Field(min_length=1, max_length=80)
    type: SensorType
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
