#!/usr/bin/env bash
set -Eeuo pipefail

: "${PORT:=8000}"
: "${REVELAAI_CORE_SERVICE_TOKEN:?REVELAAI_CORE_SERVICE_TOKEN must be configured}"

children=()
api_pid=""

shutdown() {
  trap - TERM INT EXIT
  if [[ -n "${api_pid}" ]]; then kill "${api_pid}" 2>/dev/null || true; fi
  for pid in "${children[@]}"; do kill "${pid}" 2>/dev/null || true; done
  for pid in "${children[@]}"; do wait "${pid}" 2>/dev/null || true; done
  if [[ -n "${api_pid}" ]]; then wait "${api_pid}" 2>/dev/null || true; fi
}
trap shutdown TERM INT EXIT

/usr/local/bin/usect-zero --root /app --listen 127.0.0.1:8780 &
children+=("$!")
/usr/local/bin/genesis --mode serve --repo-root /app --listen 127.0.0.1:8781 &
children+=("$!")
/usr/local/bin/revela-mind --repo-root /app --listen 127.0.0.1:8782 --daemon &
children+=("$!")

# Do not expose the public gateway until every internal engine has passed its
# own health endpoint. A failed engine aborts startup instead of silently
# publishing a partially connected runtime.
python - <<'PY'
import time
import urllib.error
import urllib.request

checks = {
    "USECT-ZERO": "http://127.0.0.1:8780/v1/health",
    "Genesis": "http://127.0.0.1:8781/v1/genesis/health",
    "Infinite Mind": "http://127.0.0.1:8782/v1/mind/health",
}
deadline = time.monotonic() + 90
pending = dict(checks)
while pending and time.monotonic() < deadline:
    for name, url in list(pending.items()):
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    print(f"{name} internal bridge ready", flush=True)
                    del pending[name]
        except (OSError, urllib.error.URLError):
            pass
    if pending:
        time.sleep(1)
if pending:
    raise SystemExit("Internal core startup timed out: " + ", ".join(pending))
PY

uvicorn revela_platform.fastapi_app:app --host 0.0.0.0 --port "$PORT" --workers 1 &
api_pid="$!"

# Keep the container healthy only while the gateway and all core processes live.
while kill -0 "$api_pid" 2>/dev/null; do
  for pid in "${children[@]}"; do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "A bundled core process exited; stopping the RevelaAI container." >&2
      exit 1
    fi
  done
  sleep 2
done
wait "$api_pid"
