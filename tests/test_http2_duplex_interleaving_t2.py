from __future__ import annotations

import asyncio

from tigrcorn.config.defaults import default_config
from tigrcorn.observability.logging import AccessLogger, configure_logging
from tigrcorn.protocols.http2.codec import (
    FLAG_END_HEADERS,
    FLAG_END_STREAM,
    FRAME_DATA,
    FRAME_HEADERS,
    FRAME_RST_STREAM,
    H2_INTERNAL_ERROR,
    FrameBuffer,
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


def _headers() -> bytes:
    return encode_header_block(
        [
            (b":method", b"POST"),
            (b":path", b"/duplex-t2"),
            (b":scheme", b"http"),
            (b":authority", b"example"),
        ]
    )


def _frames(raw_writes: list[bytes]):
    frames = FrameBuffer()
    for raw in raw_writes:
        frames.feed(raw)
    return list(frames.pop_all())


def test_http2_app_failure_after_partial_live_response_resets_stream():
    async def scenario() -> None:
        response_started = asyncio.Event()

        async def app(scope, receive, send):
            event = await receive()
            assert event["body"] == b"first"
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"partial", "more_body": True})
            response_started.set()
            raise RuntimeError("boom after partial response")

        handler = HTTP2ConnectionHandler(
            app=app,
            config=default_config(),
            access_logger=AccessLogger(configure_logging("warning"), enabled=False),
            reader=_DummyReader(),
            writer=_CapturingWriter(),
            client=None,
            server=None,
            scheme="http",
        )
        handler.state.remote_settings_seen = True
        await handler._handle_headers(HTTP2Frame(frame_type=FRAME_HEADERS, flags=FLAG_END_HEADERS, stream_id=1, payload=_headers()))
        task = handler.stream_tasks[1]
        await asyncio.sleep(0)
        await handler._handle_data(HTTP2Frame(frame_type=FRAME_DATA, flags=0, stream_id=1, payload=b"first"))
        await asyncio.wait_for(response_started.wait(), timeout=1)
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=1)
        if not task.cancelled():
            task.result()

        # A clean END_STREAM would misrepresent a truncated response as complete.
        frames = [frame for frame in _frames(handler.writer.writes) if frame.stream_id == 1]
        assert [frame.frame_type for frame in frames] == [FRAME_HEADERS, FRAME_DATA, FRAME_RST_STREAM]
        assert frames[1].payload == b"partial"
        assert not any(frame.flags & FLAG_END_STREAM for frame in frames[:2])
        assert frames[2].payload == H2_INTERNAL_ERROR.to_bytes(4, "big")
        assert handler.streams.is_closed(1)
        assert 1 not in handler.stream_tasks
        assert 1 not in handler.stream_work_leases

    asyncio.run(scenario())
