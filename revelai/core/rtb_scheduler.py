"""Single-process periodic RTB read-only monitoring loop."""
from __future__ import annotations

import asyncio
import logging
import os

from revelai.core.rtb import record_cycle, run_diagnostics
from revelai.core.rtb_services import service_health_snapshot

logger = logging.getLogger("revelaai.rtb.scheduler")


def _interval_seconds() -> int:
    try:
        value = int(os.getenv("REVELAAI_RTB_INTERVAL_SECONDS", "300"))
    except (TypeError, ValueError):
        value = 300
    return max(60, min(value, 3600))


async def rtb_monitor_loop() -> None:
    """Run bounded local and configured first-party service checks while ASGI is alive."""
    while True:
        if os.getenv("REVELAAI_RTB_ENABLED", "true").strip().lower() in {
            "1", "true", "yes", "on"
        }:
            try:
                cycle = await asyncio.to_thread(run_diagnostics)
                services = await asyncio.to_thread(service_health_snapshot)
                cycle["ecosystem"] = services
                cycle["external_network_calls"] = any(
                    item.get("id") == "revelacode_backend"
                    and item.get("status") not in {"not_configured", "blocked"}
                    for item in services.get("services", [])
                )
                if services.get("status") == "degraded":
                    cycle["status"] = "warning"
                    cycle["findings"].append({
                        "check_id": "ecosystem_services",
                        "severity": "warning",
                        "summary": "One or more configured first-party services did not pass their health check.",
                    })
                await asyncio.to_thread(record_cycle, cycle, "system:rtb-scheduler")
                logger.info(
                    "RTB scheduled cycle completed | status=%s | findings=%s",
                    cycle.get("status"),
                    len(cycle.get("findings", [])),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "RTB scheduled cycle unavailable | error_type=%s",
                    type(exc).__name__,
                )
        await asyncio.sleep(_interval_seconds())
