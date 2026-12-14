from __future__ import annotations

import asyncio
import contextlib


from tigrcorn.constants import H2_PREFACE
from tigrcorn.protocols.http2.codec import (
    FRAME_DATA,
    FRAME_HEADERS,
    FRAME_SETTINGS,
    FrameBuffer,
    FrameWriter,
    decode_settings,
    serialize_frame,
    serialize_settings,
)
from tigrcorn.protocols.http2.hpack import decode_header_block, encode_header_block


from tests.support.tls_identity_interop import (
    _client_context,
    _start_tls_server,
)

def test_https_http11_over_package_owned_tls_negotiates_http11() -> None:
    async def scenario() -> None:
        seen: dict[str, object] = {}

        async def app(scope, receive, send):
            seen['scope'] = scope
            event = await receive()
            await send({'type': 'http.response.start', 'status': 200, 'headers': [(b'content-type', b'text/plain')]})
            await send({'type': 'http.response.body', 'body': event['body'], 'more_body': False})

        server, port = await _start_tls_server(app, http_versions=['1.1'])
        try:
            reader, writer = await asyncio.open_connection(
                '127.0.0.1',
                port,
                ssl=_client_context(alpn=['http/1.1']),
                server_hostname='localhost',
            )
            writer.write(b'POST /tls HTTP/1.1\r\nHost: localhost\r\nContent-Length: 5\r\n\r\nhello')
            await writer.drain()
            data = await reader.read(65535)
            assert b'200 OK' in data
            tls_ext = seen['scope']['extensions']['tls']
            assert tls_ext['selected_alpn_protocol'] == 'http/1.1'
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        finally:
            await server.close()

    asyncio.run(scenario())


def test_http2_tls_posture_negotiates_h2_and_response_body() -> None:
    async def scenario() -> None:
        seen: dict[str, object] = {}

        async def app(scope, receive, send):
            seen['scope'] = scope
            event = await receive()
            await send({'type': 'http.response.start', 'status': 200, 'headers': [(b'content-type', b'text/plain')]})
            await send({'type': 'http.response.body', 'body': event['body'], 'more_body': False})

        server, port = await _start_tls_server(app, http_versions=['2'])
        try:
            reader, writer = await asyncio.open_connection(
                '127.0.0.1',
                port,
                ssl=_client_context(alpn=['h2']),
                server_hostname='localhost',
            )
            writer.write(H2_PREFACE)
            writer.write(serialize_settings({}))
            request_headers = encode_header_block([
                (b':method', b'POST'),
                (b':path', b'/h2-tls'),
                (b':scheme', b'https'),
                (b':authority', b'localhost'),
                (b'content-length', b'5'),
            ])
            frame_writer = FrameWriter()
            writer.write(frame_writer.headers(1, request_headers, end_stream=False))
            writer.write(frame_writer.data(1, b'hello', end_stream=True))
            await writer.drain()

            buf = FrameBuffer()
            response_headers: list[tuple[bytes, bytes]] = []
            body = bytearray()
            ended = False
            while not ended:
                data = await reader.read(65535)
                assert data
                buf.feed(data)
                for frame in buf.pop_all():
                    if frame.frame_type == FRAME_SETTINGS and frame.payload:
                        _ = decode_settings(frame.payload)
                    elif frame.frame_type == FRAME_HEADERS:
                        response_headers.extend(decode_header_block(frame.payload))
                        if frame.flags & 0x1:
                            ended = True
                    elif frame.frame_type == FRAME_DATA:
                        body.extend(frame.payload)
                        writer.write(serialize_frame(8, 0, 0, len(frame.payload).to_bytes(4, 'big')))
                        writer.write(serialize_frame(8, 0, frame.stream_id, len(frame.payload).to_bytes(4, 'big')))
                        await writer.drain()
                        if frame.flags & 0x1:
                            ended = True
            assert (b':status', b'200') in response_headers
            assert bytes(body) == b'hello'
            tls_ext = seen['scope']['extensions']['tls']
            assert tls_ext['selected_alpn_protocol'] == 'h2'
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        finally:
            await server.close()

    asyncio.run(scenario())
