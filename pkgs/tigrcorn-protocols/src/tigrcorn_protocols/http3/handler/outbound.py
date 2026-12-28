from __future__ import annotations

from .imports import *


class HTTP3OutboundMixin:
    def _queue_or_send(
        self,
        session: HTTP3Session,
        raw: bytes,
        endpoint: UDPEndpoint,
        addr: tuple[str, int],
        *,
        priority: bool = False,
    ) -> None:
        transport = getattr(endpoint, "transport", None)
        if transport is not None and transport.is_closing():
            return
        # Packet numbers are assigned during encoding. Drain every older
        # datagram before admitting this one so a freshly encoded ACK, PTO
        # probe, or control response cannot overtake queued stream data and
        # trigger spurious packet-threshold loss at the peer.
        if session.pending_outbound:
            self._flush_pending_outbound(session, endpoint)
        if session.pending_outbound:
            session.quic.defer_datagram(raw)
            session.pending_outbound.append(raw)
            return
        if self._can_send_now(session, raw):
            session.quic.confirm_datagram_sent(raw)
            resolve_addr = getattr(session.quic, "send_address_for_datagram", None)
            send_addr = addr if resolve_addr is None else resolve_addr(raw, fallback=addr)
            endpoint.send(raw, send_addr)
            session.bytes_sent += len(raw)
            if self.metrics is not None:
                self.metrics.quic_datagram_sent(len(raw))
            return
        session.quic.defer_datagram(raw)
        session.pending_outbound.append(raw)

    def _sync_quic_loss_metrics(self, session: HTTP3Session) -> None:
        if self.metrics is None:
            return
        lost_total = int(getattr(session.quic, "packets_lost_total", 0))
        if lost_total > session.last_quic_packets_lost_total:
            self.metrics.quic_packets_lost_observed(
                lost_total - session.last_quic_packets_lost_total
            )
        session.last_quic_packets_lost_total = lost_total
        pto_total = int(getattr(session.quic, "pto_expirations_total", 0))
        while pto_total > session.last_quic_pto_expirations_total:
            self.metrics.quic_pto_expired()
            session.last_quic_pto_expirations_total += 1
        recovery_totals = {
            "pto_probes": int(getattr(session.quic, "pto_probes_total", 0)),
            "stream_bytes_retransmitted": int(
                getattr(session.quic, "stream_bytes_retransmitted_total", 0)
            ),
            "crypto_bytes_retransmitted": int(
                getattr(session.quic, "crypto_bytes_retransmitted_total", 0)
            ),
            "datagram_frames_abandoned": int(
                getattr(session.quic, "datagram_frames_abandoned_total", 0)
            ),
            "frames_regenerated": int(
                getattr(session.quic, "frames_regenerated_total", 0)
            ),
        }
        last_fields = {name: f"last_quic_{name}_total" for name in recovery_totals}
        deltas = {
            name: max(0, total - int(getattr(session, last_fields[name])))
            for name, total in recovery_totals.items()
        }
        self.metrics.quic_recovery_observed(**deltas)
        for name, total in recovery_totals.items():
            setattr(session, last_fields[name], total)
        self.metrics.quic_transport_state_observed(
            bytes_in_flight=session.quic.recovery.bytes_in_flight,
            congestion_window=session.quic.recovery.congestion_window,
            smoothed_rtt=session.quic.recovery.rtt.smoothed_rtt,
            pacing_rate=session.quic.recovery.pacing_rate,
            pending_outbound=len(session.pending_outbound),
        )
        persistent_total = int(
            getattr(session.quic.recovery, "persistent_congestion_total", 0)
        )
        while persistent_total > session.last_quic_persistent_congestion_total:
            self.metrics.quic_persistent_congestion_observed()
            session.last_quic_persistent_congestion_total += 1
        controller_failed = bool(session.quic.recovery.congestion.failed)
        if (
            controller_failed
            and not session.quic_congestion_controller_failure_reported
        ):
            self.metrics.quic_congestion_controller_failed()
            session.quic_congestion_controller_failure_reported = True

    def _flush_pending_outbound(
        self, session: HTTP3Session, endpoint: UDPEndpoint
    ) -> None:
        if not session.pending_outbound:
            return
        transport = getattr(endpoint, "transport", None)
        if transport is not None and transport.is_closing():
            return
        before = len(session.pending_outbound)
        while session.pending_outbound:
            raw = session.pending_outbound[0]
            if not self._can_send_now(session, raw):
                break
            session.pending_outbound.pop(0)
            session.quic.confirm_datagram_sent(raw)
            resolve_addr = getattr(session.quic, "send_address_for_datagram", None)
            send_addr = (
                session.addr
                if resolve_addr is None
                else resolve_addr(raw, fallback=session.addr)
            )
            endpoint.send(raw, send_addr)
            session.bytes_sent += len(raw)
            if self.metrics is not None:
                self.metrics.quic_datagram_sent(len(raw))

        if len(session.pending_outbound) < before:
            session.outbound_progress.set()

    def _can_send_now(self, session: HTTP3Session, raw: bytes) -> bool:
        return session.quic.can_transmit_datagram(raw)

    def _cancel_session_timer(self, session: HTTP3Session) -> None:
        if session.timer_handle is not None:
            session.timer_handle.cancel()
            session.timer_handle = None

    def _next_session_delay(self, session: HTTP3Session) -> float | None:
        delays: list[float] = []
        idle_timeout = float(self.config.quic.idle_timeout)
        if idle_timeout > 0:
            delays.append(
                max(0.0, idle_timeout - (time.monotonic() - session.last_activity_at))
            )
        runtime_delay = session.quic.next_runtime_deadline()
        if runtime_delay is not None:
            delays.append(runtime_delay)
        # FIFO admission means a later ACK-only packet cannot unblock
        # the head. Scheduling for it would spin the timer at zero delay.
        if session.pending_outbound:
            delay = session.quic.next_transmit_delay(session.pending_outbound[0])
            if delay is not None:
                delays.append(delay)
        if not delays:
            return None
        return max(0.0, min(delays))

    def _arm_session_timer(self, session: HTTP3Session, endpoint: UDPEndpoint) -> None:
        if session.timer_handle is not None and not session.timer_handle.cancelled():
            delay = self._next_session_delay(session)
            if (
                delay is not None
                and session.timer_handle.when()
                <= asyncio.get_running_loop().time() + delay
            ):
                return
            self._cancel_session_timer(session)
        else:
            delay = self._next_session_delay(session)
        if delay is None:
            return
        loop = asyncio.get_running_loop()
        session.timer_handle = loop.call_later(
            delay, self._fire_session_timer, session, endpoint
        )

    def _register_session_addr(
        self, session: HTTP3Session, addr: tuple[str, int]
    ) -> None:
        previous = self.sessions.get(addr)
        if previous is not None and previous is not session:
            previous.registered_addrs.discard(addr)
        self.sessions[addr] = session
        session.registered_addrs.add(addr)

    def _unregister_session_addr(
        self, session: HTTP3Session, addr: tuple[str, int]
    ) -> None:
        if self.sessions.get(addr) is session:
            self.sessions.pop(addr, None)
        session.registered_addrs.discard(addr)

    def _session_is_registered(self, session: HTTP3Session) -> bool:
        if any(
            self.sessions.get(addr) is session for addr in session.registered_addrs
        ):
            return True
        return any(
            self.sessions_by_local_cid.get(cid) is session
            for cid in session.registered_local_cids
        )

    def _close_session(self, session: HTTP3Session) -> None:
        if session.closed:
            return
        session.closed = True
        self._cancel_session_timer(session)
        for task in session.http_tasks.values():
            task.cancel()
        self._release_h3_admission(session)
        was_registered = self._session_is_registered(session)
        registered_addrs = set(session.registered_addrs)
        if self.sessions.get(session.addr) is session:
            registered_addrs.add(session.addr)
        for addr in registered_addrs:
            self._unregister_session_addr(session, addr)
        registered_cids = set(session.registered_local_cids)
        for cid in (session.quic.local_cid, session.quic.retry_source_connection_id):
            if cid and self.sessions_by_local_cid.get(cid) is session:
                registered_cids.add(cid)
        session.registered_local_cids.update(registered_cids)
        self._unregister_session_cids(session)
        if session.scheduler_connection_lease is not None:
            session.scheduler_connection_lease.release()
            session.scheduler_connection_lease = None
        if was_registered:
            self._close_h3_connection(session, reason="quic-session-close")
            self.trace_webtransport(
                "quic.session.close", **self._trace_session_fields(session)
            )
            if self.metrics is not None:
                self.metrics.quic_session_closed()

    async def close(self) -> None:
        async with self._lock:
            registered_sessions: list[HTTP3Session] = []
            seen: set[int] = set()
            for session in (
                *self.sessions.values(),
                *self.sessions_by_local_cid.values(),
            ):
                if id(session) in seen:
                    continue
                seen.add(id(session))
                registered_sessions.append(session)
            for session in registered_sessions:
                await self._abort_session_tunnels(session)
                await self._abort_session_websockets(session)
                await self._abort_session_webtransports(session)
                self._close_session(session)
            self.sessions.clear()
            self.sessions_by_local_cid.clear()
            for sessions_for_length in self.sessions_by_local_cid_length:
                sessions_for_length.clear()

    def _fire_session_timer(self, session: HTTP3Session, endpoint: UDPEndpoint) -> None:
        transport = getattr(endpoint, "transport", None)
        if transport is None or transport.is_closing():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if loop.is_closed():
            return
        session.timer_handle = None
        timer = self._on_session_timer(session, endpoint)
        try:
            self._spawn_protocol_task(
                timer,
                owner=f"http3-timer:{session.runtime_id or id(session)}",
                name=f"tigrcorn-h3-timer-{session.runtime_id or id(session)}",
            )
        except RuntimeError:
            timer.close()
            if self.metrics is not None:
                self.metrics.scheduler_task_rejected()
            # Keep one retry so the normal asynchronous teardown can run.
            if not session.closed and self._session_is_registered(session):
                session.timer_handle = loop.call_later(
                    0.1, self._fire_session_timer, session, endpoint
                )

    async def _on_session_timer(
        self, session: HTTP3Session, endpoint: UDPEndpoint
    ) -> None:
        async with session.lock:
            transport = getattr(endpoint, "transport", None)
            if transport is None or transport.is_closing():
                return
            if session.closed or not self._session_is_registered(session):
                return
            idle_timeout = float(self.config.quic.idle_timeout)
            if (
                idle_timeout > 0
                and time.monotonic() - session.last_activity_at >= idle_timeout
            ):
                self.trace_webtransport(
                    "quic.connection.idle_timeout",
                    **self._trace_session_fields(session),
                    idle_timeout=idle_timeout,
                )
                await self._abort_session_tunnels(session)
                await self._abort_session_websockets(session)
                await self._abort_session_webtransports(session)
                self._close_session(session)
                return
            outbound = session.quic.drain_scheduled_datagrams()
            for raw in outbound:
                # ACKs, PTO probes, and loss retransmissions must not sit
                # behind a large application-media queue.
                self._queue_or_send(session, raw, endpoint, session.addr, priority=True)
            self._flush_pending_outbound(session, endpoint)
            self._arm_session_timer(session, endpoint)

    def _ensure_server_control_stream_locked(
        self, session: HTTP3Session
    ) -> list[bytes]:
        if (
            session.server_control_stream_sent
            or "http3" not in self.listener.enabled_protocols
            or (
                not session.address_validated
                and session.quic.handshake_driver is not None
            )
        ):
            return []
        if session.server_control_stream_id is None:
            session.server_control_stream_id = session.quic.streams.next_stream_id(
                client=False, unidirectional=True
            )
        control_settings = {
            SETTING_QPACK_MAX_TABLE_CAPACITY: 0,
            SETTING_MAX_FIELD_SECTION_SIZE: self.listener.max_datagram_size,
        }
        if self.listener.websocket:
            control_settings[SETTING_ENABLE_CONNECT_PROTOCOL] = 1
        if "webtransport" in self.listener.enabled_protocols:
            control_settings.update(
                settings_for_profiles(
                    self.config.webtransport.profiles,
                    max_sessions=int(self.config.webtransport.max_sessions or 1),
                )
            )
        control_payload = session.h3.encode_control_stream(control_settings)
        session.server_control_stream_sent = True
        return [
            session.quic.send_stream_data(
                session.server_control_stream_id, control_payload, fin=False
            )
        ]

    def _flush_qpack_streams(self, session: HTTP3Session) -> list[bytes]:
        outbound: list[bytes] = []
        encoder_data = session.h3.take_encoder_stream_data()
        if encoder_data:
            if session.server_qpack_encoder_stream_id is None:
                session.server_qpack_encoder_stream_id = (
                    session.quic.streams.next_stream_id(
                        client=False, unidirectional=True
                    )
                )
                encoder_data = (
                    encode_quic_varint(STREAM_TYPE_QPACK_ENCODER) + encoder_data
                )
                if self.metrics is not None:
                    self.metrics.http3_qpack_encoder_stream_opened()
            outbound.append(
                session.quic.send_stream_data(
                    session.server_qpack_encoder_stream_id, encoder_data, fin=False
                )
            )
        decoder_data = session.h3.take_decoder_stream_data()
        if decoder_data:
            if session.server_qpack_decoder_stream_id is None:
                session.server_qpack_decoder_stream_id = (
                    session.quic.streams.next_stream_id(
                        client=False, unidirectional=True
                    )
                )
                decoder_data = (
                    encode_quic_varint(STREAM_TYPE_QPACK_DECODER) + decoder_data
                )
                if self.metrics is not None:
                    self.metrics.http3_qpack_decoder_stream_opened()
            outbound.append(
                session.quic.send_stream_data(
                    session.server_qpack_decoder_stream_id, decoder_data, fin=False
                )
            )
        return outbound

    def _queue_session_outbound_locked(
        self,
        session: HTTP3Session,
        outbound: list[bytes],
        endpoint: UDPEndpoint,
        *,
        priority: bool = False,
    ) -> None:
        # QuicConnection records packets when they are encoded. Refund the
        # complete batch before admitting it to the wire so later packets do
        # not consume congestion credit ahead of earlier CRYPTO segments.
        for raw in outbound:
            session.quic.defer_datagram(raw)
        # Preserve QUIC packet-number order. Stream/lane priority must be
        # resolved before packet encoding, never by reordering wire datagrams.
        session.pending_outbound.extend(outbound)
        self._flush_pending_outbound(session, endpoint)
        if not session.closed and self._session_is_registered(session):
            self._arm_session_timer(session, endpoint)
