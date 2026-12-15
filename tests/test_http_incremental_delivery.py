"""Gate the producer so collecting the complete response cannot pass."""

import asyncio
import pytest
from tigrcorn.config.load import build_config
from tigrcorn.server.runner import TigrCornServer


@pytest.mark.asyncio
async def test_first_chunk_visible_before_producer_returns():
    release = asyncio.Event()

    async def app(scope, receive, send):
        await send(dict(type="http.response.start", status=200, headers=[]))
        await send(dict(type="http.response.body", body=b"first", more_body=True))
        await release.wait()
        await send(dict(type="http.response.body", body=b"last"))

    server = TigrCornServer(
        app,
        build_config(host="127.0.0.1", port=0, lifespan="off", http_versions=["1.1"]),
    )
    await server.start()
    port = server._listeners[0].server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        await writer.drain()
        await asyncio.wait_for(reader.readuntil(b"first"), 2)
        release.set()
        assert b"last" in await asyncio.wait_for(reader.read(), 2)
    finally:
        release.set()
        writer.close()
        await writer.wait_closed()
        await server.close()
