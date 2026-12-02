from __future__ import annotations

import json

from tigrcorn.sessions.inventory import RuntimeConnectionInventory, peer_id_from_address


def test_connection_inventory_open_update_close_snapshot() -> None:
    inventory = RuntimeConnectionInventory()
    peer_id = peer_id_from_address("127.0.0.1:12345")

    inventory.open_connection(
        "conn:listener:0:1",
        transport="tcp",
        protocols=("http1",),
        listener_id="listener:0",
        peer_id=peer_id,
        remote_address="127.0.0.1:12345",
        local_address="127.0.0.1:8000",
        security={"tls": False},
    )
    inventory.open_session(
        "conn:listener:0:1:http1:0",
        connection_id="conn:listener:0:1",
        kind="http-request",
        metadata={"path": "/"},
    )
    inventory.increment_connection_counter("conn:listener:0:1", "requests")
    inventory.increment_session_counter("conn:listener:0:1:http1:0", "responses")
    inventory.close_session("conn:listener:0:1:http1:0", reason="done")
    inventory.close_connection("conn:listener:0:1", reason="done")
    inventory.close_connection("conn:listener:0:1", reason="again")

    snapshot = inventory.snapshot()

    assert snapshot["schema_version"] == "1.0"
    assert snapshot["counts"]["connections"] == 1
    assert snapshot["counts"]["active_connections"] == 0
    assert snapshot["peers"][peer_id]["connection_ids"] == ["conn:listener:0:1"]
    assert snapshot["connections"]["conn:listener:0:1"]["counters"]["requests"] == 1
    assert snapshot["sessions"]["conn:listener:0:1:http1:0"]["close_reason"] == "done"
    assert json.loads(json.dumps(snapshot, sort_keys=True)) == snapshot


def test_connection_inventory_groups_peer_connections() -> None:
    inventory = RuntimeConnectionInventory()
    peer_id = peer_id_from_address("203.0.113.10:4433")

    for index in range(2):
        inventory.open_connection(
            f"conn:listener:0:{index}",
            transport="quic",
            protocols=("http3", "webtransport"),
            listener_id="listener:0",
            peer_id=peer_id,
            remote_address="203.0.113.10:4433",
        )

    snapshot = inventory.snapshot()

    assert snapshot["counts"]["active_peers"] == 1
    assert snapshot["peers"][peer_id]["connection_ids"] == ["conn:listener:0:0", "conn:listener:0:1"]


def _open_connection(inventory, connection_id, peer_id="peer"):
    inventory.open_connection(
        connection_id, transport="tcp", protocols=("http1",), listener_id="listener:0", peer_id=peer_id
    )


def test_evicts_oldest_closed_sessions_while_connection_stays_open() -> None:
    inventory = RuntimeConnectionInventory(max_closed_sessions=2)
    _open_connection(inventory, "conn")
    for session_id in ("first", "second", "third", "active"):
        inventory.open_session(session_id, connection_id="conn", kind="http-request")

    inventory.close_session("first", reason="complete")
    inventory.close_session("second")
    inventory.close_session("first", reason="duplicate")
    inventory.close_session("third")
    snapshot = inventory.snapshot()
    assert set(snapshot["sessions"]) == {"second", "third", "active"}
    assert snapshot["connections"]["conn"]["session_ids"] == ["active", "second", "third"]
    assert snapshot["counts"]["active_connections"] == snapshot["counts"]["active_sessions"] == 1


def test_deferred_connections_keep_original_close_order_and_clean_up_links() -> None:
    inventory = RuntimeConnectionInventory(max_closed_connections=1)
    _open_connection(inventory, "older", "older-peer")
    _open_connection(inventory, "newer")
    _open_connection(inventory, "live")
    inventory.open_session("older-active", connection_id="older", kind="http-request")
    inventory.open_session("older-closed", connection_id="older", kind="http-request")
    inventory.close_session("older-closed")
    inventory.close_connection("older")
    inventory.close_connection("newer")
    inventory.close_connection("older")
    assert set(inventory.snapshot()["connections"]) == {"older", "newer", "live"}

    inventory.close_session("older-active")
    snapshot = inventory.snapshot()
    assert set(snapshot["connections"]) == {"newer", "live"}
    assert snapshot["sessions"] == {}
    assert set(snapshot["peers"]) == {"peer"}
    assert snapshot["peers"]["peer"]["connection_ids"] == ["live", "newer"]

    inventory.close_connection("live")
    assert inventory.snapshot()["peers"]["peer"]["connection_ids"] == ["live"]


def test_zero_limits_preserve_active_records_until_close() -> None:
    inventory = RuntimeConnectionInventory(max_closed_sessions=0, max_closed_connections=0)
    _open_connection(inventory, "conn")
    inventory.open_session("active", connection_id="conn", kind="http-request")
    inventory.open_session("completed", connection_id="conn", kind="http-request")
    inventory.close_session("completed")
    inventory.close_connection("conn")
    snapshot = inventory.snapshot()
    assert snapshot["connections"]["conn"]["session_ids"] == ["active"]
    assert snapshot["counts"]["active_sessions"] == 1
    inventory.close_session("active")
    assert set(inventory.snapshot()["counts"].values()) == {0}


def test_reopened_records_get_new_close_order_and_unlink_old_parent() -> None:
    inventory = RuntimeConnectionInventory(max_closed_sessions=1, max_closed_connections=1)
    _open_connection(inventory, "reopened", "old-peer")
    inventory.open_session("reused", connection_id="reopened", kind="http-request")
    inventory.close_session("reused")
    inventory.close_connection("reopened")
    _open_connection(inventory, "reopened", "new-peer")
    _open_connection(inventory, "other")
    inventory.open_session("reused", connection_id="other", kind="http-request")
    inventory.open_session("other-request", connection_id="other", kind="http-request")
    inventory.close_session("other-request")
    inventory.close_session("reused")
    inventory.close_connection("other")
    inventory.close_connection("reopened")
    snapshot = inventory.snapshot()
    assert set(snapshot["connections"]) == {"reopened"}
    assert set(snapshot["peers"]) == {"new-peer"}
    assert snapshot["sessions"] == {}
