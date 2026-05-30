"""
app/main.py — FastAPI application entry point (spec §3 / §8 / §11).

Lifespan:
  startup  → launch MQTT consumer task + status-sweep task
  shutdown → cancel both tasks cleanly

🔒 Security controls wired here:
  - CORSMiddleware: origins from env, never '*'
  - slowapi rate limiting + exception handler
  - Global exception handler: no stack traces to client
  - WebSocket Origin check: reject unknown origins before accept
  - WS server→client only: inbound frames are discarded
  - debug=False always (even in dev, per OWASP ASVS L2)
"""
from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.api import router as api_router
from app.config import settings
from app.limiter import limiter
from app.mqtt_consumer import mqtt_consumer_loop
from app.store import store
from app.ws import manager

# ── Logging ───────────────────────────────────────────────────────────────────
# 🔒 Format logs without PII, passwords, or raw payloads.
# In production ship these to a SIEM / log aggregator (Datadog, CloudWatch, etc.)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


# ── Background tasks ──────────────────────────────────────────────────────────

async def _status_sweep_task() -> None:
    """
    Runs every 10 s; recomputes sensor status from elapsed time, broadcasts
    status-change messages for any sensor whose status transitions (spec §9).
    """
    while True:
        await asyncio.sleep(10)
        now = datetime.now(tz=timezone.utc)
        transitions = await store.sweep_status(
            stale_after=settings.STALE_AFTER_S,
            offline_after=settings.OFFLINE_AFTER_S,
            now=now,
        )
        for sensor_id, new_status in transitions:
            await manager.broadcast(
                {
                    "type": "status",
                    "sensor_id": sensor_id,
                    "status": new_status.value,  # str enum → string for JSON
                }
            )


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN001
    """
    FastAPI lifespan context manager.
    Spec §14 AC-1: on startup the app connects to the broker and seeds 6 sensors.
    """
    logger.info(
        "startup: broker=%s:%d env=%s",
        settings.BROKER_HOST,
        settings.BROKER_PORT,
        settings.APP_ENV,
    )

    consumer_task = asyncio.create_task(
        mqtt_consumer_loop(), name="mqtt_consumer"
    )
    sweep_task = asyncio.create_task(
        _status_sweep_task(), name="status_sweep"
    )

    yield  # ← app is live here

    logger.info("shutdown: cancelling background tasks")
    for task in (consumer_task, sweep_task):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    logger.info("shutdown: complete")


# ── Application factory ───────────────────────────────────────────────────────

app = FastAPI(
    title="Delta Sensors API",
    description="DePIN Tide & River Monitor — Delta do Parnaíba",
    version="1.0.0",
    # 🔒 Docs disabled in production; no schema exposure
    docs_url="/docs" if not settings.is_prod else None,
    redoc_url="/redoc" if not settings.is_prod else None,
    # 🔒 debug=False — never expose internal error detail to clients
    debug=False,
    lifespan=lifespan,
)

# ── Rate limiting ─────────────────────────────────────────────────────────────
app.state.limiter = limiter
app.add_middleware(SlowAPIMiddleware)


# 🔒 Rate-limit exceeded → clean 429, no stack trace
@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests — please slow down"},
        headers={"Retry-After": "60"},
    )


# ── CORS ──────────────────────────────────────────────────────────────────────
# 🔒 Origins from env only — wildcard '*' is never acceptable in production
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list,
    allow_credentials=False,       # no cookies / auth headers for REST
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["Content-Type"],
)


# ── Global exception handler ──────────────────────────────────────────────────
# 🔒 Catch-all: log server-side, return generic message — no stack traces to client
@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, HTTPException):
        # Pass through expected HTTP errors with their clean messages
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
        )
    logger.error(
        "unhandled_exception path=%s method=%s error_type=%s",
        request.url.path,
        request.method,
        type(exc).__name__,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


# ── REST routes ───────────────────────────────────────────────────────────────
app.include_router(api_router)


# ── WebSocket endpoint ────────────────────────────────────────────────────────

@app.websocket("/ws/sensors")
async def ws_sensors(websocket: WebSocket) -> None:
    """
    Spec §8 / §14 AC-5.

    On connect: validates Origin, accepts, sends snapshot, then loops discarding
    any inbound client frames (server→client only for the MVP).

    MQTT consumer and status-sweep tasks fan-out "reading" and "status" messages
    to all connected clients via manager.broadcast().
    """
    # 🔒 Origin check: reject connections from non-allow-listed origins
    origin = websocket.headers.get("origin", "")
    if origin and origin not in settings.origins_list:
        logger.warning("ws_rejected_origin origin=%s", origin)
        await websocket.close(code=1008)  # 1008 = Policy Violation
        return

    # 🔒 Connection cap enforced inside manager.connect()
    connected = await manager.connect(websocket)
    if not connected:
        return

    try:
        # Spec §8 / §14 AC-5: send full snapshot immediately on connect
        sensors = await store.get_all()
        snapshot = {
            "type": "snapshot",
            "sensors": [s.model_dump(mode="json") for s in sensors],
        }
        await websocket.send_json(snapshot)

        # 🔒 Server→client only: receive and discard any client-sent frames.
        # We must keep receiving so disconnect events are detected promptly.
        while True:
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                break
            # Any other inbound frame (websocket.receive or websocket.bytes) → silently ignore
            logger.debug("ws_ignored_inbound_frame client=%s", id(websocket))

    except WebSocketDisconnect:
        pass  # clean client disconnect
    except Exception as exc:
        logger.error(
            "ws_session_error error_type=%s", type(exc).__name__
        )
    finally:
        await manager.disconnect(websocket)
