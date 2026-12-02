from tigrcorn.sessions.inventory import RuntimeConnectionInventory


def test_inventory_retains_the_newest_records_after_connection_churn() -> None:
    inventory = RuntimeConnectionInventory()
    for sequence in range(5001):
        connection_id = f"connection:{sequence}"
        session_id = f"session:{sequence}"
        inventory.open_connection(
            connection_id,
            transport="tcp",
            protocols=("http1",),
            listener_id="listener:0",
            peer_id=f"peer:{sequence}",
        )
        inventory.open_session(session_id, connection_id=connection_id, kind="http-request")
        inventory.close_session(session_id)
        inventory.close_connection(connection_id)

    snapshot = inventory.snapshot()
    assert snapshot["counts"] == {
        "active_connections": 0,
        "active_sessions": 0,
        "active_peers": 0,
        "connections": 1024,
        "sessions": 1024,
        "peers": 1024,
    }
    assert set(snapshot["connections"]) == {f"connection:{sequence}" for sequence in range(3977, 5001)}
    for connection_id, connection in snapshot["connections"].items():
        assert snapshot["peers"][connection["peer_id"]]["connection_ids"] == [connection_id]
        session_id, = connection["session_ids"]
        assert snapshot["sessions"][session_id]["connection_id"] == connection_id
