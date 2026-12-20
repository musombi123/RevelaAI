# Build all three Go engines from their existing module roots.
FROM golang:1.23-bookworm AS core-builder
WORKDIR /src
COPY . .
RUN mkdir -p /out
WORKDIR /src/core-zero
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/usect-zero ./cmd/usect-zero
WORKDIR /src/core-one
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/genesis ./cmd/genesis
WORKDIR /src/core-two
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/revela-mind ./cmd/revela-mind

# One container: the Python gateway and its three private loopback-only Go engines.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app
COPY --from=core-builder /out/usect-zero /usr/local/bin/usect-zero
COPY --from=core-builder /out/genesis /usr/local/bin/genesis
COPY --from=core-builder /out/revela-mind /usr/local/bin/revela-mind

ENV USECT_ZERO_URL=http://127.0.0.1:8780 \
    USECT_ZERO_BASE_URL=http://127.0.0.1:8780 \
    GENESIS_BASE_URL=http://127.0.0.1:8781 \
    MIND_BASE_URL=http://127.0.0.1:8782 \
    USECT_ZERO_LISTEN=127.0.0.1:8780

EXPOSE 8000
CMD ["bash", "/app/scripts/start-bundled-runtime.sh"]
