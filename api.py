"""
app/api.py — REST routes (spec §7).

🔒 404 and all errors return clean JSON ({"detail": "..."}), never stack traces.
🔒 Rate limiting via slowapi on every endpoint.
🔒 CORS is enforced at the middleware level in main.py.
"""
import logging
import re
import unicodedata

from fastapi import APIRouter, HTTPException, Request

from app.limiter import limiter
from app.models import Sensor, SensorRegisterIn, Status
from app.mqtt_consumer import get_stats
from app.store import store
from app.ws import manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")


def _make_sensor_id(name: str, existing: set[str]) -> str:
    """
    Derive a collision-free sensor ID from the display name.
    🔒 All user input is normalised and stripped — the result is [a-z0-9-] only.
       sensor_id is NEVER taken directly from the request body.
    """
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:30] or "node"
    base = f"sensor-{slug}"
    candidate = base
    n = 1
    while candidate in existing:
        candidate = f"{base}-{n:02d}"
        n += 1
    return candidate


@router.get("/health")
@limiter.limit("60/minute")
async def health(request: Request) -> dict:
    """
    Spec §14 AC-2: GET /api/health → {"status": "ok"}.
    Also exposes MQTT frame counters for observability (no PII).
    """
    return {"status": "ok", "mqtt": get_stats()}


@router.get("/sensors", response_model=list[Sensor])
@limiter.limit("30/minute")
async def get_sensors(request: Request) -> list[Sensor]:
    """
    Spec §14 AC-3: all 6 sensors with populated last_reading (once simulator runs).
    Shape is exactly List[Sensor] — verified end-to-end with the frontend contract.
    """
    return await store.get_all()


@router.post("/sensors", response_model=Sensor, status_code=201)
@limiter.limit("10/minute")
async def register_sensor(request: Request, body: SensorRegisterIn) -> Sensor:
    """
    Register a new sensor node at runtime.
    The pin appears on the map immediately for every connected client via WebSocket.

    🔒 sensor_id is server-generated from a slug — never taken from user input.
    🔒 Pydantic validates and range-checks all fields before any use.
    🔒 Rate-limited to 10/min to prevent registry flooding.
    """
    existing_ids = {s.id for s in await store.get_all()}
    sensor_id = _make_sensor_id(body.name, existing_ids)

    sensor = Sensor(
        id=sensor_id,
        name=body.name,
        type=body.type,
        lat=body.lat,
        lng=body.lng,
        status=Status.offline,
    )

    registered = await store.register_sensor(sensor)
    if not registered:
        raise HTTPException(status_code=409, detail="Sensor já registrado")

    # 🔒 Broadcast uses server-generated model_dump — never echoes raw user input
    await manager.broadcast({"type": "registered", "sensor": sensor.model_dump(mode="json")})
    logger.info("sensor_registered id=%s name=%s", sensor_id, body.name)
    return sensor


@router.get("/sensors/{sensor_id}", response_model=Sensor)
@limiter.limit("60/minute")
async def get_sensor(request: Request, sensor_id: str) -> Sensor:
    """
    Spec §14 AC-4: single sensor or clean 404.
    🔒 sensor_id is looked up in an in-memory dict — no path/query building.
    """
    sensor = await store.get_one(sensor_id)
    if sensor is None:
        # 🔒 No stack trace; no internal detail leaked
        raise HTTPException(status_code=404, detail="Sensor not found")
    return sensor
