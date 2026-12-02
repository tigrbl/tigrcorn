"""Collect the retained-inventory regressions in the standard pytest mirror."""

from tests.test_connection_inventory import (
    test_inventory_bookkeeping_stays_bounded_across_churn_batches,
    test_inventory_matches_reference_model_under_interleaved_lifecycle,
)
from tests.test_http3_connection_inventory import test_http3_inventory_retention_after_quic_teardown
from tests.test_quic_idle_session_enforcement import test_http3_session_timer_enforces_local_quic_idle_timeout
from tests.test_worker_inventory import test_inventory_caps_are_applied_per_worker


__all__ = [
    "test_http3_inventory_retention_after_quic_teardown",
    "test_http3_session_timer_enforces_local_quic_idle_timeout",
    "test_inventory_bookkeeping_stays_bounded_across_churn_batches",
    "test_inventory_caps_are_applied_per_worker",
    "test_inventory_matches_reference_model_under_interleaved_lifecycle",
]
