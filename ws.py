"""
app/ws.py — WebSocket connection manager (spec §8).

🔒 Security controls:
  - Origin header validated by caller before connect() (reject unknown origins).
  - Hard cap on concurrent connections (WS_MAX_CONNECTIONS).
  - Per-send try/except: dead/errored sockets are silently evicted.
  - Server→client only: the WebSocket endpoint discards all inbound client frames.
  - No unvalidated client data is echoed to other clients.
"""
from __future__ import annotations

import asyncio
import logging

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    """Maintains the set of live WebSocket connections and fans-out JSON messages."""

    def __init__(self, max_connections: int = 50) -> None:
        self._max = max_connections
        self._active: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    # ── lifecycle ─────────────────────────────────────────────────────────────

    async def connect(self, ws: WebSocket) -> bool:
        """
        Accept a WebSocket.
        Caller MUST validate Origin before calling this method.
        Returns False (and sends close 1013) if the connection cap is reached.
        """
        # Phase 1: capacity check (brief lock, no I/O inside)
        async with self._lock:
            at_capacity = len(self._active) >= self._max

        if at_capacity:
            await ws.close(code=1013)  # 1013 = Try Again Later
            logger.warning("ws_cap_reached max=%d", self._max)
            return False

        # Phase 2: accept (I/O outside the lock)
        await ws.accept()

        # Phase 3: add to active set (re-check for a tiny race window)
        async with self._lock:
            if len(self._active) >= self._max:
                # Another connection snuck in; reject this one
                await ws.close(code=1013)
                return False
            self._active.add(ws)
            count = len(self._active)

        logger.info("ws_connected total=%d", count)
        return True

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._active.discard(ws)
            count = len(self._active)
        logger.info("ws_disconnected total=%d", count)

    # ── fan-out ───────────────────────────────────────────────────────────────

    async def broadcast(self, message: dict) -> None:
        """
        Send a JSON message to every connected client.
        Dead / errored sockets are caught per-client and evicted after the loop.
        🔒 'message' must be a fully server-generated dict — never echo unvalidated input.
        """
        async with self._lock:
            active_snapshot = list(self._active)

        dead: list[WebSocket] = []
        for ws in active_snapshot:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)

        if dead:
            async with self._lock:
                for ws in dead:
                    self._active.discard(ws)
            logger.info("ws_evicted_dead count=%d", len(dead))

    # ── introspection ─────────────────────────────────────────────────────────

    @property
    def count(self) -> int:
        return len(self._active)


# ── Module-level singleton ────────────────────────────────────────────────────
manager = ConnectionManager()
