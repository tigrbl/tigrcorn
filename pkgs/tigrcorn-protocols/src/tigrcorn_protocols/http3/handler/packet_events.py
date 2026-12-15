from __future__ import annotations
from .imports import *

logger = logging.getLogger("tigrcorn")


class HTTP3PacketEventsMixin:
    async def _process_events(self, session, events, endpoint, outbound):
        for event in events:
            if (
                len(session.quic.streams._streams)
                > self.config.admission.max_tracking_entries
            ):
                outbound.append(
                    session.quic.close(
                        error_code=0x107,
                        reason="stream history budget exhausted",
                        application=True,
                    )
                )
                await self._abort_session_tunnels(session)
                await self._abort_session_websockets(session)
                await self._abort_session_webtransports(session)
                self._cancel_session_timer(session)
                self._close_session(session)
                break
            self.trace_webtransport(
                "quic.event",
                **self._trace_session_fields(session),
                kind=event.kind,
                stream_id=event.stream_id,
            )
            if self.metrics is not None:
                if event.kind == "retry":
                    self.metrics.quic_retry_emitted()
                elif event.kind == "path_challenge":
                    self.metrics.quic_path_challenge_observed()
                elif event.kind == "path_response":
                    self.metrics.quic_path_response_observed()
                elif event.kind == "path_migrated":
                    self.metrics.quic_path_migrated()
                elif event.kind == "reset_stream":
                    self.metrics.http3_stream_reset()
            if event.kind == "handshake_complete":
                self.trace_webtransport(
                    "quic.handshake.complete", **self._trace_session_fields(session)
                )
                session.address_validated = True
                session.quic.address_validated = True
                if self.metrics is not None:
                    self.metrics.tls_handshake_completed()
                    if (
                        not session.early_data_accounted
                        and session.quic.handshake_driver is not None
                    ):
                        using_psk = bool(
                            getattr(
                                session.quic.handshake_driver, "_using_psk", False
                            )
                        )
                        if using_psk:
                            accepted = bool(
                                getattr(
                                    session.quic.handshake_driver,
                                    "early_data_accepted",
                                    False,
                                )
                            )
                            self.metrics.quic_early_data_observed(accepted=accepted)
                            session.early_data_accounted = True
                outbound.extend(session.quic.take_handshake_datagrams())
                outbound.extend(self._ensure_server_control_stream_locked(session))
                if (
                    session.quic.handshake_driver is not None
                    and not session.quic.is_client
                    and not session.session_ticket_issued
                ):
                    try:
                        ticket = session.quic.handshake_driver.issue_session_ticket(
                            max_early_data_size=self._session_ticket_early_data_size(
                                session
                            )
                        )
                    except Exception:
                        ticket = b""
                    if ticket:
                        outbound.append(
                            session.quic.send_crypto_data(
                                ticket, packet_space="application"
                            )
                        )
                        session.session_ticket_issued = True
            elif event.kind == "path_response":
                session.address_validated = True
                session.quic.address_validated = True
                outbound.extend(self._ensure_server_control_stream_locked(session))
            elif event.kind == "stream" and event.stream_id is not None:
                if await self._process_stream_event(session, event, endpoint, outbound):
                    break
            elif event.kind == "reset_stream" and event.stream_id is not None:
                task = session.http_tasks.get(event.stream_id)
                if task is not None:
                    task.cancel()
                self._reap_admission_streams(session)
                if "http3" in self.listener.enabled_protocols:
                    websocket = session.websocket_sessions.get(event.stream_id)
                    if websocket is not None:
                        await websocket.abort()
                        session.websocket_sessions.pop(event.stream_id, None)
                    tunnel = session.connect_tunnels.get(event.stream_id)
                    if tunnel is not None:
                        await tunnel.abort()
                    if event.stream_id in session.webtransport_streams:
                        owner_stream_id = session.webtransport_stream_owners.get(
                            event.stream_id, event.stream_id
                        )
                        webtransport = session.webtransport_sessions.get(
                            owner_stream_id
                        )
                        if (
                            owner_stream_id == event.stream_id
                            and webtransport is not None
                        ):
                            webtransport.note_connect_stream_stopped()
                        else:
                            session.webtransport_streams.discard(event.stream_id)
                            session.webtransport_stream_prefaces.pop(
                                event.stream_id, None
                            )
                            session.webtransport_stream_owners.pop(
                                event.stream_id, None
                            )
                            if webtransport is not None:
                                self._webtransport_release_stream(
                                    webtransport, event.stream_id
                                )
                            webtransport = (
                                session.webtransport_sessions.pop(
                                    owner_stream_id, None
                                )
                                if owner_stream_id == event.stream_id
                                else None
                            )
                            if webtransport is not None:
                                await webtransport.abort()
                                self._release_stream_work_lease(
                                    session, event.stream_id
                                )
                    if event.stream_id not in session.webtransport_sessions:
                        session.h3.abandon_stream(event.stream_id)
                    outbound.extend(self._flush_qpack_streams(session))
            elif event.kind == "stop_sending" and event.stream_id is not None:
                task = session.http_tasks.get(event.stream_id)
                if task is not None:
                    task.cancel()
                if (
                    "http3" in self.listener.enabled_protocols
                    and event.stream_id in session.webtransport_sessions
                ):
                    session.quic.suppress_pending_reset(event.stream_id)
                    webtransport = session.webtransport_sessions.get(
                        event.stream_id
                    )
                    if webtransport is not None:
                        webtransport.note_connect_stream_stopped()
            elif event.kind == "datagram":
                if "http3" in self.listener.enabled_protocols:
                    self.trace_webtransport(
                        "quic.datagram.receive",
                        **self._trace_session_fields(session),
                        bytes=len(event.data),
                    )
                    await self._dispatch_webtransport_datagram_locked(
                        session, event.data
                    )
            elif event.kind == "close":
                close_reason = getattr(event.detail, "reason", "")
                close_code = getattr(event.detail, "error_code", None)
                self.trace_webtransport(
                    "quic.connection.close.receive",
                    **self._trace_session_fields(session),
                    error_code=close_code,
                    reason=close_reason,
                )
                logger.warning(
                    "QUIC connection closing code=%s reason=%s",
                    close_code,
                    close_reason or "peer did not provide a reason",
                )
                await self._abort_session_tunnels(session)
                await self._abort_session_websockets(session)
                await self._abort_session_webtransports(session)
                self._cancel_session_timer(session)
                self._close_session(session)
