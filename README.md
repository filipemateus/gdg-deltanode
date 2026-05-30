# Delta Sensors — DePIN Tide & River Monitor

Full-stack demo for the Delta do Parnaíba water-sensor network: an MQTT broker, a
FastAPI backend (consumer + REST + WebSocket), an nginx-served frontend dashboard,
and a telemetry simulator — all orchestrated by Docker Compose.

## Quickstart — one command

```bash
docker compose up
```

Then open **http://localhost:8080**.

That's it. The simulator starts publishing telemetry for all 6 sensors, the
backend validates and enriches it, and the dashboard shows live-updating markers
and tooltips with no further setup.

```bash
docker compose up -d     # detached
docker compose logs -f   # follow logs
docker compose down      # stop & remove everything
```

## What runs

| Service | Image / build | Port | Role |
|---|---|---|---|
| `mqtt` | eclipse-mosquitto:2.0 | 1883 | MQTT broker |
| `backend` | local Dockerfile | (internal) | FastAPI: MQTT consumer + REST + WebSocket |
| `frontend` | nginx:1.27-alpine | 8080 | Serves the dashboard + proxies `/api` and `/ws` |
| `simulator` | local Dockerfile | — | Publishes realistic telemetry for 6 sensors |

## How the pieces connect

The browser only ever talks to the frontend on port 8080. Nginx serves the static
dashboard and reverse-proxies `/api/*` and `/ws/*` to the backend over the internal
Docker network. Because the browser sees a single origin, the dashboard's
`API_BASE = ''` works unchanged and there are no CORS issues.

```
browser ──http://localhost:8080──► frontend (nginx)
                                      ├── /            → static dashboard
                                      ├── /api/*       → backend:8000
                                      └── /ws/sensors  → backend:8000  (WebSocket)

simulator ──publish──► mqtt:1883 ──subscribe──► backend (validate → enrich → broadcast)
```

The backend port is intentionally not published to the host — the proxy is the
only public entry point. To debug the API directly, uncomment the `ports` block
under `backend` in `docker-compose.yml`.

## Attaching a real sensor

The broker port 1883 is exposed, so a real ESP32 (or `mosquitto_pub`) can publish
to `delta/sensors/{sensor_id}/telemetry` and the backend will pick it up with zero
changes. Stop the simulator first if you want only real data:

```bash
docker compose stop simulator
```

## Configuration

All values are set inline in `docker-compose.yml`. For local (non-Docker) runs,
copy `.env.example` to `.env`. Security notes are flagged with 🔒 throughout the
source. This stack is a demo: production needs MQTT over TLS, secrets from a
secret manager, and HTTPS/WSS at the proxy.
