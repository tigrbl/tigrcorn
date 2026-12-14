from __future__ import annotations

from .imports import *
from .webtransport_stream_flow import send_nonpriority_stream_data


class HTTP3WebTransportStreamsMixinSender:
    async def _send_webtransport_stream_data(
        self,
        session: HTTP3Session,
        stream_id: int,
        data: bytes,
        *,
        end_stream: bool,
        endpoint: UDPEndpoint,
        already_locked: bool = False,
        priority: bool = False,
    ) -> None:
        if not already_locked:
            if not priority:
                await send_nonpriority_stream_data(
                    self,
                    session,
                    stream_id,
                    data,
                    end_stream=end_stream,
                    endpoint=endpoint,
                )
                return
            # Resolve the control-vs-bulk decision before QUIC packet numbers
            # are assigned. Already encoded datagrams must remain FIFO.
            async with session.lock.urgent():
                await self._send_webtransport_stream_data(
                    session,
                    stream_id,
                    data,
                    end_stream=end_stream,
                    endpoint=endpoint,
                    already_locked=True,
                    priority=priority,
                )
            return
        if session.addr not in self.sessions or self.sessions.get(session.addr) is not session:
            return
        owner_stream_id = session.webtransport_stream_owners.get(stream_id)
        if owner_stream_id is None:
            self.trace_webtransport(
                'webtransport.stream.send.drop',
                **self._trace_session_fields(session),
                stream_id=stream_id,
                reason='missing-owner',
            )
            return
        self.trace_webtransport(
            'webtransport.stream.send',
            **self._trace_session_fields(session),
            session_id=session.webtransport_sessions.get(owner_stream_id).session_id if owner_stream_id in session.webtransport_sessions else None,
            stream_id=stream_id,
            owner_stream_id=owner_stream_id,
            bytes=len(data),
            fin=bool(end_stream),
        )
        if owner_stream_id == stream_id:
            outbound = self._build_http3_data_datagrams_locked(session, stream_id, data, end_stream=end_stream)
        else:
            wire_data = data
            if (
                self._stream_is_server_initiated_bidi(stream_id)
                and stream_id not in session.webtransport_server_prefaced_streams
            ):
                wire_data = (
                    encode_quic_varint(self._WEBTRANSPORT_BIDI_STREAM_SIGNAL)
                    + encode_quic_varint(owner_stream_id)
                    + wire_data
                )
                session.webtransport_server_prefaced_streams.add(stream_id)
            elif (
                self._stream_is_server_initiated_unidi(stream_id)
                and stream_id not in session.webtransport_server_prefaced_streams
            ):
                wire_data = (
                    encode_quic_varint(self._WEBTRANSPORT_UNIDI_STREAM_SIGNAL)
                    + encode_quic_varint(owner_stream_id)
                    + wire_data
                )
                session.webtransport_server_prefaced_streams.add(stream_id)
            outbound = [
                *self._flush_qpack_streams(session),
                *session.quic.send_stream_data_packets(
                    stream_id, wire_data, fin=end_stream
                ),
            ]
            # STREAM FIN can replenish the peer's bidi/unidi stream credit.
            # Emit MAX_STREAMS with this response instead of waiting for
            # unrelated traffic to trigger a later pending-datagram drain.
            outbound.extend(session.quic.take_handshake_datagrams())
        if end_stream:
            session.webtransport_streams.discard(stream_id)
            session.webtransport_stream_owners.pop(stream_id, None)
            session.webtransport_stream_prefaces.pop(stream_id, None)
            session.webtransport_server_prefaced_streams.discard(stream_id)
            webtransport = session.webtransport_sessions.get(owner_stream_id)
            if owner_stream_id != stream_id and webtransport is not None:
                self._webtransport_release_stream(webtransport, stream_id)
            if owner_stream_id == stream_id:
                webtransport = session.webtransport_sessions.pop(stream_id, None)
                if webtransport is not None:
                    if self.connection_inventory is not None:
                        self.connection_inventory.close_session(webtransport.session_id, reason='stream-closed')
                    self._webtransport_release_session(webtransport.session_id, reason='stream-closed')
                self._release_stream_work_lease(session, stream_id)
            session.h3.abandon_stream(stream_id)
        self._queue_session_outbound_locked(
            session, outbound, endpoint, priority=priority
        )
