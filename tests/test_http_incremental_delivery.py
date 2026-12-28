"""Gate the producer so collecting the complete response cannot pass."""

import asyncio
import pytest
from tigrcorn.config.load import build_config
from tigrcorn.server.runner import TigrCornServer


class _BlockingReader:
    async def read(self, amount):
        await asyncio.Event().wait()

    async def readexactly(self, amount):
        await asyncio.Event().wait()

    async def readuntil(self, separator):
        await asyncio.Event().wait()


class _TrickleReader:
    async def read(self, amount):
        await asyncio.sleep(0.06)
        return b"x"

    async def readexactly(self, amount):
        await asyncio.sleep(0.06)
        return b"x" * amount

    async def readuntil(self, separator):
        await asyncio.sleep(0.06)
        return separator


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


@pytest.mark.asyncio
@pytest.mark.parametrize("chunked", [True, False])
async def test_input_arrives_before_wire_chunk_is_complete(chunked):
    from tigrcorn_asgi.receive import HTTPStreamingRequestReceive
    r = asyncio.StreamReader()
    r.feed_data(b"8\r\nab" if chunked else b"ab")
    receive = HTTPStreamingRequestReceive(reader=r, content_length=None if chunked else 8,
        chunked=chunked, max_body_size=20, max_chunk_size=3, read_timeout=1.0)
    assert (await asyncio.wait_for(receive(),1))["body"] == b"ab"
    r.feed_data(b"cdefgh\r\n0\r\n\r\n" if chunked else b"cdefgh")
    assert (await receive())["body"] == b"cde"
    assert (await receive())["body"] == b"fgh"
    assert receive.body_complete or not (await receive())["more_body"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method_name", "args"),
    (("_read_line", ("chunk header",)), ("_read_some", (1,)), ("_readexactly", (1,))),
)
async def test_streaming_body_reads_use_configured_timeout(method_name, args):
    from tigrcorn_asgi.receive import HTTPStreamingRequestReceive

    receive = HTTPStreamingRequestReceive(
        reader=_BlockingReader(),
        content_length=1,
        chunked=False,
        max_body_size=20,
        read_timeout=0.01,
    )

    with pytest.raises(asyncio.TimeoutError):
        await getattr(receive, method_name)(*args)


@pytest.mark.asyncio
async def test_streaming_body_timeout_is_one_absolute_budget():
    from tigrcorn_asgi.receive import HTTPStreamingRequestReceive

    receive = HTTPStreamingRequestReceive(
        reader=_TrickleReader(),
        content_length=2,
        chunked=False,
        max_body_size=20,
        max_chunk_size=1,
        read_timeout=0.1,
    )

    assert (await receive())["body"] == b"x"
    with pytest.raises(asyncio.TimeoutError):
        await receive()


@pytest.mark.asyncio
async def test_declared_length_is_checked_before_emitting_an_overrun():
    from tigrcorn_asgi.errors import ASGIProtocolError
    from tigrcorn_asgi.send import HTTPResponseWriter
    writer = HTTPResponseWriter(None, method="GET", keep_alive=True, server_header=None)
    await writer(dict(type="http.response.start",status=200,headers=[(b"content-length",b"1")]))
    with pytest.raises(ASGIProtocolError):
        await writer(dict(type="http.response.body",body=b"abc",more_body=True))


@pytest.mark.asyncio
async def test_incomplete_http1_body_returns_408_and_closes():
    async def app(scope, receive, send):
        await receive()

    config = build_config(host="127.0.0.1", port=0, lifespan="off", http_versions=["1.1"])
    config.http.read_timeout = 0.1
    server = TigrCornServer(app, config)
    await server.start()
    port = server._listeners[0].server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(b"POST / HTTP/1.1\r\nHost: localhost\r\nContent-Length: 1\r\n\r\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 2)
        assert response.startswith(b"HTTP/1.1 408 ")
    finally:
        writer.close()
        await writer.wait_closed()
        await server.close()
