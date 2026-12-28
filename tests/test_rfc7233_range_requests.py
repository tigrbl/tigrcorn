from __future__ import annotations

from email.utils import formatdate
from pathlib import Path
import tempfile

from tigrcorn.asgi.send import FileBodySegment
from tigrcorn.http.range import (
    ByteRange,
    apply_byte_ranges,
    build_file_range_segments,
    plan_file_byte_ranges,
)
from tigrcorn.static import StaticFilesApp
from tigrcorn.utils.headers import get_header


def test_rfc7233_byte_range_engine_supports_single_multi_and_unsatisfied_ranges() -> None:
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


def test_rfc7233_byte_range_engine_supports_suffix_and_open_ended_ranges() -> None:
    body = b'hello world'
    headers = [(b'content-type', b'text/plain')]

    suffix = apply_byte_ranges(
        method='GET',
        request_headers=[(b'range', b'bytes=-5')],
        response_headers=headers,
        body=body,
        status=200,
    )
    assert suffix.status == 206
    assert suffix.body == b'world'
    assert get_header(suffix.headers, b'content-range') == b'bytes 6-10/11'

    open_ended = apply_byte_ranges(
        method='GET',
        request_headers=[(b'range', b'bytes=6-')],
        response_headers=headers,
        body=body,
        status=200,
    )
    assert open_ended.status == 206
    assert open_ended.body == b'world'
    assert get_header(open_ended.headers, b'content-range') == b'bytes 6-10/11'


def test_rfc7233_file_range_plan_coalesces_overlaps_before_segmenting() -> None:
    plan = plan_file_byte_ranges(
        method='GET',
        request_headers=[(b'range', b'bytes=0-9,5-14')],
        response_headers=[(b'content-type', b'text/plain')],
        resource_length=100,
        status=200,
    )

    assert plan.status == 206
    assert plan.parts == (ByteRange(0, 14),)
    segments = build_file_range_segments(path='payload.bin', plan=plan, total_length=100)
    assert segments == (FileBodySegment('payload.bin', 0, 15),)


def test_rfc7233_file_range_plan_bounds_parts_and_overlap_amplification() -> None:
    accepted_header = b'bytes=' + b','.join(
        f'{index * 2}-{index * 2}'.encode('ascii') for index in range(16)
    )
    accepted = plan_file_byte_ranges(
        method='GET',
        request_headers=[(b'range', accepted_header)],
        response_headers=[(b'content-type', b'text/plain')],
        resource_length=64,
        status=200,
    )

    assert accepted.status == 206
    assert len(accepted.parts) == 16

    over_limit_header = accepted_header + b',32-32'
    repeated_header = b'bytes=0-63,0-63,0-63'
    for rejected_header in (over_limit_header, repeated_header):
        ignored = plan_file_byte_ranges(
            method='GET',
            request_headers=[(b'range', rejected_header)],
            response_headers=[(b'content-type', b'text/plain')],
            resource_length=64,
            status=200,
        )
        segments = build_file_range_segments(path='payload.bin', plan=ignored, total_length=64)

        assert ignored.status == 200
        assert ignored.applied is False
        assert segments == (FileBodySegment('payload.bin', 0, 64),)


def test_rfc7233_if_range_honors_matching_etag_and_rejects_stale_date() -> None:
    body = b'hello world'
    headers = [
        (b'content-type', b'text/plain'),
        (b'etag', b'"tag-1"'),
        (b'last-modified', formatdate(1_700_000_000, usegmt=True).encode('ascii')),
    ]
    accepted = apply_byte_ranges(
        method='GET',
        request_headers=[(b'range', b'bytes=0-4'), (b'if-range', b'"tag-1"')],
        response_headers=headers,
        body=body,
        status=200,
    )
    assert accepted.status == 206
    rejected = apply_byte_ranges(
        method='GET',
        request_headers=[(b'range', b'bytes=0-4'), (b'if-range', formatdate(1_699_999_000, usegmt=True).encode('ascii'))],
        response_headers=headers,
        body=body,
        status=200,
    )
    assert rejected.status == 200
    assert rejected.body == body


async def _receive() -> dict:
    return {'type': 'http.request', 'body': b'', 'more_body': False}


def test_rfc7233_static_files_support_range_paths() -> None:
    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)

    async def run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'hello.txt').write_text('hello world', encoding='utf-8')
            app = StaticFilesApp(root)
            await app({'type': 'http', 'method': 'GET', 'path': '/hello.txt', 'headers': [(b'range', b'bytes=0-4')]}, _receive, send)
            assert sent[0]['status'] == 206
            headers = dict(sent[0]['headers'])
            assert headers[b'content-range'] == b'bytes 0-4/11'
            assert sent[1]['body'] == b'hello'

    import asyncio
    asyncio.run(run())
