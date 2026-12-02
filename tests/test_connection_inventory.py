from __future__ import annotations

import json
from random import Random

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


def _assert_inventory_references(snapshot):
    connections = snapshot["connections"]
    sessions = snapshot["sessions"]
    peers = snapshot["peers"]
    assert {row["peer_id"] for row in connections.values()} == peers.keys()
    for peer_id, peer in peers.items():
        assert set(peer["connection_ids"]) == {
            key for key, row in connections.items() if row["peer_id"] == peer_id
        }
    for connection_id, connection in connections.items():
        assert set(connection["session_ids"]) == {
            key for key, row in sessions.items() if row["connection_id"] == connection_id
        }
    assert all(row["connection_id"] in connections for row in sessions.values())


def test_inventory_matches_reference_model_under_interleaved_lifecycle():
    inventory = RuntimeConnectionInventory(max_closed_sessions=3, max_closed_connections=2)
    connections = {}
    sessions = {}
    operations = [
        ("open connection", 0, 0),
        ("open session", 0, 0),
        ("open session", 0, 1),
        ("close connection", 0, 0),
        ("open connection", 1, 0),
        ("close connection", 1, 0),
        ("open connection", 2, 0),
        ("close connection", 2, 0),
        ("close session", 0, 0),
        ("close connection", 0, 0),
        ("close session", 0, 1),
    ]
    random = Random(2081)
    for _ in range(600):
        operations.append((
            random.choice(("open connection", "close connection", "open session", "close session")),
            random.randrange(6),
            random.randrange(3),
        ))

    for step, (operation, connection_number, stream) in enumerate(operations):
        connection_id = f"connection:{connection_number}"
        session_id = f"{connection_id}:session:{stream}"
        if operation == "open connection":
            _open_connection(inventory, connection_id, f"peer:{connection_number % 2}")
            connections[connection_id] = None
        elif operation == "close connection":
            inventory.close_connection(connection_id)
            if connection_id in connections and connections[connection_id] is None:
                connections[connection_id] = step
        elif operation == "open session":
            if connection_id in connections and connections[connection_id] is None:
                inventory.open_session(session_id, connection_id=connection_id, kind="http-request")
                sessions[session_id] = (connection_id, None)
        elif operation == "close session":
            inventory.close_session(session_id)
            if session_id in sessions and sessions[session_id][1] is None:
                sessions[session_id] = (connection_id, step)

        closed_sessions = sorted(
            (closed, key) for key, (_, closed) in sessions.items() if closed is not None
        )
        for _, key in closed_sessions[:-3]:
            del sessions[key]
        active_parents = {parent for parent, closed in sessions.values() if closed is None}
        eligible = sorted(
            (closed, key) for key, closed in connections.items()
            if closed is not None and key not in active_parents
        )
        for _, key in eligible[:-2]:
            del connections[key]
            sessions = {sid: entry for sid, entry in sessions.items() if entry[0] != key}

        snapshot = inventory.snapshot()
        assert {key: row["state"] for key, row in snapshot["connections"].items()} == {
            key: "open" if closed is None else "closed" for key, closed in connections.items()
        }, (step, operation, connection_id)
        assert {
            key: (row["connection_id"], row["state"]) for key, row in snapshot["sessions"].items()
        } == {
            key: (parent, "open" if closed is None else "closed")
            for key, (parent, closed) in sessions.items()
        }, (step, operation, session_id)
        _assert_inventory_references(snapshot)


def test_inventory_bookkeeping_stays_bounded_across_churn_batches():
    inventory = RuntimeConnectionInventory(max_closed_sessions=3, max_closed_connections=4)
    for batch in range(8):
        for index in range(150):
            connection_id = f"{batch}:{index}"
            session_id = f"{connection_id}:request"
            _open_connection(inventory, connection_id, f"peer:{connection_id}")
            inventory.open_session(session_id, connection_id=connection_id, kind="http-request")
            if index % 2:
                inventory.close_connection(connection_id)
                inventory.close_session(session_id)
            else:
                inventory.close_session(session_id)
                inventory.close_connection(connection_id)

        snapshot = inventory.snapshot()
        assert snapshot["counts"] == {
            "connections": 4, "sessions": 3, "peers": 4,
            "active_connections": 0, "active_sessions": 0, "active_peers": 0,
        }
        assert set(inventory._closed_sessions) == snapshot["sessions"].keys()
        assert set(inventory._connection_close_order) == snapshot["connections"].keys()
        assert set(inventory._eligible_connections) == snapshot["connections"].keys()
        assert not inventory._active_session_counts
        _assert_inventory_references(snapshot)
