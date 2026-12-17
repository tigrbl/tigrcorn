from __future__ import annotations

import asyncio
from types import SimpleNamespace

from tigrcorn_protocols.http3.handler.priority_lock import PriorityLock
from tigrcorn_protocols.http3.handler.webtransport_stream_flow import (
    _OUTBOUND_MAX_PENDING_DATAGRAMS,
    _STREAM_CHUNK_BYTES,
    send_nonpriority_stream_data,
)


def test_nonpriority_stream_send_uses_bounded_packet_window() -> None:
    asyncio.run(_bounded_chunks_case())


async def _bounded_chunks_case() -> None:
    session = SimpleNamespace(
        addr=("127.0.0.1", 50000),
        lock=PriorityLock(),
        pending_outbound=[],
        outbound_progress=asyncio.Event(),
        bulk_admission=asyncio.Lock(),
        last_flow_report=0.0,
    )

    class _Handler:
        def __init__(self) -> None:
            self.sessions = {session.addr: session}
            self.sent: list[tuple[bytes, bool]] = []

        def _flush_pending_outbound(self, _session, _endpoint) -> None:
            return None

        async def _send_webtransport_stream_data(
            self,
            _session,
            _stream_id,
            data,
            *,
            end_stream,
            endpoint,
            already_locked,
            priority,
        ) -> None:
            del endpoint
            assert already_locked is True
            assert priority is False
            self.sent.append((data, end_stream))
            session.pending_outbound.extend(
                object() for _ in range(_OUTBOUND_MAX_PENDING_DATAGRAMS)
            )

    handler = _Handler()
    payload = b"x" * (_STREAM_CHUNK_BYTES * 2 + 7)
    task = asyncio.create_task(
        send_nonpriority_stream_data(
            handler,
            session,
            3,
            payload,
            end_stream=True,
            endpoint=object(),
        )
    )

    await asyncio.sleep(0.01)
    assert handler.sent == [(payload[:_STREAM_CHUNK_BYTES], False)]

    for expected_count in (2, 3):
        session.pending_outbound.clear()
        session.outbound_progress.set()
        for _ in range(20):
            if len(handler.sent) == expected_count:
                break
            await asyncio.sleep(0.001)
        assert len(handler.sent) == expected_count

    session.pending_outbound.clear()
    session.outbound_progress.set()
    await asyncio.wait_for(task, timeout=0.2)

    assert [len(chunk) for chunk, _fin in handler.sent] == [
        _STREAM_CHUNK_BYTES,
        _STREAM_CHUNK_BYTES,
        7,
    ]
    assert [fin for _chunk, fin in handler.sent] == [False, False, True]


def test_blocked_bulk_releases_session_lock_for_control_and_wakes_on_progress() -> None:
    async def scenario() -> None:
        session = SimpleNamespace(
            addr=("127.0.0.1", 50000),
            lock=PriorityLock(),
            pending_outbound=[object()] * _OUTBOUND_MAX_PENDING_DATAGRAMS,
            outbound_progress=asyncio.Event(),
            bulk_admission=asyncio.Lock(),
            last_flow_report=0.0,
        )
        order = []

        class Handler:
            def __init__(self):
                self.sessions = {session.addr: session}

            def _flush_pending_outbound(self, *_):
                pass

            async def _send_webtransport_stream_data(
                self, _, stream_id, *args, **kwargs
            ):
                order.append(stream_id)

        handler = Handler()
        sends = [
            asyncio.create_task(
                send_nonpriority_stream_data(
                    handler,
                    session,
                    stream,
                    b"payload",
                    end_stream=False,
                    endpoint=object(),
                )
            )
            for stream in (3, 7)
        ]
        await asyncio.sleep(0)
        async with session.lock.urgent():
            order.append("control")
            session.pending_outbound.clear()
            session.outbound_progress.set()
        await asyncio.wait_for(asyncio.gather(*sends), 0.5)
        assert order == ["control", 3, 7]

    asyncio.run(scenario())


def test_flush_signals_progress_only_after_pending_packets_drain() -> None:
    from tigrcorn_protocols.http3.handler.outbound import HTTP3OutboundMixin

    session = SimpleNamespace(
        addr=("127.0.0.1", 50000),
        pending_outbound=[b"packet"],
        outbound_progress=asyncio.Event(),
        bytes_sent=0,
        quic=SimpleNamespace(confirm_datagram_sent=lambda data: None),
    )
    endpoint = SimpleNamespace(send=lambda data, addr: None)
    handler = SimpleNamespace(metrics=None, _can_send_now=lambda *_: False)
    HTTP3OutboundMixin._flush_pending_outbound(handler, session, endpoint)
    assert not session.outbound_progress.is_set()
    handler._can_send_now = lambda *_: True
    HTTP3OutboundMixin._flush_pending_outbound(handler, session, endpoint)
    assert session.outbound_progress.is_set()
    assert not session.pending_outbound
