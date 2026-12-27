from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from tigrcorn.config.defaults import default_config
from tigrcorn.observability.logging import AccessLogger, configure_logging
from tigrcorn.protocols.http2.codec import (
    FLAG_END_HEADERS,
    FLAG_END_STREAM,
    FRAME_DATA,
    FRAME_CONTINUATION,
    FRAME_HEADERS,
    FRAME_RST_STREAM,
    FrameBuffer,
    H2_PROTOCOL_ERROR,
    HTTP2Frame,
)
from tigrcorn.protocols.http2.handler import HTTP2ConnectionHandler
from tigrcorn.protocols.http2.hpack import encode_header_block


class _DummyReader:
    async def readexactly(self, n: int) -> bytes:
        raise EOFError


class _CapturingWriter:
    def __init__(self) -> None:
        self.writes: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def drain(self) -> None:
        return None

    def is_closing(self) -> bool:
        return False


def _headers(*, content_length: int | None = None) -> bytes:
    headers = [
        (b":method", b"POST"),
        (b":path", b"/upload"),
        (b":scheme", b"http"),
        (b":authority", b"example"),
    ]
    if content_length is not None:
        headers.append((b"content-length", str(content_length).encode("ascii")))
    return encode_header_block(headers)


def _handler(app) -> HTTP2ConnectionHandler:
    return HTTP2ConnectionHandler(
        app=app,
        config=default_config(),
        access_logger=AccessLogger(configure_logging("warning"), enabled=False),
        reader=_DummyReader(),
        writer=_CapturingWriter(),
        client=None,
        server=None,
        scheme="http",
    )


def test_http2_end_stream_data_chunk_is_delivered_as_terminal_body_event():
    async def scenario() -> None:
        received: list[dict] = []
        body = b"terminal"

        async def app(scope, receive, send):
            received.append(await receive())
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b"", "more_body": False})

        handler = _handler(app)
        handler.state.remote_settings_seen = True
        await handler._handle_headers(
            HTTP2Frame(
                frame_type=FRAME_HEADERS,
                flags=FLAG_END_HEADERS,
                stream_id=1,
                payload=_headers(content_length=len(body)),
            )
        )
        await asyncio.sleep(0)

        await handler._handle_data(
            HTTP2Frame(frame_type=FRAME_DATA, flags=FLAG_END_STREAM, stream_id=1, payload=body)
        )
        await asyncio.sleep(0.05)

        assert received == [{"type": "http.request", "body": body, "more_body": False}]
        assert handler.streams.is_closed(1)

    asyncio.run(scenario())


def test_http2_short_final_data_resets_stream_without_terminal_body_event():
    async def check(final_payload: bytes) -> None:
        received: list[dict] = []

        async def app(scope, receive, send):
            received.append(await receive())

        handler = _handler(app)
        handler.state.remote_settings_seen = True
        await handler._handle_headers(
            HTTP2Frame(
                frame_type=FRAME_HEADERS,
                flags=FLAG_END_HEADERS,
                stream_id=1,
                payload=_headers(content_length=10),
            )
        )
        await asyncio.sleep(0)
        state = handler.streams.find(1)
        assert state is not None
        request_receive = state.request_receive
        assert request_receive is not None

        await handler._handle_data(
            HTTP2Frame(frame_type=FRAME_DATA, flags=FLAG_END_STREAM, stream_id=1, payload=final_payload)
        )
        await asyncio.sleep(0)

        assert received == []
        assert (await request_receive()) == {"type": "http.disconnect"}
        assert handler.streams.is_closed(1)
        frames = FrameBuffer()
        for raw in handler.writer.writes:
            frames.feed(raw)
        resets = [
            frame for frame in frames.pop_all()
            if frame.frame_type == FRAME_RST_STREAM and frame.stream_id == 1
        ]
        assert [int.from_bytes(frame.payload, "big") for frame in resets] == [H2_PROTOCOL_ERROR]

    async def scenario() -> None:
        await check(b"short")
        await check(b"")

    asyncio.run(scenario())


def test_http2_rst_stream_cancels_incremental_request_body_dispatch_task():
    async def scenario() -> None:
        cancelled = asyncio.Event()

        async def app(scope, receive, send):
            try:
                await receive()
                await receive()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        handler = _handler(app)
        handler.state.remote_settings_seen = True
        await handler._handle_headers(HTTP2Frame(frame_type=FRAME_HEADERS, flags=FLAG_END_HEADERS, stream_id=1, payload=_headers()))
        await asyncio.sleep(0)
        await handler._handle_data(HTTP2Frame(frame_type=FRAME_DATA, flags=0, stream_id=1, payload=b"first"))
        await asyncio.sleep(0)

        await handler._handle_rst_stream(
            HTTP2Frame(frame_type=FRAME_RST_STREAM, flags=0, stream_id=1, payload=(8).to_bytes(4, "big"))
        )
        await asyncio.wait_for(cancelled.wait(), timeout=1)

        assert handler.streams.is_closed(1)
        assert 1 not in handler.stream_tasks

    asyncio.run(scenario())


@pytest.mark.parametrize("length", [1, 2])
@pytest.mark.parametrize("split", [False, True])
def test_http2_trailers_complete_or_reject_body(length, split):
    async def scenario():
        received = []

        async def app(scope, receive, send):
            received.append(await receive())
            received.append(await receive())
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        handler = _handler(app)
        handler.state.remote_settings_seen = True
        await handler._handle_headers(HTTP2Frame(
            frame_type=FRAME_HEADERS, flags=FLAG_END_HEADERS,
            stream_id=1, payload=_headers(content_length=length),
        ))
        await asyncio.sleep(0)
        await handler._handle_data(HTTP2Frame(
            frame_type=FRAME_DATA, flags=0, stream_id=1, payload=b"a",
        ))
        await asyncio.sleep(0)
        trailers = encode_header_block([(b"x-check", b"ok")])
        await handler._handle_headers(HTTP2Frame(
            frame_type=FRAME_HEADERS, flags=FLAG_END_STREAM | (0 if split else FLAG_END_HEADERS),
            stream_id=1, payload=trailers[:1] if split else trailers,
        ))
        if split:
            await handler._handle_continuation(HTTP2Frame(
                frame_type=FRAME_CONTINUATION, flags=FLAG_END_HEADERS,
                stream_id=1, payload=trailers[1:],
            ))
        await asyncio.sleep(0.02)
        terminal = [event for event in received if event.get("more_body") is False]
        assert bool(terminal) == (length == 1)
        assert handler.streams.is_closed(1)
        await handler._shutdown_streams()

    asyncio.run(scenario())


def test_shutdown_releases_pre_dispatch_work():
    async def scenario():
        handler = _handler(None)
        lease = Mock()
        handler.stream_work_leases[1] = lease
        await handler._shutdown_streams()
        lease.release.assert_called_once_with()
        assert not handler.stream_work_leases

    asyncio.run(scenario())
