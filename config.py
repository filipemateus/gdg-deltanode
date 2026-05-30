"""
app/config.py — pydantic-settings: all tunables read from environment / .env.
🔒 No secrets hardcoded. In production use Azure Key Vault / Google Secret Manager
    for BROKER_USERNAME, BROKER_PASSWORD, etc.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Runtime environment
    APP_ENV: str = "dev"

    # MQTT broker — 🔒 cleartext/public is demo-only; prod uses TLS port 8883 + credentials
    BROKER_HOST: str = "broker.hivemq.com"
    BROKER_PORT: int = 1883
    BROKER_USERNAME: str = ""  # empty → anonymous (demo only)
    BROKER_PASSWORD: str = ""  # 🔒 NEVER commit; secret manager in prod

    MQTT_TOPIC: str = "delta/sensors/+/telemetry"

    # 🔒 CORS — comma-separated list; never allow '*' in production
    # localhost:8080 = the nginx frontend (docker compose); 5173 = Vite dev server
    ALLOWED_ORIGINS: str = "http://localhost:8080,http://localhost:5173"

    # Status thresholds (seconds) — must match frontend §4.1 expectations
    STALE_AFTER_S: int = 60
    OFFLINE_AFTER_S: int = 300

    # WebSocket
    WS_MAX_CONNECTIONS: int = 50

    # REST rate limiting (slowapi format: "N/period")
    RATE_LIMIT_SENSORS: str = "30/minute"
    RATE_LIMIT_HEALTH: str = "60/minute"

    # ── derived helpers ──────────────────────────────────────────────────────

    @property
    def origins_list(self) -> list[str]:
        """Parsed list of allowed CORS / WebSocket origins."""
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    @property
    def is_prod(self) -> bool:
        return self.APP_ENV == "prod"


@lru_cache
def get_settings() -> Settings:
    return Settings()


# Module-level singleton — import this everywhere
settings = get_settings()
