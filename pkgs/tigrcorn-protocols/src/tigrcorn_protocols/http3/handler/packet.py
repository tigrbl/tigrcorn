from __future__ import annotations
from .imports import *

logger = logging.getLogger("tigrcorn")


from .packet_stream import HTTP3PacketStreamMixin

from .packet_events import HTTP3PacketEventsMixin

class HTTP3PacketMixin(HTTP3PacketStreamMixin, HTTP3PacketEventsMixin):
    _MAX_CONNECTION_ID_LENGTH = 20

    def _register_session_cid(
        self, cid: bytes, session: HTTP3Session
    ) -> None:
        if not cid or not 1 <= len(cid) <= self._MAX_CONNECTION_ID_LENGTH:
            return
        previous_session = self.sessions_by_local_cid.get(cid)
        if previous_session is not None and previous_session is not session:
            previous_session.registered_local_cids.discard(cid)
        self.sessions_by_local_cid[cid] = session
        self.sessions_by_local_cid_length[len(cid)][cid] = session
        session.registered_local_cids.add(cid)

    def _unregister_session_cids(self, session: HTTP3Session) -> None:
        for cid in tuple(session.registered_local_cids):
            if self.sessions_by_local_cid.get(cid) is session:
                self.sessions_by_local_cid.pop(cid, None)
            sessions_for_length = self.sessions_by_local_cid_length[len(cid)]
            if sessions_for_length.get(cid) is session:
                sessions_for_length.pop(cid, None)
        session.registered_local_cids.clear()

    def _route_short_header(
        self, data: bytes, addr: tuple[str, int] | None = None
    ) -> tuple[QuicShortHeaderPacket | None, HTTP3Session | None]:
        if not data or data[0] & 0x80:
            return None, None
        packet_number_length = (data[0] & 0x03) + 1
        # Short headers omit the CID length. Probe one hash bucket for each
        # wire-valid length so routing cost cannot grow with active sessions.
        fallback: tuple[QuicShortHeaderPacket | None, HTTP3Session | None] = (None, None)
        for cid_length in range(1, self._MAX_CONNECTION_ID_LENGTH + 1):
            cid_end = 1 + cid_length
            if cid_end + packet_number_length > len(data):
                continue
            session = self.sessions_by_local_cid_length[cid_length].get(
                data[1:cid_end]
            )
            if session is None:
                continue
            try:
                parsed = decode_packet(
                    data, destination_connection_id_length=cid_length
                )
            except Exception:
                continue
            if isinstance(parsed, QuicShortHeaderPacket):
                if addr is None or session.addr == addr:
                    return parsed, session
                if fallback[1] is None:
                    fallback = (parsed, session)
        return fallback

    async def handle_packet(self, packet: UDPPacket, endpoint: UDPEndpoint) -> None:
        # Route established traffic directly to its connection lock. Sending
        # every media packet through the global registry creates an event-loop
        # convoy even when the lock itself is held only briefly.
        known_session = None
        close_after_first_packet = False
        routing_packet = None
        if packet.data and not packet.data[0] & 0x80:
            routing_packet, known_session = self._route_short_header(packet.data, packet.addr)
        if routing_packet is None:
            try:
                routing_packet = decode_packet(
                    packet.data,
                    destination_connection_id_length=8,
                )
            except Exception:
                routing_packet = None
        if isinstance(routing_packet, QuicLongHeaderPacket):
            routing_dcid = routing_packet.destination_connection_id
            routing_fresh_initial = (
                routing_packet.packet_type == QuicLongHeaderType.INITIAL
                and not routing_packet.token
            )
            known_session = self.sessions_by_local_cid.get(routing_dcid)
            if known_session is None and not routing_fresh_initial:
                known_session = self.sessions.get(packet.addr)
        elif isinstance(routing_packet, QuicShortHeaderPacket):
            known_session = (
                known_session
                or self.sessions_by_local_cid.get(
                    routing_packet.destination_connection_id
                )
                or self.sessions.get(packet.addr)
            )

        # QUIC long-header packets carry Initial/Handshake traffic. Admit that
        # work ahead of established short-header media so a busy presentation
        # cannot consume Chromium's four-second connection-opening budget.
        is_long_header = bool(packet.data and packet.data[0] & 0x80)
        if known_session is not None:
            lock_context = (
                known_session.lock.urgent()
                if is_long_header
                else known_session.lock.normal()
            )
        else:
            lock_context = (
                self._lock.urgent() if is_long_header else self._lock.normal()
            )
        async with lock_context as packet_lock:
            try:
                if (
                    known_session is not None
                    and isinstance(routing_packet, QuicShortHeaderPacket)
                ):
                    parsed = routing_packet
                else:
                    parsed = decode_packet(
                        packet.data, destination_connection_id_length=8
                    )
            except Exception as exc:
                self.trace_webtransport(
                    "quic.packet.decode_error",
                    addr=f"{packet.addr[0]}:{packet.addr[1]}",
                    bytes=len(packet.data),
                    error=type(exc).__name__,
                    message=str(exc),
                )
                return
            if isinstance(parsed, QuicVersionNegotiationPacket):
                return
            if isinstance(parsed, QuicLongHeaderPacket):
                dcid = parsed.destination_connection_id
                scid = parsed.source_connection_id
            elif isinstance(parsed, QuicShortHeaderPacket):
                dcid = parsed.destination_connection_id
                scid = b""
            elif isinstance(parsed, QuicRetryPacket):
                dcid = parsed.destination_connection_id
                scid = parsed.source_connection_id
            else:
                return
            packet_type = (
                parsed.packet_type.name.lower()
                if isinstance(parsed, QuicLongHeaderPacket)
                else type(parsed).__name__
            )
            self.trace_webtransport(
                "quic.packet.receive",
                addr=f"{packet.addr[0]}:{packet.addr[1]}",
                dcid=dcid.hex(),
                scid=scid.hex(),
                packet_type=packet_type,
                bytes=len(packet.data),
            )
            fresh_initial = (
                isinstance(parsed, QuicLongHeaderPacket)
                and parsed.packet_type == QuicLongHeaderType.INITIAL
                and not parsed.token
            )
            if fresh_initial:
                logger.info(
                    "QUIC fresh Initial dequeued addr=%s:%s ingress_queue_ms=%.1f",
                    packet.addr[0],
                    packet.addr[1],
                    (time.monotonic() - packet.received_at) * 1000,
                )
            session = self.sessions_by_local_cid.get(dcid)
            if session is None and isinstance(parsed, QuicShortHeaderPacket):
                candidate, candidate_session = self._route_short_header(packet.data, packet.addr)
                if candidate_session is not None and candidate is not None:
                    parsed = candidate
                    dcid = candidate.destination_connection_id
                    session = candidate_session
            allow_addr_fallback = not fresh_initial
            if session is None and allow_addr_fallback:
                session = self.sessions.get(packet.addr)
            if known_session is not None and session is None:
                # The routed session closed while this packet waited for its
                # connection lock. It must not be recreated without returning
                # through the registry path.
                return
            predecoded_events = None
            if session is None:
                if "http3" in self.listener.enabled_protocols:
                    if (
                        not isinstance(parsed, QuicLongHeaderPacket)
                        or parsed.packet_type != QuicLongHeaderType.INITIAL
                    ):
                        return
                    session = HTTP3Session(
                        addr=packet.addr,
                        h3=HTTP3ConnectionCore(
                            role="server", max_body_size=self.config.http.max_body_size
                        ),
                        quic=QuicConnection(
                            is_client=False,
                            secret=self.listener.quic_secret,
                            local_cid=dcid or b"tigrcorn",
                            remote_cid=scid,
                            require_retry=self.listener.quic_require_retry,
                            max_datagram_size=self.listener.max_datagram_size,
                            congestion_controller_factory=self.congestion_controller_factory,
                            congestion_controller_options=self.congestion_controller_options,
                            congestion_controller_options_validated=True,
                            deferred_send_accounting=True,
                        ),
                    )
                    if not self._admit_scheduler_connection(session):
                        return
                    try:
                        if not self._assign_session_runtime_id(session):
                            self._close_session(session)
                            return
                        self._configure_session_handshake(session)
                    except Exception:
                        self._close_session(session)
                        raise
                    self.trace_webtransport(
                        "quic.session.create",
                        **self._trace_session_fields(session),
                        dcid=dcid.hex(),
                        scid=scid.hex(),
                    )
                    try:
                        predecoded_events = session.quic.receive_datagram(
                            packet.data, addr=packet.addr
                        )
                    except Exception:
                        self._close_session(session)
                        return
                    if not predecoded_events or all(
                        event.kind == "integrity_error"
                        for event in predecoded_events
                    ):
                        self._close_session(session)
                        return
                    close_after_first_packet = not any(
                        event.kind in {"packet", "retry"}
                        for event in predecoded_events
                    )
                else:
                    candidate_session = None
                    for cid_length in range(1, 21):
                        try:
                            candidate_packet = decode_packet(
                                packet.data, destination_connection_id_length=cid_length
                            )
                        except Exception:
                            continue
                        if not isinstance(candidate_packet, QuicShortHeaderPacket):
                            continue
                        probe = HTTP3Session(
                            addr=packet.addr,
                            quic=QuicConnection(
                                is_client=False,
                                secret=self.listener.quic_secret,
                                local_cid=candidate_packet.destination_connection_id,
                                remote_cid=candidate_packet.destination_connection_id,
                                require_retry=self.listener.quic_require_retry,
                                max_datagram_size=self.listener.max_datagram_size,
                                congestion_controller_factory=self.congestion_controller_factory,
                                congestion_controller_options=self.congestion_controller_options,
                                congestion_controller_options_validated=True,
                                deferred_send_accounting=True,
                            ),
                        )
                        try:
                            events = probe.quic.receive_datagram(
                                packet.data, addr=packet.addr
                            )
                        except Exception:
                            continue
                        if any(event.kind == "packet" for event in events):
                            candidate_session = probe
                            parsed = candidate_packet
                            predecoded_events = events
                            break
                    if candidate_session is None:
                        return
                    session = candidate_session
                    if not self._admit_scheduler_connection(session):
                        return
                    try:
                        if not self._assign_session_runtime_id(session):
                            self._close_session(session)
                            return
                        self._configure_session_handshake(session)
                    except Exception:
                        self._close_session(session)
                        raise
                self._register_session_addr(session, packet.addr)
                self._register_session_cid(session.quic.local_cid, session)
                self._register_h3_connection(session)
                if self.metrics is not None:
                    self.metrics.quic_session_opened()
            # Session discovery and registration require only the short global
            # critical section above. All QUIC/H3 state after this point is
            # connection-local, so media backpressure on one connection must
            # not consume another connection's handshake budget.
            await packet_lock.handoff(
                session.lock,
                urgent=isinstance(parsed, QuicLongHeaderPacket),
            )
            outbound: list[bytes] = []
            if self.metrics is not None:
                self.metrics.quic_datagram_received(len(packet.data))
            if predecoded_events is None:
                try:
                    events = session.quic.receive_datagram(
                        packet.data, addr=packet.addr
                    )
                except Exception:
                    return
            else:
                events = predecoded_events
            if not events or all(event.kind == "integrity_error" for event in events):
                return
            session.last_activity_at = time.monotonic()
            session.bytes_received += len(packet.data)
            migrated = any(
                event.kind == "path_migrated"
                and isinstance(event.detail, dict)
                and event.detail.get("to") == packet.addr
                for event in events
            )
            if session.addr != packet.addr and migrated:
                self._unregister_session_addr(session, session.addr)
                session.addr = packet.addr
                session.address_validated = True
                self._register_session_addr(session, packet.addr)
                self._webtransport_register_rebinding(session)
                self._update_h3_connection(session)
            if session.quic.local_cid:
                self._register_session_cid(session.quic.local_cid, session)
            if session.quic.retry_source_connection_id:
                self._register_session_cid(
                    session.quic.retry_source_connection_id, session
                )
            session.request_packets += 1
            outbound.extend(self._ensure_server_control_stream_locked(session))
            if events:
                await self._process_events(session, events, endpoint, outbound)
            self._sync_quic_loss_metrics(session)
            self._update_h3_connection(session)
            outbound.extend(session.quic.take_handshake_datagrams())
            outbound.extend(session.quic.drain_scheduled_datagrams())
            # This path carries transport ACK/flow-control plus request
            # responses. Keep it ahead of bulk application media so ACKs can
            # continuously release congestion credit.
            self._queue_session_outbound_locked(
                session, outbound, endpoint, priority=True
            )
            if close_after_first_packet:
                self._close_session(session)
            if fresh_initial:
                logger.info(
                    "QUIC fresh Initial response queued addr=%s:%s total_ms=%.1f datagrams=%d",
                    packet.addr[0],
                    packet.addr[1],
                    (time.monotonic() - packet.received_at) * 1000,
                    len(outbound),
                )
