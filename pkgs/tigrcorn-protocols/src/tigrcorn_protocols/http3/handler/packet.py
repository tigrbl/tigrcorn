from __future__ import annotations
from .imports import *

logger = logging.getLogger("tigrcorn")


from .packet_stream import HTTP3PacketStreamMixin

from .packet_events import HTTP3PacketEventsMixin

class HTTP3PacketMixin(HTTP3PacketStreamMixin, HTTP3PacketEventsMixin):
    async def handle_packet(self, packet: UDPPacket, endpoint: UDPEndpoint) -> None:
        # Route established traffic directly to its connection lock. Sending
        # every media packet through the global registry creates an event-loop
        # convoy even when the lock itself is held only briefly.
        known_session = None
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
            known_session = self.sessions_by_local_cid.get(
                routing_packet.destination_connection_id
            ) or self.sessions.get(packet.addr)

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
                parsed = decode_packet(packet.data, destination_connection_id_length=8)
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
            allow_addr_fallback = not fresh_initial
            if session is None and allow_addr_fallback:
                session = self.sessions.get(packet.addr)
            if session is None and isinstance(parsed, QuicShortHeaderPacket):
                for known_cid, known_session in self.sessions_by_local_cid.items():
                    try:
                        candidate = decode_packet(
                            packet.data, destination_connection_id_length=len(known_cid)
                        )
                    except Exception:
                        continue
                    if (
                        isinstance(candidate, QuicShortHeaderPacket)
                        and candidate.destination_connection_id == known_cid
                    ):
                        parsed = candidate
                        dcid = candidate.destination_connection_id
                        session = known_session
                        break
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
                    if not self._assign_session_runtime_id(session):
                        return
                    self._configure_session_handshake(session)
                    self.trace_webtransport(
                        "quic.session.create",
                        **self._trace_session_fields(session),
                        dcid=dcid.hex(),
                        scid=scid.hex(),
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
                        self._assign_session_runtime_id(probe)
                        try:
                            events = probe.quic.receive_datagram(
                                packet.data, addr=packet.addr
                            )
                        except Exception:
                            continue
                        if any(event.kind != "integrity_error" for event in events):
                            candidate_session = probe
                            parsed = candidate_packet
                            predecoded_events = events
                            break
                    if candidate_session is None:
                        return
                    session = candidate_session
                    if not self._assign_session_runtime_id(session):
                        return
                    self._configure_session_handshake(session)
                self.sessions[packet.addr] = session
                if session.quic.local_cid:
                    self.sessions_by_local_cid[session.quic.local_cid] = session
                self._register_h3_connection(session)
                if self.metrics is not None:
                    self.metrics.quic_session_opened()
            else:
                session.quic.remote_cid = scid or session.quic.remote_cid
            # Session discovery and registration require only the short global
            # critical section above. All QUIC/H3 state after this point is
            # connection-local, so media backpressure on one connection must
            # not consume another connection's handshake budget.
            await packet_lock.handoff(
                session.lock,
                urgent=isinstance(parsed, QuicLongHeaderPacket),
            )
            outbound: list[bytes] = []
            session.last_activity_at = time.monotonic()
            session.bytes_received += len(packet.data)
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
            if session.addr != packet.addr and not any(
                event.kind == "close" for event in events
            ):
                self.sessions.pop(session.addr, None)
                session.addr = packet.addr
                session.address_validated = True
                session.quic.address_validated = True
                self.sessions[packet.addr] = session
                self._webtransport_register_rebinding(session)
                self._update_h3_connection(session)
            if session.quic.local_cid:
                self.sessions_by_local_cid[session.quic.local_cid] = session
            if session.quic.retry_source_connection_id:
                self.sessions_by_local_cid[session.quic.retry_source_connection_id] = (
                    session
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
            if fresh_initial:
                logger.info(
                    "QUIC fresh Initial response queued addr=%s:%s total_ms=%.1f datagrams=%d",
                    packet.addr[0],
                    packet.addr[1],
                    (time.monotonic() - packet.received_at) * 1000,
                    len(outbound),
                )
