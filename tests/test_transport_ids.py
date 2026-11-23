import asyncio

import pytest

from tests.test_server_http1_pytest import _start_server


def test_http1_keepalive_retains_connection_and_allocates_request_ids():
    asyncio.run(_http1_keepalive())


async def _http1_keepalive():
    identities = []

    async def app(scope, receive, send):
        identities.append(scope["extensions"]["tigr.transport_identity"])
        await receive()
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    server, port = await _start_server(app)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            for path in (b"/one", b"/two"):
                writer.write(b"GET " + path + b" HTTP/1.1\r\nHost: localhost\r\n\r\n")
                await writer.drain()
                response = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 3)
                assert b" 204 " in response
        finally:
            writer.close()
            await writer.wait_closed()
        first, second = identities
        assert first["version"] == second["version"] == 1
        assert first["connection_id"] == second["connection_id"]
        assert first["request_id"] != second["request_id"]
        assert "transport_session_id" not in first
    finally:
        await server.close()


@pytest.mark.parametrize("rebind", [False, True])
def test_two_webtransport_sessions_share_one_quic_connection(tmp_path, rebind):
    asyncio.run(_two_webtransport_sessions(tmp_path, rebind=rebind))


async def _two_webtransport_sessions(tmp_path, *, rebind):
    from tests.fixtures_third_party.wt_stream_client import probe_wt_stream
    from tigrcorn.config.load import build_config
    from tigrcorn.server.runner import TigrCornServer
    from tigrcorn.transports.quic.handshake import generate_self_signed_certificate

    cert, key = generate_self_signed_certificate("server.example")
    certfile, keyfile = tmp_path / "cert.pem", tmp_path / "key.pem"
    certfile.write_bytes(cert)
    keyfile.write_bytes(key)
    sessions = {}
    addresses = []
    children = []
    both = asyncio.Event()

    async def app(scope, receive, send):
        identity = scope["extensions"]["tigr.transport_identity"]
        session_id = identity["transport_session_id"]
        assert session_id == scope["session_id"]
        assert (await receive())["type"] == "webtransport.connect"
        sessions[identity["http_stream_id"]] = identity
        addresses.append(scope["client"])
        await send({"type": "webtransport.accept", "session_id": session_id})
        while True:
            event = await receive()
            kind = event["type"]
            if kind in {"webtransport.disconnect", "webtransport.close"}:
                return
            if kind not in {"webtransport.stream.receive", "webtransport.datagram.receive"}:
                continue
            assert event["session_id"] == session_id
            children.append((identity["http_stream_id"], event["data"]))
            if len(children) >= 4:
                both.set()
            if kind == "webtransport.stream.receive":
                await send({
                    "type": "webtransport.stream.send", "session_id": session_id,
                    "stream_id": event["stream_id"], "stream_direction": "bidi",
                    "data": event["data"], "more": False,
                })
            else:
                assert "stream_id" not in event
                await send({
                    "type": "webtransport.datagram.send", "session_id": session_id,
                    "datagram_id": event["datagram_id"], "data": event["data"],
                })

    config = build_config(
        transport="udp", host="127.0.0.1", port=0, lifespan="off",
        http_versions=["3"], protocols=["webtransport"],
        ssl_certfile=str(certfile), ssl_keyfile=str(keyfile),
        webtransport_path="/wt", webtransport_origins=["https://localhost:8088"],
        webtransport_max_sessions=2,
    )
    server = TigrCornServer(app, config)
    await server.start()
    try:
        port = server._listeners[0].transport.get_extra_info("sockname")[1]
        result = await probe_wt_stream(
            "127.0.0.1", port, trusted_certificates=[cert], second_session=True,
            payload=b"first-stream", datagram_payload=b"first-datagram",
            close_connection=False, rebind_before_second_session=rebind,
        )
        await asyncio.wait_for(both.wait(), 3)
        assert result.status == 200
        first, second = sessions["0"], sessions["4"]
        assert first["connection_id"] == second["connection_id"]
        assert (addresses[0] != addresses[1]) is rebind
        assert first["transport_session_id"] != second["transport_session_id"]
        assert first["request_id"] != second["request_id"]
        assert set(children) >= {
            ("0", b"first-stream"), ("0", b"first-datagram"),
            ("4", b"second-stream"), ("4", b"second-datagram"),
        }
    finally:
        await server.close()
