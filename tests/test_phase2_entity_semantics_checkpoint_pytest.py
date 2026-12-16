from __future__ import annotations

import asyncio
import socket
import tempfile
from email.utils import formatdate
from pathlib import Path

import pytest

from tigrcorn.config.load import build_config
from tigrcorn.constants import H2_PREFACE
from tigrcorn.http.conditional import apply_conditional_request
from tigrcorn.http.entity import apply_response_entity_semantics
from tigrcorn.http.etag import generate_entity_tag, parse_entity_tag, strong_compare
from tigrcorn.http.range import apply_byte_ranges
from tigrcorn.protocols.http2.codec import (
    FRAME_DATA,
    FRAME_HEADERS,
    FRAME_SETTINGS,
    FrameBuffer,
    FrameWriter,
    decode_settings,
    serialize_settings,
)
from tigrcorn.protocols.http2.hpack import decode_header_block, encode_header_block
from tigrcorn.protocols.http3 import HTTP3ConnectionCore
from tigrcorn.server.runner import TigrCornServer
from tigrcorn.static import StaticFilesApp
from tigrcorn.transports.quic import QuicConnection
from tigrcorn.utils.headers import get_header


async def _start_server(app, *, http_versions: list[str], transport: str = 'tcp', generation='automatic'):
    kwargs = {
        'host': '127.0.0.1',
        'port': 0,
        'lifespan': 'off',
        'http_versions': http_versions,
        'config': {'http': {'etag_generation': generation}},
    }
    if transport == 'udp':
        kwargs.update({'transport': 'udp', 'protocols': ['http3'], 'quic_secret': b'shared'})
    config = build_config(**kwargs)
    server = TigrCornServer(app, config)
    await server.start()
    if transport == 'udp':
        port = server._listeners[0].transport.get_extra_info('sockname')[1]
    else:
        port = server._listeners[0].server.sockets[0].getsockname()[1]
    return server, port


async def _read_http1_response(
    reader: asyncio.StreamReader,
) -> tuple[bytes, dict[bytes, bytes], bytes]:
    head = await reader.readuntil(b'\r\n\r\n')
    headers: dict[bytes, bytes] = {}
    for line in head.split(b'\r\n')[1:]:
        if not line:
            continue
        name, value = line.split(b':', 1)
        headers[name.strip().lower()] = value.strip()
    length = int(headers.get(b'content-length', b'0'))
    body = await reader.readexactly(length) if length else b''
    return head, headers, body


async def _read_h2_response(
    reader: asyncio.StreamReader,
) -> tuple[list[tuple[bytes, bytes]], bytes]:
    buf = FrameBuffer()
    headers: list[tuple[bytes, bytes]] = []
    body = bytearray()
    ended = False
    while not ended:
        data = await asyncio.wait_for(reader.read(65535), 2.0)
        assert data
        buf.feed(data)
        for frame in buf.pop_all():
            if frame.frame_type == FRAME_SETTINGS and frame.payload:
                decode_settings(frame.payload)
            elif frame.frame_type == FRAME_HEADERS:
                headers.extend(decode_header_block(frame.payload))
                if frame.flags & 0x1:
                    ended = True
            elif frame.frame_type == FRAME_DATA:
                body.extend(frame.payload)
                if frame.flags & 0x1:
                    ended = True
        if headers and ended:
            break
    return headers, bytes(body)


async def _read_h3_response(
    sock: socket.socket,
    core: HTTP3ConnectionCore,
    client: QuicConnection,
) -> tuple[list[tuple[bytes, bytes]], bytes]:
    loop = asyncio.get_running_loop()
    response_state = None
    while response_state is None or not response_state.ended:
        data, _addr = await asyncio.wait_for(loop.sock_recvfrom(sock, 65535), 1.0)
        for event in client.receive_datagram(data):
            if event.kind == 'stream' and event.stream_id == 0:
                response_state = core.receive_stream_data(
                    event.stream_id, event.data, fin=event.fin
                )
    assert response_state is not None
    return response_state.headers, response_state.body


def test_generated_etag_parses_and_strong_matches():
    tag = generate_entity_tag(b'hello world')
    parsed = parse_entity_tag(tag)
    assert parsed is not None
    assert strong_compare(parsed, parse_entity_tag(tag))


def test_conditional_engine_supports_if_none_match_if_match_and_dates():
    etag = generate_entity_tag(b'payload')
    last_modified = formatdate(1_700_000_000, usegmt=True).encode('ascii')

    not_modified = apply_conditional_request(
        method='GET',
        request_headers=[(b'if-none-match', etag)],
        response_headers=[(b'etag', etag), (b'last-modified', last_modified)],
        body=b'payload',
        status=200,
    )
    assert not_modified.status == 304
    assert not_modified.body == b''

    precondition_failed = apply_conditional_request(
        method='PUT',
        request_headers=[(b'if-match', b'"other"')],
        response_headers=[(b'etag', etag), (b'last-modified', last_modified)],
        body=b'payload',
        status=200,
    )
    assert precondition_failed.status == 412

    ims = apply_conditional_request(
        method='GET',
        request_headers=[(b'if-modified-since', last_modified)],
        response_headers=[(b'last-modified', last_modified)],
        body=b'payload',
        status=200,
    )
    assert ims.status == 304

    ius = apply_conditional_request(
        method='GET',
        request_headers=[
            (
                b'if-unmodified-since',
                formatdate(1_699_999_000, usegmt=True).encode('ascii'),
            )
        ],
        response_headers=[(b'last-modified', last_modified)],
        body=b'payload',
        status=200,
    )
    assert ius.status == 412


def test_range_engine_supports_single_multi_and_unsatisfied_ranges():
    body = b'hello world'
    headers = [(b'content-type', b'text/plain')]

    single = apply_byte_ranges(
        method='GET',
        request_headers=[(b'range', b'bytes=0-4')],
        response_headers=headers,
        body=body,
        status=200,
    )
    assert single.status == 206
    assert single.body == b'hello'
    assert get_header(single.headers, b'content-range') == b'bytes 0-4/11'

    multi = apply_byte_ranges(
        method='GET',
        request_headers=[(b'range', b'bytes=0-1,6-10')],
        response_headers=headers,
        body=body,
        status=200,
    )
    assert multi.status == 206
    assert b'multipart/byteranges' in (get_header(multi.headers, b'content-type') or b'')
    assert b'Content-Range: bytes 0-1/11' in multi.body
    assert b'Content-Range: bytes 6-10/11' in multi.body

    unsatisfied = apply_byte_ranges(
        method='GET',
        request_headers=[(b'range', b'bytes=40-50')],
        response_headers=headers,
        body=body,
        status=200,
    )
    assert unsatisfied.status == 416
    assert get_header(unsatisfied.headers, b'content-range') == b'bytes */11'


def test_entity_semantics_head_and_range_interactions():
    head = apply_response_entity_semantics(
        method='HEAD',
        request_headers=[],
        response_headers=[(b'content-type', b'text/plain')],
        body=b'hello',
        status=200,
        apply_content_coding=False,
    )
    assert head.body == b''
    assert get_header(head.headers, b'content-length') == b'5'
    assert get_header(head.headers, b'etag') is not None

    partial = apply_response_entity_semantics(
        method='GET',
        request_headers=[(b'range', b'bytes=0-4'), (b'accept-encoding', b'gzip')],
        response_headers=[(b'content-type', b'text/plain')],
        body=b'hello world',
        status=200,
        apply_content_coding=True,
    )
    assert partial.status == 206
    assert partial.body == b'hello'
    assert get_header(partial.headers, b'content-encoding') is None


@pytest.mark.asyncio
async def test_static_files_app_supports_etag_conditionals_and_ranges():
    async def receive() -> dict:
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'hello.txt').write_text('hello world', encoding='utf-8')
        app = StaticFilesApp(root)

        await app(
            {
                'type': 'http',
                'method': 'GET',
                'path': '/hello.txt',
                'headers': [(b'range', b'bytes=0-4')],
            },
            receive,
            send,
        )
        assert sent[0]['status'] == 206
        headers = dict(sent[0]['headers'])
        assert headers[b'content-range'] == b'bytes 0-4/11'
        assert sent[1]['body'] == b'hello'
        etag = headers[b'etag']

        sent.clear()
        await app(
            {
                'type': 'http',
                'method': 'GET',
                'path': '/hello.txt',
                'headers': [(b'if-none-match', etag)],
            },
            receive,
            send,
        )
        assert sent[0]['status'] == 304
        assert sent[1]['body'] == b''


@pytest.mark.asyncio
async def test_http11_generates_etag_and_honors_if_none_match():
    async def app(scope, receive, send):
        await receive()
        await send(
            {
                'type': 'http.response.start',
                'status': 200,
                'headers': [(b'content-type', b'text/plain')],
            }
        )
        await send({'type': 'http.response.body', 'body': b'entity-body', 'more_body': False})

    server, port = await _start_server(app, http_versions=['1.1'])
    try:
        reader, writer = await asyncio.open_connection('127.0.0.1', port)
        writer.write(b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n')
        await writer.drain()
        _head, headers, body = await _read_http1_response(reader)
        assert body == b'entity-body'
        etag = headers[b'etag']
        writer.close()
        await writer.wait_closed()

        reader, writer = await asyncio.open_connection('127.0.0.1', port)
        writer.write(b'GET / HTTP/1.1\r\nHost: localhost\r\nIf-None-Match: ' + etag + b'\r\n\r\n')
        await writer.drain()
        _head, headers, body = await _read_http1_response(reader)
        assert headers.get(b'content-length', b'0') == b'0'
        assert body == b''
        writer.close()
        await writer.wait_closed()
    finally:
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("generation", ["automatic", "provided"])
async def test_http2_head_preserves_content_length_and_suppresses_body(generation):
    async def app(scope, receive, send):
        await receive()
        await send(
            {
                'type': 'http.response.start',
                'status': 200,
                'headers': [(b'content-type', b'text/plain')],
            }
        )
        await send({'type': 'http.response.body', 'body': b'hello', 'more_body': False})

    server, port = await _start_server(app, http_versions=['2'], generation=generation)
    try:
        reader, writer = await asyncio.open_connection('127.0.0.1', port)
        writer.write(H2_PREFACE)
        writer.write(serialize_settings({}))
        headers = encode_header_block(
            [
                (b':method', b'HEAD'),
                (b':scheme', b'http'),
                (b':path', b'/'),
                (b':authority', b'localhost'),
            ]
        )
        frame_writer = FrameWriter()
        writer.write(frame_writer.headers(1, headers, end_stream=True))
        await writer.drain()
        response_headers, body = await _read_h2_response(reader)
        assert (b'content-length', b'5') in response_headers
        assert body == b''
        assert (b'etag' in dict(response_headers)) == (generation == 'automatic')
        writer.close()
        await writer.wait_closed()
    finally:
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("generation", ["automatic", "provided"])
@pytest.mark.parametrize("static", [True, False])
async def test_http3_range_request_returns_partial_response(generation, static):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'hello.txt').write_text('hello world', encoding='utf-8')
        if static:
            app = StaticFilesApp(root)
        else:
            async def app(scope, receive, send):
                await receive()
                await send({"type": "http.response.start", "status": 200})
                await send({"type": "http.response.body", "body": b"hello world"})
        server, port = await _start_server(app, http_versions=['3'], transport='udp', generation=generation)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        client = QuicConnection(is_client=True, secret=b'shared', local_cid=b'cli-range')
        core = HTTP3ConnectionCore()
        loop = asyncio.get_running_loop()
        try:
            sock.sendto(client.build_initial(), ('127.0.0.1', port))
            for _ in range(2):
                data, _addr = await asyncio.wait_for(loop.sock_recvfrom(sock, 65535), 1.0)
                for event in client.receive_datagram(data):
                    if event.kind == 'stream':
                        core.receive_stream_data(event.stream_id, event.data, fin=event.fin)

            request_payload = core.get_request(0).encode_request(
                [
                    (b':method', b'GET'),
                    (b':scheme', b'https'),
                    (b':path', b'/hello.txt'),
                    (b':authority', b'localhost'),
                    (b'range', b'bytes=6-10'),
                ]
            )
            sock.sendto(client.send_stream_data(0, request_payload, fin=True), ('127.0.0.1', port))
            response_headers, body = await _read_h3_response(sock, core, client)
            assert (b"etag" in dict(response_headers)) == (static or generation == "automatic")
            assert (b':status', b'206') in response_headers
            assert (b'content-range', b'bytes 6-10/11') in response_headers
            assert body == b'world'
        finally:
            sock.close()
            await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("supplied", [True, False])
@pytest.mark.parametrize("size", [65536, 1048577])
async def test_http11_provided_etag(supplied, size):
    data = b"x" * size
    headers = [(b"etag", b'"version"')] if supplied else []

    async def app(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": data})

    server, port = await _start_server(app, http_versions=["1.1"], generation="provided")
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n')
        await writer.drain()
        _, fields, body = await _read_http1_response(reader)
        assert body == data
        assert fields.get(b"etag") == (b'"version"' if supplied else None)
        if supplied:
            writer.write(b'GET / HTTP/1.1\r\nHost: localhost\r\nIf-None-Match: "version"\r\n\r\n')
            await writer.drain()
            head = await reader.readuntil(b"\r\n\r\n")
            assert head.startswith(b"HTTP/1.1 304")
        writer.close()
        await writer.wait_closed()
    finally:
        await server.close()
