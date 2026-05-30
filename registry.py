"""
app/registry.py — static sensor registry (spec §5).

🔒 sensor_id values from MQTT topics are matched against this allow-list.
   Any topic carrying an unknown sensor_id is dropped (fail-secure: never fabricate a reading).
   IDs are never used to build file paths or database queries.
"""
from __future__ import annotations

from app.models import Sensor, SensorType, Status

# Must match the frontend mock dataset exactly — shape: sensor_id → metadata dict
REGISTRY: dict[str, dict] = {
    "sensor-canarias-01": {
        "name": "Boia Ilha das Canárias",
        "type": SensorType.river,
        "lat": -2.766,
        "lng": -41.855,
    },
    "sensor-foz-02": {
        "name": "Boia Foz do Parnaíba",
        "type": SensorType.sea,
        "lat": -2.735,
        "lng": -41.820,
    },
    "sensor-tutoia-03": {
        "name": "Estação Tutóia",
        "type": SensorType.tide,
        "lat": -2.760,
        "lng": -42.270,
    },
    "sensor-pedradosal-04": {
        "name": "Boia Pedra do Sal",
        "type": SensorType.sea,
        "lat": -2.808,
        "lng": -41.715,
    },
    "sensor-staisabel-05": {
        "name": "Estação Ilha Grande",
        "type": SensorType.river,
        "lat": -2.840,
        "lng": -41.780,
    },
    "sensor-lencois-06": {
        "name": "Boia Lençóis",
        "type": SensorType.tide,
        "lat": -2.790,
        "lng": -41.760,
    },
}


def build_initial_store() -> dict[str, Sensor]:
    """
    Seed the in-memory store from the registry.
    All sensors start as status=offline, last_reading=None (spec §14 AC-1).
    """
    return {
        sid: Sensor(id=sid, status=Status.offline, **meta)
        for sid, meta in REGISTRY.items()
    }
