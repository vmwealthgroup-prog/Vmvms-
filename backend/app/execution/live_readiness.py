"""Read-only live execution readiness diagnostics.

This module never enables trading or submits broker orders. A readiness
result is informational and does not grant execution permission.
"""
from __future__ import annotations


def evaluate_live_readiness(
    *,
    live_mode_supported: bool,
    adapter_available: bool,
    kotak_market_data_session_connected: bool,
    market_feed_connected: bool,
    market_feed_stale: bool,
    live_broker_reconciliation_healthy: bool,
    kill_switch_active: bool,
) -> dict:
    checks = {
        "live_mode_supported": bool(live_mode_supported),
        "live_order_adapter_available": bool(adapter_available),
        "kotak_market_data_session_connected": bool(kotak_market_data_session_connected),
        "market_feed_connected": bool(market_feed_connected),
        "market_feed_fresh": not bool(market_feed_stale),
        "live_broker_reconciliation_healthy": bool(live_broker_reconciliation_healthy),
        "kill_switch_released": not bool(kill_switch_active),
    }
    descriptions = {
        "live_mode_supported": "Application is still restricted to PAPER mode.",
        "live_order_adapter_available": "Kotak live order adapter is not implemented or enabled.",
        "kotak_market_data_session_connected": "Kotak market-data session is not connected.",
        "market_feed_connected": "Kotak market feed is not connected.",
        "market_feed_fresh": "Market feed is stale.",
        "live_broker_reconciliation_healthy": "Live broker order/position reconciliation is not available and verified.",
        "kill_switch_released": "Global kill switch is active.",
    }
    blockers = [
        {"code": code, "message": descriptions[code]}
        for code, passed in checks.items()
        if not passed
    ]
    ready = not blockers
    return {
        "ready": ready,
        "live_orders_enabled": False,
        "checks": checks,
        "blockers": blockers,
        "message": (
            "Readiness checks passed; execution still requires a separately approved release."
            if ready else "Live trading is blocked. Resolve every listed blocker before a release review."
        ),
    }
