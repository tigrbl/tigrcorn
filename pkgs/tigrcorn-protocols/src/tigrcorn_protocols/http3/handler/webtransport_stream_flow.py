from __future__ import annotations

import asyncio
import logging
from typing import Any

from .imports import *

_STREAM_CHUNK_BYTES = 16 * 1024
_OUTBOUND_MAX_PENDING_DATAGRAMS = 8
_DRAIN_WATCHDOG_SECONDS = 0.1
_LOG = logging.getLogger("tigrcorn.webtransport")


class HTTP3WebTransportStreamFlowMixin:
    async def _open_webtransport_server_stream(
        self,
        session: HTTP3Session,
        owner_stream_id: int,
        *,
        endpoint: UDPEndpoint,
    ) -> int:
        async with session.lock.normal():
            if (
                session.addr not in self.sessions
                or self.sessions.get(session.addr) is not session
            ):
                raise ProtocolError("WebTransport session is no longer connected")
            webtransport = session.webtransport_sessions.get(owner_stream_id)
            if webtransport is None or webtransport.closed:
                raise ProtocolError("WebTransport session is no longer active")
            stream_id = session.quic.streams.next_stream_id(
                client=False,
                unidirectional=True,
            )
            session.webtransport_streams.add(stream_id)
            session.webtransport_stream_owners[stream_id] = owner_stream_id
            try:
                self._webtransport_register_stream(webtransport, stream_id)
            except Exception:
                session.webtransport_streams.discard(stream_id)
                session.webtransport_stream_owners.pop(stream_id, None)
                raise
            return stream_id


async def _wait_for_outbound_capacity(
    handler: Any,
    session: Any,
    endpoint: Any,
    *,
    max_pending: int,
) -> bool:
    loop = asyncio.get_running_loop()
    start = loop.time()
    while True:
        async with session.lock.normal():
            if (
                session.addr not in handler.sessions
                or handler.sessions.get(session.addr) is not session
            ):
                return False
            handler._flush_pending_outbound(session, endpoint)
            if len(session.pending_outbound) < max_pending:
                return True
            # Clear under the same lock as the drain. ACK and pacing callbacks
            # wake us without a polling task per blocked stream.
            session.outbound_progress.clear()
        try:
            await asyncio.wait_for(
                session.outbound_progress.wait(), _DRAIN_WATCHDOG_SECONDS
            )
        except TimeoutError:
            # Recheck liveness even if a session vanished without a final ACK.
            pass
        now = loop.time()
        if now - start >= 0.1 and now - session.last_flow_report >= 5:
            session.last_flow_report = now
            recovery = session.quic.recovery
            _LOG.info(
                "WebTransport bulk wait_ms=%.1f pending=%d inflight=%d cwnd=%d srtt_ms=%.1f",
                (now - start) * 1000,
                len(session.pending_outbound),
                recovery.bytes_in_flight,
                recovery.congestion_window,
                (recovery.rtt.smoothed_rtt or 0) * 1000,
            )


async def send_nonpriority_stream_data(
    handler: Any,
    session: Any,
    stream_id: int,
    data: bytes,
    *,
    end_stream: bool,
    endpoint: Any,
) -> None:
    """Bound queued media packets while leaving gaps for control responses."""
    for offset in range(0, max(1, len(data)), _STREAM_CHUNK_BYTES):
        # Serialize bulk admission per connection, never the control lane.
        # Releasing after each chunk also gives competing media streams a turn.
        async with session.bulk_admission:
            if not await _wait_for_outbound_capacity(
                handler, session, endpoint, max_pending=_OUTBOUND_MAX_PENDING_DATAGRAMS
            ):
                return
            async with session.lock.normal():
                chunk = data[offset : offset + _STREAM_CHUNK_BYTES]
                await handler._send_webtransport_stream_data(
                    session,
                    stream_id,
                    chunk,
                    end_stream=end_stream and offset + len(chunk) == len(data),
                    endpoint=endpoint,
                    already_locked=True,
                    priority=False,
                )
        await asyncio.sleep(0)
    await _wait_for_outbound_capacity(
        handler,
        session,
        endpoint,
        max_pending=1,
    )


__all__ = [
    "HTTP3WebTransportStreamFlowMixin",
    "send_nonpriority_stream_data",
]
