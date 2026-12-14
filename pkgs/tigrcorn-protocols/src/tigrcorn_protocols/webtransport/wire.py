from __future__ import annotations

import re

from dataclasses import dataclass, field
from enum import Enum
from hashlib import sha256
from hmac import compare_digest
from typing import Any, Callable, Iterable, Mapping, Sequence

from tigrcorn_core.errors import ProtocolError
from tigrcorn_core.utils.bytes import decode_quic_varint, encode_quic_varint

from .wire_types import *
from .wire_codec import *
from .wire_codec import _flow_from_request, _flow_control_enabled, _header, _required_header


class WebTransportWireRuntime:
    def __init__(
        self,
        *,
        max_sessions: int,
        max_datagram_size: int = 1200,
        buffer_limit: int = 16,
        keying_material_exporter: KeyingMaterialExporter | None = None,
    ) -> None:
        if max_sessions < 1:
            raise ValueError("max_sessions must be positive")
        if max_datagram_size < 1:
            raise ValueError("max_datagram_size must be positive")
        if buffer_limit < 0:
            raise ValueError("buffer_limit must be non-negative")
        self.max_sessions = max_sessions
        self.max_datagram_size = max_datagram_size
        self.buffer_limit = buffer_limit
        self.sessions: dict[str, WebTransportSession] = {}
        self.buffered: list[BufferedItem] = []
        self.goaway_stream_id: int | None = None
        self._keying_material_exporter = keying_material_exporter

    def accept(self, request: ConnectRequest) -> ConnectDecision:
        decision = validate_extended_connect(request)
        if not decision.accepted:
            return decision
        if self.goaway_stream_id is not None and request.stream_id > self.goaway_stream_id:
            return ConnectDecision(False, 421, "goaway-limit")
        if len(self.sessions) >= self.max_sessions:
            return ConnectDecision(False, 429, "max-sessions")
        session = WebTransportSession(
            session_id=decision.session_id or request.session_id,
            carrier=request.carrier,
            connect_stream_id=request.stream_id,
            origin=_header(request.headers, "origin"),
            path=_required_header(request.headers, ":path"),
            selected_protocol=request.selected_protocol,
            flow=_flow_from_request(request),
            flow_control_enabled=_flow_control_enabled(request),
        )
        self.sessions[session.session_id] = session
        return decision

    def open_stream(self, session_id: str, stream_id: int, direction: StreamDirection) -> None:
        session = self._session(session_id)
        session.ensure_accepting_traffic()
        if session.flow_control_enabled:
            session.flow.open_stream(direction)
        session.streams[stream_id] = direction

    def receive_stream_data(self, session_id: str, stream_id: int, data: bytes, direction: StreamDirection) -> None:
        session = self._session(session_id)
        session.ensure_accepting_traffic()
        if stream_id not in session.streams:
            self.open_stream(session_id, stream_id, direction)
        if session.flow_control_enabled:
            session.flow.allow_stream_data(stream_id, direction, len(data))

    def receive_datagram(self, session_id: str, payload: bytes) -> None:
        session = self._session(session_id)
        session.ensure_accepting_traffic()
        if len(payload) > self.max_datagram_size:
            raise WebTransportWireError("datagram size exceeded")
        session.datagrams.append(payload)

    def buffer_before_session(self, session_id: str, kind: str, payload: bytes) -> None:
        if session_id in self.sessions:
            raise WebTransportWireError("session already established")
        if len(self.buffered) >= self.buffer_limit:
            raise WebTransportWireError("WT_BUFFERED_STREAM_REJECTED")
        self.buffered.append(BufferedItem(session_id=session_id, kind=kind, payload=payload))

    def flush_buffered(self, session_id: str) -> tuple[BufferedItem, ...]:
        ready = tuple(item for item in self.buffered if item.session_id == session_id)
        self.buffered = [item for item in self.buffered if item.session_id != session_id]
        return ready

    def apply_capsule(self, session_id: str, capsule: Capsule) -> dict[str, Any]:
        session = self._session(session_id)
        session.ensure_open()
        if capsule.capsule_type == CAPSULE_WT_CLOSE_SESSION:
            code, reason = decode_close_session_payload(capsule.payload)
            session.state = SessionState.CLOSED
            session.close_code = code
            session.close_reason = reason
            return {"event": "webtransport.close", "code": code, "reason": reason}
        if capsule.capsule_type == CAPSULE_WT_DRAIN_SESSION:
            session.state = SessionState.DRAINING
            return {"event": "webtransport.drain"}
        if capsule.capsule_type == CAPSULE_DATAGRAM:
            self.receive_datagram(session_id, capsule.payload)
            return {"event": "webtransport.datagram", "bytes": len(capsule.payload)}
        if capsule.capsule_type in {
            CAPSULE_WT_MAX_DATA,
            CAPSULE_WT_MAX_STREAM_DATA,
            CAPSULE_WT_MAX_STREAMS_BIDI,
            CAPSULE_WT_MAX_STREAMS_UNI,
            CAPSULE_WT_DATA_BLOCKED,
            CAPSULE_WT_STREAM_DATA_BLOCKED,
            CAPSULE_WT_STREAMS_BLOCKED_BIDI,
            CAPSULE_WT_STREAMS_BLOCKED_UNI,
        }:
            if not session.flow_control_enabled:
                return {"event": "webtransport.flow-control-ignored", "capsule_type": capsule.capsule_type}
            session.flow.apply_flow_control_capsule(capsule)
            return {"event": "webtransport.flow-control", "capsule_type": capsule.capsule_type}
        if capsule.capsule_type in {CAPSULE_WT_STREAM, CAPSULE_WT_STREAM_FIN}:
            stream_id, data = decode_stream_capsule_payload(capsule.payload)
            self.receive_stream_data(session_id, stream_id, data, StreamDirection.BIDI)
            return {"event": "webtransport.stream", "stream_id": stream_id, "fin": capsule.capsule_type == CAPSULE_WT_STREAM_FIN}
        if capsule.capsule_type in {CAPSULE_WT_RESET_STREAM, CAPSULE_WT_STOP_SENDING}:
            stream_id, error_code = decode_stream_error_payload(capsule.payload)
            session.streams.pop(stream_id, None)
            return {"event": "webtransport.stream.error", "stream_id": stream_id, "error_code": error_code}
        if capsule.capsule_type == CAPSULE_PADDING:
            return {"event": "webtransport.padding", "bytes": len(capsule.payload)}
        raise WebTransportWireError(f"unsupported capsule {capsule.capsule_type:#x}")

    def goaway(self, last_stream_id: int) -> None:
        if last_stream_id < 0:
            raise WebTransportWireError("GOAWAY stream id must be non-negative")
        self.goaway_stream_id = last_stream_id

    def keying_material_exporter(self, session_id: str, label: str, context: bytes, length: int) -> bytes:
        session = self._session(session_id)
        session.ensure_open()
        if session.carrier is not Carrier.H3:
            raise WebTransportWireError("keying material exporters require HTTP/3 over QUIC")
        if length < 1:
            raise WebTransportWireError("exporter length must be positive")
        if self._keying_material_exporter is not None:
            exported = self._keying_material_exporter(label, context, length)
            if len(exported) != length:
                raise WebTransportWireError("keying material exporter returned wrong length")
            return exported
        seed = f"{session.session_id}:{label}:".encode("ascii") + context
        digest = sha256(seed).digest()
        output = bytearray()
        while len(output) < length:
            digest = sha256(digest + seed).digest()
            output.extend(digest)
        return bytes(output[:length])

    def _session(self, session_id: str) -> WebTransportSession:
        session = self.sessions.get(session_id)
        if session is None:
            raise WebTransportWireError("WT_SESSION_GONE")
        return session


__all__ = [
    "CAPSULE_DATAGRAM",
    "CAPSULE_PADDING",
    "CAPSULE_WT_CLOSE_SESSION",
    "CAPSULE_WT_DATA_BLOCKED",
    "CAPSULE_WT_DRAIN_SESSION",
    "CAPSULE_WT_MAX_DATA",
    "CAPSULE_WT_MAX_STREAMS_BIDI",
    "CAPSULE_WT_MAX_STREAMS_UNI",
    "CAPSULE_WT_MAX_STREAM_DATA",
    "CAPSULE_WT_RESET_STREAM",
    "CAPSULE_WT_STOP_SENDING",
    "CAPSULE_WT_STREAM",
    "CAPSULE_WT_STREAMS_BLOCKED_BIDI",
    "CAPSULE_WT_STREAMS_BLOCKED_UNI",
    "CAPSULE_WT_STREAM_DATA_BLOCKED",
    "Carrier",
    "ConnectDecision",
    "ConnectRequest",
    "H2_CAPSULE_REGISTRY",
    "H2_SETTINGS_REGISTRY",
    "H3_DRAFT13_REGISTRY",
    "H3_ERROR_WT_APPLICATION_ERROR",
    "H3_ERROR_WT_BUFFERED_STREAM_REJECTED",
    "H3_ERROR_WT_SESSION_GONE",
    "H3_FRAME_WEBTRANSPORT_STREAM",
    "H3_STREAM_TYPE_WEBTRANSPORT",
    "HEADER_LEGACY_H3_DRAFT",
    "HEADER_WEBTRANSPORT_INIT",
    "HEADER_WT_AVAILABLE_PROTOCOLS",
    "HEADER_WT_PROTOCOL",
    "SETTING_ENABLE_CONNECT_PROTOCOL",
    "SETTING_ENABLE_WEBTRANSPORT_LEGACY",
    "SETTING_H3_DATAGRAM",
    "SETTING_WEBTRANSPORT_MAX_SESSIONS",
    "SETTING_WT_INITIAL_MAX_DATA",
    "SETTING_WT_INITIAL_MAX_STREAMS_BIDI",
    "SETTING_WT_INITIAL_MAX_STREAMS_UNI",
    "SETTING_WT_MAX_SESSIONS",
    "SessionState",
    "StreamDirection",
    "WebTransportFlowController",
    "WebTransportInit",
    "WebTransportWireError",
    "WebTransportWireRuntime",
    "KeyingMaterialExporter",
    "carrier_for_selection",
    "constant_registry_snapshot",
    "decode_capsule",
    "decode_close_session_payload",
    "decode_h3_bidi_prefix",
    "decode_h3_datagram_payload",
    "decode_h3_unidi_prefix",
    "decode_stream_capsule_payload",
    "encode_capsule",
    "encode_close_session_payload",
    "encode_h3_bidi_prefix",
    "encode_h3_datagram_payload",
    "encode_h3_unidi_prefix",
    "encode_protocol_headers",
    "encode_stream_capsule",
    "encode_stream_error_payload",
    "exporter_matches",
    "h2_transport_capable",
    "h2_webtransport_settings",
    "h3_compat_settings",
    "h3_draft13_settings",
    "h3_draft13_transport_capable",
    "parse_capsules",
    "parse_protocol_header",
    "parse_webtransport_init_header",
    "select_wt_protocol",
    "validate_extended_connect",
]
