"""Pytest mirror of test_response_pipeline_streaming_checkpoint.py."""

from __future__ import annotations

import asyncio
import socket
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from tigrcorn.asgi.send import HTTPResponseCollector, FileBodySegment, materialize_response_body_segments
from tigrcorn.constants import H2_PREFACE
from tigrcorn.http.entity import plan_file_backed_response_entity_semantics
from tigrcorn.http.etag import generate_entity_tag
from tigrcorn.protocols.http2.codec import FrameWriter, serialize_settings
from tigrcorn.protocols.http2.hpack import encode_header_block
from tigrcorn.protocols.http3 import HTTP3ConnectionCore
from tigrcorn.transports.quic import QuicConnection
from tigrcorn.utils.headers import get_header

from tests.test_entity_semantics_checkpoint import (
    _read_h2_response,
    _read_http1_response,
    _start_server,
)
from tests.test_static_pr_pytest import (
    _read_h3_response_with_client_progress,
)


class TestResponsePipelineStreamingUnit:
    @pytest.mark.asyncio
    async def test_response_collector_spools_large_body_and_preserves_entity_metadata(self):
        collector = HTTPResponseCollector(spool_threshold=32)
        await collector({'type': 'http.response.start', 'status': 200, 'headers': [(b'content-type', b'text/plain')]})
        await collector({'type': 'http.response.body', 'body': b'a' * 20, 'more_body': True})
        await collector({'type': 'http.response.body', 'body': b'b' * 40, 'more_body': False})
        collector.finalize()

        assert collector.has_spooled_body()
        assert collector.body_length == 60
        segments = collector.spooled_body_segments()
        assert len(segments) == 1
        assert isinstance(segments[0], FileBodySegment)
        assert segments[0].count == 60
        assert await materialize_response_body_segments(segments) == b'a' * 20 + b'b' * 40
        assert collector.generated_entity_tag().startswith(b'"')
        collector.cleanup()


class TestFileBackedEntityPlanning:
    def test_file_backed_planning_supports_ranges_conditionals_and_materialization_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = (b'0123456789' * 1024)
            path = Path(tmp) / 'blob.bin'
            path.write_bytes(payload)
            etag = generate_entity_tag(payload)
            headers = [(b'content-type', b'application/octet-stream')]

            ranged = plan_file_backed_response_entity_semantics(
                method='GET',
                request_headers=[(b'range', b'bytes=128-255')],
                response_headers=headers,
                status=200,
                body_path=str(path),
                body_length=len(payload),
                generated_etag=etag,
            )
            assert ranged.use_body_segments
            assert ranged.status == 206
            assert (
                get_header(ranged.headers, b'content-range')
                == f'bytes 128-255/{len(payload)}'.encode('ascii')
            )

            not_modified = plan_file_backed_response_entity_semantics(
                method='GET',
                request_headers=[(b'if-none-match', etag)],
                response_headers=headers,
                status=200,
                body_path=str(path),
                body_length=len(payload),
                generated_etag=etag,
            )
            assert not not_modified.use_body_segments
            assert not_modified.status == 304
            assert not_modified.body == b''

            coded = plan_file_backed_response_entity_semantics(
                method='GET',
                request_headers=[(b'accept-encoding', b'gzip')],
                response_headers=headers,
                status=200,
                body_path=str(path),
                body_length=len(payload),
                generated_etag=etag,
            )
            assert coded.requires_materialization


class TestResponsePipelineStreamingIntegration:
    PAYLOAD = (b'streaming-response-payload-' * 2048)

    async def _streaming_app(self, scope, receive, send):
        assert "tigr.http.response.buffer" in scope["extensions"]
        await receive()
        await send({'type': 'http.response.start', 'status': 200, 'tigr.http.response.buffer': True, 'headers': [(b'content-type', b'application/octet-stream')]})
        chunk_size = 16384
        for offset in range(0, len(self.PAYLOAD), chunk_size):
            chunk = self.PAYLOAD[offset : offset + chunk_size]
            await send({'type': 'http.response.body', 'body': chunk, 'more_body': offset + chunk_size < len(self.PAYLOAD)})

    async def _assert_streamed_without_materialization(self, *, http_versions: list[str], transport: str = 'tcp') -> tuple[object, int]:
        spool_calls: list[bool] = []
        original_ensure_spool_file = HTTPResponseCollector._ensure_spool_file

        def wrapped_ensure_spool_file(self):
            spool_calls.append(True)
            return original_ensure_spool_file(self)

        async def fail_materialize(self):  # pragma: no cover - exercised only on regression
            raise AssertionError('generic streamed response should not be materialized')

        with (
            patch('tigrcorn.asgi.send.DEFAULT_RESPONSE_BODY_SPOOL_THRESHOLD', 4096),
            patch.object(HTTPResponseCollector, '_ensure_spool_file', wrapped_ensure_spool_file),
            patch.object(HTTPResponseCollector, 'materialize_body', fail_materialize),
        ):
            server, port = await _start_server(self._streaming_app, http_versions=http_versions, transport=transport)
            try:
                if transport == 'udp':
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.setblocking(False)
                    client = QuicConnection(is_client=True, secret=b'shared', local_cid=b'cli-step5')
                    core = HTTP3ConnectionCore()
                    loop = asyncio.get_running_loop()
                    try:
                        sock.sendto(client.build_initial(), ('127.0.0.1', port))
                        for _ in range(2):
                            data, _addr = await asyncio.wait_for(loop.sock_recvfrom(sock, 65535), 1.0)
                            for event in client.receive_datagram(data):
                                if event.kind == 'stream':
                                    core.receive_stream_data(event.stream_id, event.data, fin=event.fin)
                        # Give the pre-shared-key fixture enough amplification credit
                        # for the response and QUIC packet overhead.
                        request_payload = core.get_request(0).encode_request(
                            [
                                (b':method', b'GET'),
                                (b':scheme', b'https'),
                                (b':path', b'/'),
                                (b':authority', b'localhost'),
                            ],
                            body=b'x' * 32_768,
                        )
                        target = ('127.0.0.1', port)
                        for packet in client.send_stream_data_packets(0, request_payload, fin=True):
                            sock.sendto(packet, target)
                        response_headers, body = await _read_h3_response_with_client_progress(sock, core, client, target)
                    finally:
                        sock.close()
                elif http_versions == ['2']:
                    reader, writer = await asyncio.open_connection('127.0.0.1', port)
                    try:
                        writer.write(H2_PREFACE)
                        writer.write(serialize_settings({}))
                        frame_writer = FrameWriter()
                        headers = encode_header_block([
                            (b':method', b'GET'),
                            (b':scheme', b'http'),
                            (b':path', b'/'),
                            (b':authority', b'localhost'),
                        ])
                        writer.write(frame_writer.headers(1, headers, end_stream=True))
                        await writer.drain()
                        response_headers, body = await _read_h2_response(reader)
                    finally:
                        writer.close()
                        await writer.wait_closed()
                else:
                    reader, writer = await asyncio.open_connection('127.0.0.1', port)
                    try:
                        writer.write(b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n')
                        await writer.drain()
                        _head, header_map, body = await _read_http1_response(reader)
                        response_headers = list(header_map.items())
                    finally:
                        writer.close()
                        await writer.wait_closed()

                assert body == self.PAYLOAD
                assert spool_calls
                header_map = dict(response_headers)
                assert header_map[b'content-length'] == str(len(self.PAYLOAD)).encode('ascii')
                assert header_map.get(b'etag') is not None
            finally:
                await server.close()

    @pytest.mark.asyncio
    async def test_http11_buffered_large_response_spools_and_streams_without_materialization(self):
        await self._assert_streamed_without_materialization(http_versions=['1.1'])

    @pytest.mark.asyncio
    async def test_http2_buffered_large_response_spools_and_streams_without_materialization(self):
        await self._assert_streamed_without_materialization(http_versions=['2'])

    @pytest.mark.asyncio
    async def test_http3_buffered_large_response_spools_and_streams_without_materialization(self):
        await self._assert_streamed_without_materialization(http_versions=['3'], transport='udp')


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [None, 1, "false"])
async def test_response_buffer_rejects_non_booleans(value):
    from tigrcorn_asgi.errors import ASGIProtocolError

    response = HTTPResponseCollector()
    with pytest.raises(ASGIProtocolError, match="must be boolean"):
        await response({"type": "http.response.start", "status": 200,
                        "tigr.http.response.buffer": value})


def test_body_eof_waits_for_response_and_cancelled_watcher_can_retry():
    from tigrcorn_asgi.receive import HTTPRequestReceive, HTTP2QueuedRequestReceive
    from tigrcorn_asgi.send import HTTPResponseCollector

    async def scenario():
        for receive in (HTTPRequestReceive(b""), HTTP2QueuedRequestReceive()):
            if hasattr(receive, "finish_body"):
                await receive.finish_body()
            send = receive.response = HTTPResponseCollector()
            assert not (await receive())["more_body"]
            first = asyncio.create_task(receive())
            await asyncio.sleep(0)
            assert not first.done()
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            watcher = asyncio.create_task(receive())
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body", "body": b"x", "more_body": True})
            await asyncio.sleep(0)
            assert not watcher.done()
            await send({"type": "http.response.body", "body": b""})
            assert (await asyncio.wait_for(watcher, 1))["type"] == "http.disconnect"

    asyncio.run(scenario())


def test_single_body_reuse_obeys_limit_and_explicit_buffer_policy():
    from tigrcorn_asgi.send import HTTPResponseCollector

    async def collect(limit, explicit):
        output = HTTPResponseCollector(spool_threshold=4, single_body_limit=limit)
        try:
            await output({"type": "http.response.start", "status": 200,
                          "tigr.http.response.buffer": explicit})
            data = bytes(range(16))
            output.disconnect_waiter = asyncio.Event()
            await output({"type": "http.response.body", "body": data})
            assert output.disconnect_waiter.is_set()
            assert output.has_spooled_body() == (explicit or limit < len(data))
            if not output.has_spooled_body():
                assert output.body_parts[0] is data
            return output.generated_entity_tag()
        finally:
            output.cleanup()

    assert asyncio.run(collect(16, False)) == asyncio.run(collect(15, False))
    assert asyncio.run(collect(16, False)) == asyncio.run(collect(16, True))


def test_http_view_is_owned_until_drain_and_rejects_mutable_aliases():
    from tigrcorn_asgi.send.writer import HTTPResponseWriter
    from tigrcorn_asgi.errors import ASGIProtocolError

    class Writer:
        def __init__(self):
            self.parts = []

        def write(self, data):
            self.parts.append(data)

        async def drain(self):
            pass

    async def run():
        writer = Writer()
        send = HTTPResponseWriter(writer, keep_alive=False, server_header=None, method="GET")
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-length", b"4")]})
        with pytest.raises(ASGIProtocolError):
            await send({"type": "http.response.body", "body": memoryview(bytearray(4)).toreadonly()})
        with memoryview(b"abcd") as view:
            await send({"type": "http.response.body", "body": view})
        assert b"".join(writer.parts).endswith(b"abcd")

    asyncio.run(run())
