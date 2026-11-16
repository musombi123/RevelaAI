"""Single-process periodic RTB read-only monitoring loop."""
from __future__ import annotations

import asyncio
import logging
import os

from revelai.core.rtb import record_cycle, run_diagnostics
from revelai.core.rtb_services import ecosystem_health_snapshot

logger = logging.getLogger("revelaai.rtb.scheduler")


def _interval_seconds() -> int:
    try:
        value = int(os.getenv("REVELAAI_RTB_INTERVAL_SECONDS", "300"))
    except (TypeError, ValueError):
        value = 300
    return max(60, min(value, 3600))


async def rtb_monitor_loop() -> None:
    """Run a bounded read-only cycle every configured interval while ASGI is alive."""
    while True:
        if os.getenv("REVELAAI_RTB_ENABLED", "true").strip().lower() in {
            "1", "true", "yes", "on"
        }:
            try:
                cycle = await asyncio.to_thread(run_diagnostics)
                ecosystem = await asyncio.to_thread(ecosystem_health_snapshot)
                cycle["ecosystem_services"] = ecosystem
                cycle["external_network_calls"] = any(
                    item.get("id") == "revelacode_backend"
                    and item.get("status") not in {"not_configured", "blocked"}
                    for item in ecosystem.get("services", [])
                )
                if ecosystem.get("status") == "degraded":
                    cycle["status"] = "warning"
                    cycle["findings"].append({
                        "check_id": "ecosystem_services",
                        "severity": "warning",
                        "summary": "The configured RevelaCode Backend health check did not pass.",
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
