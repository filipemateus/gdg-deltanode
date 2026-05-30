# ── Builder stage ──────────────────────────────────────────────────────────────
FROM python:3.11-alpine AS builder

WORKDIR /build

# gcc + musl-dev needed to compile uvloop/httptools C extensions
RUN apk add --no-cache gcc musl-dev libffi-dev

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r requirements.txt

# ── Runtime stage ─────────────────────────────────────────────────────────────
FROM python:3.11-alpine

# 🔒 Run as a non-root user — never run application processes as root
RUN adduser -D appuser

WORKDIR /code

# Copy compiled site-packages and entrypoints from builder (no build tools in runtime)
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

COPY --chown=appuser:appuser . ./app/

USER appuser

EXPOSE 8000

# 🔒 debug=False is enforced in main.py regardless of env; --no-access-log keeps
#    logs clean (request logs with IPs belong in a reverse proxy / load balancer)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
