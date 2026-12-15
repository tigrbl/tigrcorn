import asyncio, sys, statistics, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from test_http2_request_streaming import (
    _handler,
    _headers,
    HTTP2Frame,
    FRAME_HEADERS,
    FLAG_END_HEADERS,
)


async def run():
    times = []
    seen = []

    async def app(scope, receive, send):
        await send(dict(type="http.response.start", status=200, headers=[]))
        for i in range(8):
            await send(
                dict(type="http.response.body", body=b"x" * 4096, more_body=i < 7)
            )
            if not i:
                seen.append(b"xxxx" in b"".join(h.writer.writes))

    for i in range(65):
        h = _handler(app)
        h.state.remote_settings_seen = True
        start = time.perf_counter_ns()
        await h._handle_headers(
            HTTP2Frame(
                frame_type=FRAME_HEADERS,
                flags=FLAG_END_HEADERS | 1,
                stream_id=1,
                payload=_headers(),
            )
        )
        task = h.stream_tasks[1]
        await asyncio.gather(task, return_exceptions=True)
        assert b"xxxx" in b"".join(h.writer.writes)
        times.append((time.perf_counter_ns() - start) / 1000)
    print("H2 32KiB first", sum(seen), "median", statistics.median(times[5:]))


asyncio.run(run())
