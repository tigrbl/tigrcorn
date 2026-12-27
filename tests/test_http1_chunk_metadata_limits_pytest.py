from __future__ import annotations

import asyncio

import pytest

from tigrcorn.errors import ProtocolError
from tigrcorn.protocols.http1.parser import read_http11_request
from tigrcorn_asgi.receive import HTTPStreamingRequestReceive
from tigrcorn_transports.tcp.reader import PrebufferedReader


def _reader(payload: bytes) -> PrebufferedReader:
    reader = asyncio.StreamReader()
    reader.feed_data(payload)
    reader.feed_eof()
    return PrebufferedReader(reader)


@pytest.mark.asyncio
async def test_streaming_chunk_size_line_is_bounded() -> None:
    receive = HTTPStreamingRequestReceive(
        reader=_reader(b'1;' + (b'x' * 32)),
        content_length=None,
        chunked=True,
        max_body_size=1024,
        max_header_size=16,
    )

    with pytest.raises(ProtocolError, match='chunk size line exceeds configured max_header_size'):
        await receive()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('payload', 'max_header_size', 'max_trailer_fields', 'message'),
    [
        (
            b'0\r\nX-One: 1234\r\nX-Two: 5678\r\n\r\n',
            20,
            256,
            'chunk trailers exceed configured max_header_size',
        ),
        (
            b'0\r\nX-One: 1\r\nX-Two: 2\r\n\r\n',
            64,
            1,
            'too many chunk trailer fields',
        ),
    ],
)
async def test_streaming_trailer_collection_is_bounded(
    payload: bytes,
    max_header_size: int,
    max_trailer_fields: int,
    message: str,
) -> None:
    receive = HTTPStreamingRequestReceive(
        reader=_reader(payload),
        content_length=None,
        chunked=True,
        max_body_size=1024,
        max_header_size=max_header_size,
        max_trailer_fields=max_trailer_fields,
    )

    with pytest.raises(ProtocolError, match=message):
        await receive()


@pytest.mark.asyncio
async def test_streaming_chunk_extensions_and_trailers_remain_supported() -> None:
    receive = HTTPStreamingRequestReceive(
        reader=_reader(b'1;kind=test\r\na\r\n0\r\nX-Check: yes\r\n\r\n'),
        content_length=None,
        chunked=True,
        max_body_size=1024,
        max_header_size=64,
    )

    assert await receive() == {'type': 'http.request', 'body': b'a', 'more_body': True}
    assert await receive() == {'type': 'http.request', 'body': b'', 'more_body': False}
    assert await receive() == {
        'type': 'http.request.trailers',
        'trailers': [(b'x-check', b'yes')],
    }


@pytest.mark.asyncio
async def test_buffered_parser_chunk_metadata_is_bounded() -> None:
    payload = (
        b'POST / HTTP/1.1\r\nHost: example\r\nTransfer-Encoding: chunked\r\n\r\n'
        + b'1;'
        + (b'x' * 128)
    )

    with pytest.raises(ProtocolError, match='chunk size line exceeds configured max_header_size'):
        await read_http11_request(_reader(payload), max_header_size=96)


@pytest.mark.asyncio
async def test_buffered_parser_preserves_valid_chunked_body() -> None:
    payload = (
        b'POST / HTTP/1.1\r\nHost: example\r\nTransfer-Encoding: chunked\r\n\r\n'
        b'1;kind=test\r\na\r\n0\r\nX-Check: yes\r\n\r\n'
    )

    request = await read_http11_request(_reader(payload), max_header_size=96)

    assert request is not None
    assert request.body == b'a'
