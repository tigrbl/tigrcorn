from __future__ import annotations

import asyncio

import pytest

from tests.fixtures_third_party.wt_stream_client import probe_wt_stream
from tigrcorn_config.defaults import default_config
from tigrcorn_config.load import build_config
from tigrcorn_config.model import ListenerConfig
from tigrcorn_observability.logging import AccessLogger, configure_logging
from tigrcorn_protocols.http3.handler import HTTP3DatagramHandler
from tigrcorn_protocols.http3.handler.session import HTTP3Session
from tigrcorn_protocols.sessions import RuntimeConnectionInventory, peer_id_from_address
from tigrcorn_runtime.server.runner import TigrCornServer
from tigrcorn_transports.quic.connection import QuicConnection
from tigrcorn.transports.quic.handshake import generate_self_signed_certificate


async def _app(scope, receive, send):
    return None


def _handler(inventory: RuntimeConnectionInventory) -> HTTP3DatagramHandler:
    return HTTP3DatagramHandler(
        app=_app,
        config=default_config(),
        listener=ListenerConfig(
            kind="udp",
            host="127.0.0.1",
            port=4433,
            protocols=["quic", "http3", "webtransport"],
        ),
        access_logger=AccessLogger(configure_logging("warning"), enabled=False),
        connection_inventory=inventory,
    )


def test_http3_handler_registers_updates_and_closes_connection_inventory() -> None:
    inventory = RuntimeConnectionInventory()
    handler = _handler(inventory)
    session = HTTP3Session(
        addr=("203.0.113.10", 4433),
        quic=QuicConnection(is_client=False, secret=b"shared", local_cid=b"localcid", remote_cid=b"remotecid"),
    )

    handler._assign_session_runtime_id(session)
    handler._register_h3_connection(session)
    session.bytes_received = 10
    session.bytes_sent = 5
    handler._update_h3_connection(session)
    handler._close_h3_connection(session, reason="test-close")
    snapshot = inventory.snapshot()

    connection_id = f"conn:h3:{session.runtime_id}"
    assert snapshot["connections"][connection_id]["transport"] == "quic"
    assert snapshot["connections"][connection_id]["state"] == "closed"
    assert snapshot["connections"][connection_id]["counters"]["bytes_received"] == 10
    assert snapshot["peers"][peer_id_from_address("203.0.113.10:4433")]["connection_ids"] == [connection_id]


def test_http3_connection_close_defers_eviction_until_its_session_closes() -> None:
    inventory = RuntimeConnectionInventory(max_closed_connections=0)
    handler = _handler(inventory)
    session = HTTP3Session(
        addr=("203.0.113.10", 4433),
        quic=QuicConnection(is_client=False, secret=b"shared", local_cid=b"localcid"),
    )
    handler._assign_session_runtime_id(session)
    handler._register_h3_connection(session)
    inventory.open_session(
        "request", connection_id=handler._connection_id_for_session(session), kind="http-request"
    )

    handler._close_h3_connection(session, reason="test-close")
    assert inventory.snapshot()["counts"]["active_sessions"] == 1
    assert inventory.snapshot()["counts"]["connections"] == 1
    inventory.close_session("request", reason="request-complete")
    assert set(inventory.snapshot()["counts"].values()) == {0}


def test_connection_identity_survives_path_and_wire_cid_changes() -> None:
    handler = _handler(RuntimeConnectionInventory())
    session = HTTP3Session(
        addr=("203.0.113.10", 4433),
        quic=QuicConnection(is_client=False, secret=b"shared", local_cid=b"old-cid!"),
    )
    handler._assign_session_runtime_id(session)
    identity = handler._connection_id_for_session(session)

    session.addr = ("203.0.113.11", 4434)
    session.quic.local_cid = b"new-cid!"
    assert handler._connection_id_for_session(session) == identity
    assert handler._trace_session_fields(session)["connection_id"] == identity

    reconnected = HTTP3Session(
        addr=session.addr,
        quic=QuicConnection(is_client=False, secret=b"shared", local_cid=b"new-cid!"),
    )
    handler._assign_session_runtime_id(reconnected)
    assert handler._connection_id_for_session(reconnected) != identity


@pytest.mark.parametrize("close_mode", ["explicit", "idle"])
def test_http3_inventory_retention_after_quic_teardown(tmp_path, close_mode):
    certificate, key = generate_self_signed_certificate("server.example")
    certfile, keyfile = tmp_path / "cert.pem", tmp_path / "key.pem"
    certfile.write_bytes(certificate)
    keyfile.write_bytes(key)

    async def scenario():
        live_snapshots = []
        accepted = set()

        async def app(scope, receive, send):
            session_id = scope["session_id"]
            assert (await receive())["type"] == "webtransport.connect"
            await send({"type": "webtransport.accept", "session_id": session_id})
            accepted.add(session_id)
            if len(accepted) == 2:
                live_snapshots.append(server.connection_inventory())
            while True:
                event = await receive()
                if event["type"] in {"webtransport.close", "webtransport.disconnect"}:
                    return
                if event["type"] == "webtransport.stream.receive":
                    await send({
                        "type": "webtransport.stream.send", "session_id": session_id,
                        "stream_id": event["stream_id"], "stream_direction": "bidi",
                        "data": event["data"], "more": False,
                    })

        config = build_config(
            transport="udp", host="127.0.0.1", port=0, lifespan="off",
            http_versions=["3"], protocols=["webtransport"],
            ssl_certfile=str(certfile), ssl_keyfile=str(keyfile),
            webtransport_path="/wt", webtransport_origins=["https://localhost:8088"],
            webtransport_max_sessions=2,
        )
        config.quic.idle_timeout = 2 if close_mode == "idle" else 30
        config.inventory.max_closed_connections = config.inventory.max_closed_sessions = 1
        server = TigrCornServer(app, config)

        async def wait_for_teardown():
            while server.connection_inventory()["counts"]["active_connections"]:
                await asyncio.sleep(0.01)

        await server.start()
        try:
            port = server._listeners[0].transport.get_extra_info("sockname")[1]
            prior_connection_id = None
            for index in range(2):
                accepted.clear()
                result = await probe_wt_stream(
                    "127.0.0.1", port, trusted_certificates=[certificate],
                    second_session=True, local_cid=f"probe-{index:02}".encode(),
                    close_connection=close_mode == "explicit",
                )
                assert result.status == 200
                assert len(live_snapshots) == index + 1
                live = live_snapshots[-1]
                connection_id, = (
                    cid for cid, row in live["connections"].items() if row["state"] == "open"
                )
                assert live["counts"]["active_connections"] == 1
                assert live["counts"]["active_sessions"] == 2
                assert set(live["connections"][connection_id]["session_ids"]) == accepted
                assert connection_id != prior_connection_id

                await asyncio.wait_for(wait_for_teardown(), 10)
                snapshot = server.connection_inventory()
                assert snapshot["counts"] == {
                    "connections": 1, "sessions": 1, "peers": 1,
                    "active_connections": 0, "active_sessions": 0, "active_peers": 0,
                }
                connection = snapshot["connections"][connection_id]
                session_id, = connection["session_ids"]
                assert session_id in accepted
                assert snapshot["sessions"][session_id]["connection_id"] == connection_id
                assert snapshot["peers"][connection["peer_id"]]["connection_ids"] == [connection_id]
                prior_connection_id = connection_id
        finally:
            await server.close()

    asyncio.run(scenario())
