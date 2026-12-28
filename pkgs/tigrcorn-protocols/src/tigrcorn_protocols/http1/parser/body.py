from __future__ import annotations

import asyncio

from tigrcorn_core.constants import DEFAULT_MAX_HEADER_SIZE
from tigrcorn_core.errors import ProtocolError, RequestBodyTooLarge
from tigrcorn_core.types import StreamReaderLike

from .validation import _validate_header_name, _validate_header_value


DEFAULT_MAX_TRAILER_FIELDS = 256


async def _read_line_fallback(reader: StreamReaderLike, *, limit: int) -> bytes:
    line = bytearray()
    while len(line) <= limit:
        line.extend(await _readexactly(reader, 1))
        if line.endswith(b'\r\n'):
            return bytes(line)
    raise asyncio.LimitOverrunError(
        'HTTP/1.1 chunk metadata line exceeds configured max_header_size',
        consumed=len(line),
    )


async def _read_line(
    reader: StreamReaderLike,
    *,
    limit: int,
    description: str,
) -> bytes:
    try:
        limited_readuntil = getattr(reader, 'readuntil_limited', None)
        if callable(limited_readuntil):
            line = await limited_readuntil(b'\r\n', limit=limit)
        else:
            line = await _read_line_fallback(reader, limit=limit)
    except asyncio.IncompleteReadError as exc:
        raise ProtocolError('unexpected EOF while reading HTTP/1.1 body') from exc
    except asyncio.LimitOverrunError as exc:
        raise ProtocolError(f'{description} exceeds configured max_header_size') from exc
    if len(line) > limit:
        raise ProtocolError(f'{description} exceeds configured max_header_size')
    return line


async def _readexactly(reader: StreamReaderLike, amount: int) -> bytes:
    try:
        return await reader.readexactly(amount)
    except asyncio.IncompleteReadError as exc:
        raise ProtocolError('unexpected EOF while reading HTTP/1.1 body') from exc


async def _read_request_head_until_terminator(
    reader: StreamReaderLike,
    *,
    limit: int,
    buffer_size: int,
) -> bytes:
    limited_readuntil = getattr(reader, 'readuntil_limited', None)
    if callable(limited_readuntil):
        try:
            return await limited_readuntil(b"\r\n\r\n", limit=limit, read_chunk_size=buffer_size)
        except TypeError:
            return await limited_readuntil(b"\r\n\r\n", limit=limit)
    head = await reader.readuntil(b"\r\n\r\n")
    if len(head) > limit:
        raise asyncio.LimitOverrunError('request head exceeds configured HTTP/1.1 request-head limit', consumed=len(head))
    return head


async def _consume_chunked_trailers(
    reader: StreamReaderLike,
    *,
    max_header_size: int,
    max_trailer_fields: int,
) -> None:
    trailer_size = 0
    trailer_count = 0
    while True:
        trailer = await _read_line(
            reader,
            limit=max_header_size,
            description='chunk trailer line',
        )
        if trailer == b"\r\n":
            return
        trailer_size += len(trailer)
        if trailer_size > max_header_size:
            raise ProtocolError('chunk trailers exceed configured max_header_size')
        if trailer_count >= max_trailer_fields:
            raise ProtocolError('too many chunk trailer fields')
        if trailer[:1] in {b' ', b'\t'}:
            raise ProtocolError('obsolete line folding is not supported')
        if b':' not in trailer[:-2]:
            raise ProtocolError('malformed chunk trailer line')
        name, value = trailer[:-2].split(b':', 1)
        _validate_header_name(name.strip().lower())
        _validate_header_value(value.strip())
        trailer_count += 1


async def _read_chunked_body(
    reader: StreamReaderLike,
    *,
    max_body_size: int,
    max_header_size: int = DEFAULT_MAX_HEADER_SIZE,
    max_trailer_fields: int = DEFAULT_MAX_TRAILER_FIELDS,
) -> bytes:
    parts: list[bytes] = []
    total = 0
    while True:
        line = await _read_line(
            reader,
            limit=max_header_size,
            description='chunk size line',
        )
        size_token = line[:-2].split(b';', 1)[0].strip()
        try:
            size = int(size_token, 16)
        except ValueError as exc:
            raise ProtocolError('invalid chunk size') from exc
        if size < 0:
            raise ProtocolError('invalid chunk size')
        if size == 0:
            await _consume_chunked_trailers(
                reader,
                max_header_size=max_header_size,
                max_trailer_fields=max_trailer_fields,
            )
            return b''.join(parts)
        chunk = await _readexactly(reader, size)
        terminator = await _readexactly(reader, 2)
        if terminator != b"\r\n":
            raise ProtocolError('invalid chunk terminator')
        total += size
        if total > max_body_size:
            raise RequestBodyTooLarge('request body exceeds configured max_body_size')
        parts.append(chunk)
