from __future__ import annotations
from .imports import *

logger = logging.getLogger("tigrcorn")


class HTTP3PacketStreamMixin:
    async def _process_stream_event(self, session, event, endpoint, outbound) -> bool:
        """Return True when a connection error terminates this packet."""
        from tigrcorn_protocols.scheduler.admission import AdmissionDenied

        try:
            self._admit_h3_stream(session, event.stream_id, event.data)
        except AdmissionDenied:
            outbound.extend(
                self._refuse_h3_stream(session, event.stream_id)
            )
            return False
        self.trace_webtransport(
            "quic.stream.receive",
            **self._trace_session_fields(session),
            stream_id=event.stream_id,
            bytes=len(event.data),
            fin=bool(event.fin),
        )
        if "http3" in self.listener.enabled_protocols:
            try:
                (
                    handled,
                    h3_payload,
                ) = await self._consume_webtransport_stream_event_locked(
                    session,
                    event.stream_id,
                    event.data,
                    fin=event.fin,
                )
            except AdmissionDenied:
                outbound.extend(
                    self._refuse_h3_stream(session, event.stream_id)
                )
                session.webtransport_stream_owners.pop(
                    event.stream_id, None
                )
                session.webtransport_stream_prefaces.pop(
                    event.stream_id, None
                )
                return False
            except HTTP3ConnectionError as exc:
                outbound.extend(self._flush_qpack_streams(session))
                outbound.append(
                    session.quic.close(
                        error_code=exc.error_code,
                        reason=str(exc),
                        application=True,
                    )
                )
                await self._abort_session_tunnels(session)
                await self._abort_session_websockets(session)
                await self._abort_session_webtransports(session)
                self._cancel_session_timer(session)
                self._close_session(session)
                return True
            if handled:
                return False
            try:
                peer_goaway_before = session.h3.state.peer_goaway_id
                request_state = session.h3.receive_stream_data(
                    event.stream_id, h3_payload, fin=event.fin
                )
                if (
                    self.metrics is not None
                    and session.h3.state.peer_goaway_id is not None
                    and session.h3.state.peer_goaway_id
                    != peer_goaway_before
                ):
                    self.metrics.http3_goaway_observed()
            except HTTP3StreamError as exc:
                if exc.stream_id is not None:
                    task = session.http_tasks.get(exc.stream_id)
                    if task is not None:
                        task.cancel()
                    session.h3.abandon_stream(exc.stream_id)
                outbound.extend(self._flush_qpack_streams(session))
                if exc.stream_id is not None:
                    outbound.append(
                        session.quic.reset_stream(
                            exc.stream_id, exc.error_code
                        )
                    )
                return False
            except AdmissionDenied:
                outbound.extend(
                    self._refuse_h3_stream(session, event.stream_id)
                )
                session.webtransport_stream_owners.pop(
                    event.stream_id, None
                )
                session.webtransport_stream_prefaces.pop(
                    event.stream_id, None
                )
                return False
            except HTTP3ConnectionError as exc:
                outbound.extend(self._flush_qpack_streams(session))
                outbound.append(
                    session.quic.close(
                        error_code=exc.error_code,
                        reason=str(exc),
                        application=True,
                    )
                )
                await self._abort_session_tunnels(session)
                await self._abort_session_websockets(session)
                await self._abort_session_webtransports(session)
                self._cancel_session_timer(session)
                self._close_session(session)
                return True
            except ProtocolError as exc:
                outbound.extend(self._flush_qpack_streams(session))
                outbound.append(
                    session.quic.close(
                        error_code=H3_GENERAL_PROTOCOL_ERROR,
                        reason=str(exc),
                        application=True,
                    )
                )
                await self._abort_session_tunnels(session)
                await self._abort_session_websockets(session)
                await self._abort_session_webtransports(session)
                self._cancel_session_timer(session)
                self._close_session(session)
                return True
            outbound.extend(self._flush_qpack_streams(session))
            if request_state is not None and not request_state.abandoned:
                # Once the validated HTTP stream is admitted, DATA fragments
                # belong to its existing input queue. CONNECT has its own lanes.
                if event.stream_id in session.http_inputs and not request_state.blocked_header_sections:
                    await self._feed_http_request(session, request_state, endpoint)
                    outbound.extend(await self._respond_ready_requests(session, endpoint))
                    return False
                header_map: dict[bytes, bytes] | None = None
                if request_state.received_initial_headers:
                    try:
                        header_map = self._validate_request_headers(
                            list(request_state.headers)
                        )
                    except ProtocolError:
                        if event.stream_id not in session.responded_streams:
                            outbound.extend(
                                self._build_http3_response_datagrams_locked(
                                    session,
                                    event.stream_id,
                                    400,
                                    [(b"content-type", b"text/plain")],
                                    b"bad request",
                                    end_stream=True,
                                )
                            )
                            session.responded_streams.add(event.stream_id)
                        outbound.extend(
                            await self._respond_ready_requests(
                                session, endpoint
                            )
                        )
                        return False
                protocol = (
                    header_map.get(b":protocol")
                    if header_map is not None
                    else None
                )
                if (
                    header_map is not None
                    and protocol is not None
                    and event.stream_id not in session.responded_streams
                ):
                    if (
                        "webtransport" in self.listener.enabled_protocols
                        and self._is_configured_webtransport_token(protocol)
                    ):
                        outbound.extend(
                            await self._admit_webtransport_connect(
                                session,
                                event.stream_id,
                                request_state,
                                header_map,
                                endpoint,
                            )
                        )
                    elif (
                        protocol != b"websocket"
                        or not self.listener.websocket
                    ):
                        target = self._request_target_from_header_map(
                            header_map
                        )
                        self.access_logger.log_http(
                            session.addr, "CONNECT", target, 501, "HTTP/3"
                        )
                        outbound.extend(
                            self._build_http3_response_datagrams_locked(
                                session,
                                event.stream_id,
                                501,
                                [(b"content-type", b"text/plain")],
                                b"unsupported extended connect protocol",
                                end_stream=True,
                            )
                        )
                    else:
                        outbound.extend(
                            await self._start_websocket_stream_locked(
                                session,
                                event.stream_id,
                                request_state,
                                header_map,
                                endpoint,
                            )
                        )
                    session.responded_streams.add(event.stream_id)
                elif (
                    header_map is not None
                    and header_map.get(b":method") == b"CONNECT"
                    and event.stream_id not in session.responded_streams
                ):
                    outbound.extend(
                        await self._start_connect_tunnel_locked(
                            session,
                            event.stream_id,
                            request_state,
                            header_map,
                            endpoint,
                        )
                    )
                    session.responded_streams.add(event.stream_id)
                if event.stream_id in session.websocket_sessions:
                    await self._drain_websocket_request_body_locked(
                        session, event.stream_id, request_state, endpoint
                    )
                elif event.stream_id in session.connect_tunnels:
                    await self._drain_connect_request_body_locked(
                        session, event.stream_id, request_state
                    )
                elif event.stream_id in session.webtransport_streams:
                    await self._drain_webtransport_request_body_locked(
                        session, event.stream_id, request_state
                    )
                elif header_map is not None and not request_state.blocked_header_sections:
                    await self._feed_http_request(session, request_state, endpoint)
            elif request_state is not None and request_state.body_too_large:
                task = session.http_tasks.get(event.stream_id)
                if task is not None:
                    task.cancel()
                    session.responded_streams.discard(event.stream_id)
            outbound.extend(
                await self._respond_ready_requests(session, endpoint)
            )
        else:
            outbound.extend(
                await self._invoke_custom_quic_app(session, event, endpoint)
            )
            if event.stream_id is not None:
                session.responded_streams.add(event.stream_id)
        return False
