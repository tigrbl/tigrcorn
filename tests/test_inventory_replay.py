"""Live HTTP/1.1 replay for the SPEC-2081 retention acceptance case."""

import asyncio
import json

from tigrcorn_config.load import build_config
from tigrcorn_runtime.server.runner import TigrCornServer


async def _app(scope, receive, send):
    await send({"type": "http.response.start", "status": 204, "headers": []})
    await send({"type": "http.response.body"})


async def _request(port, index):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(
            f"GET /replay/{index} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode()
        )
        await writer.drain()
        response = await reader.read()
        assert response.startswith(b"HTTP/1.1 204 "), (index, response)
    finally:
        writer.close()
        await writer.wait_closed()


async def _replay():
    warmup_connections = 1
    additional_connections = 5000
    history_limit = 1024
    idle_seconds = 10
    config = build_config(
        host="127.0.0.1", port=0, lifespan="off", http_versions=["1.1"], access_log=False,
    )
    assert config.inventory.max_closed_connections == config.inventory.max_closed_sessions == history_limit
    server = TigrCornServer(_app, config)
    await server.start()
    try:
        port = server._listeners[0].server.sockets[0].getsockname()[1]
        total_connections = warmup_connections + additional_connections
        for index in range(total_connections):
            await asyncio.wait_for(_request(port, index), timeout=5)

        before_idle = server.connection_inventory()
        await asyncio.sleep(idle_seconds)
        snapshot = server.connection_inventory()
        assert snapshot == before_idle

        counts = snapshot["counts"]
        assert counts["connections"] == counts["sessions"] == history_limit
        assert counts["active_connections"] == counts["active_sessions"] == counts["active_peers"] == 0
        assert {row["metadata"]["path"] for row in snapshot["sessions"].values()} == {
            f"/replay/{index}" for index in range(total_connections - history_limit, total_connections)
        }
        connections = snapshot["connections"]
        sessions = snapshot["sessions"]
        peers = snapshot["peers"]
        for connection_id, connection in connections.items():
            session_id, = connection["session_ids"]
            assert sessions[session_id]["connection_id"] == connection_id
            assert connection_id in peers[connection["peer_id"]]["connection_ids"]
        for peer_id, peer in peers.items():
            assert peer["connection_ids"]
            assert all(connections[key]["peer_id"] == peer_id for key in peer["connection_ids"])

        print(json.dumps({
            "warmup_connections": warmup_connections,
            "additional_connections": additional_connections,
            "idle_seconds": idle_seconds,
            "after_idle": counts,
            "newest_records_verified": True,
            "references_verified": True,
        }, sort_keys=True))
    finally:
        await server.close()


def test_live_http11_inventory_retention_replay():
    asyncio.run(asyncio.wait_for(_replay(), timeout=240))
