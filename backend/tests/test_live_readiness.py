from backend.app.execution.live_readiness import evaluate_live_readiness


def test_live_readiness_fails_closed_with_current_vm_vms_state():
    result = evaluate_live_readiness(
        live_mode_supported=False,
        adapter_available=False,
        kotak_market_data_session_connected=False,
        market_feed_connected=False,
        market_feed_stale=True,
        live_broker_reconciliation_healthy=False,
        kill_switch_active=True,
    )
    assert result["ready"] is False
    assert result["live_orders_enabled"] is False
    assert len(result["blockers"]) == 7


def test_live_readiness_lists_only_failed_checks():
    result = evaluate_live_readiness(
        live_mode_supported=True,
        adapter_available=True,
        kotak_market_data_session_connected=True,
        market_feed_connected=True,
        market_feed_stale=False,
        live_broker_reconciliation_healthy=False,
        kill_switch_active=False,
    )
    assert result["ready"] is False
    assert [item["code"] for item in result["blockers"]] == [
        "live_broker_reconciliation_healthy"
    ]
    assert result["live_orders_enabled"] is False


def test_all_readiness_checks_pass_without_granting_order_permission():
    result = evaluate_live_readiness(
        live_mode_supported=True,
        adapter_available=True,
        kotak_market_data_session_connected=True,
        market_feed_connected=True,
        market_feed_stale=False,
        live_broker_reconciliation_healthy=True,
        kill_switch_active=False,
    )
    assert result["ready"] is True
    # This is a diagnostic only. It can never enable the broker.
    assert result["live_orders_enabled"] is False
