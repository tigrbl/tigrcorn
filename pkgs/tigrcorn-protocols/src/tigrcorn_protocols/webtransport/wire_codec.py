from __future__ import annotations

import re

from hmac import compare_digest
from typing import Iterable, Mapping, Sequence

from tigrcorn_core.errors import ProtocolError
from tigrcorn_core.utils.bytes import decode_quic_varint, encode_quic_varint

from .wire_types import *
def h2_webtransport_settings(max_sessions: int, init: WebTransportInit | None = None) -> dict[int, int]:
    if max_sessions < 0:
        raise ValueError("max_sessions must be non-negative")
    init = init or WebTransportInit()
    return {
        SETTING_ENABLE_CONNECT_PROTOCOL: 1,
        SETTING_WEBTRANSPORT_MAX_SESSIONS: max_sessions,
        SETTING_WEBTRANSPORT_INITIAL_MAX_DATA: init.max_data,
        SETTING_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_UNI: init.max_stream_data_uni,
        SETTING_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_BIDI: init.max_stream_data_bidi,
        SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_UNI: init.max_streams_uni,
        SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_BIDI: init.max_streams_bidi,
    }


def h3_draft13_settings(max_sessions: int, init: WebTransportInit | None = None) -> dict[int, int]:
    if max_sessions < 0:
        raise ValueError("max_sessions must be non-negative")
    settings = {
        SETTING_ENABLE_CONNECT_PROTOCOL: 1,
        SETTING_H3_DATAGRAM: 1,
        SETTING_WT_MAX_SESSIONS: max_sessions,
    }
    if init is not None:
        if init.max_data:
            settings[SETTING_WT_INITIAL_MAX_DATA] = init.max_data
        if init.max_streams_uni:
            settings[SETTING_WT_INITIAL_MAX_STREAMS_UNI] = init.max_streams_uni
        if init.max_streams_bidi:
            settings[SETTING_WT_INITIAL_MAX_STREAMS_BIDI] = init.max_streams_bidi
    return settings


def h3_compat_settings(max_sessions: int) -> dict[int, int]:
    settings = h3_draft13_settings(max_sessions)
    settings[SETTING_ENABLE_WEBTRANSPORT_LEGACY] = 1
    return settings


def h2_transport_capable(settings: Mapping[int, int]) -> bool:
    return (
        int(settings.get(SETTING_ENABLE_CONNECT_PROTOCOL, 0)) == 1
        and int(settings.get(SETTING_WEBTRANSPORT_MAX_SESSIONS, 0)) > 0
    )


def h3_draft13_transport_capable(settings: Mapping[int, int]) -> bool:
    return (
        int(settings.get(SETTING_ENABLE_CONNECT_PROTOCOL, 0)) == 1
        and int(settings.get(SETTING_H3_DATAGRAM, 0)) == 1
        and int(settings.get(SETTING_WT_MAX_SESSIONS, 0)) > 0
    )


def validate_extended_connect(request: ConnectRequest) -> ConnectDecision:
    headers = request.headers
    if request.carrier is Carrier.H2 and not h2_transport_capable(request.negotiated_settings):
        return ConnectDecision(False, 421, "webtransport-h2-settings-not-negotiated")
    if request.carrier is Carrier.H3 and not h3_draft13_transport_capable(request.negotiated_settings):
        return ConnectDecision(False, 421, "webtransport-h3-draft13-settings-not-negotiated")
    if _required_header(headers, ":method").upper() != "CONNECT":
        return ConnectDecision(False, 405, "method")
    if _required_header(headers, ":protocol").lower() != WEBTRANSPORT_UPGRADE_TOKEN:
        return ConnectDecision(False, 406, "protocol")
    if _required_header(headers, ":scheme").lower() != "https":
        return ConnectDecision(False, 400, "scheme")
    if not _required_header(headers, ":authority"):
        return ConnectDecision(False, 400, "authority")
    if not _required_header(headers, ":path").startswith("/"):
        return ConnectDecision(False, 400, "path")
    origin = _header(headers, "origin")
    if request.allowed_origins and origin not in request.allowed_origins:
        return ConnectDecision(False, 403, "origin")
    response_headers: list[tuple[str, str]] = []
    try:
        offers = parse_protocol_header(_header(headers, HEADER_WT_AVAILABLE_PROTOCOLS) or "")
        chosen = select_wt_protocol(offers, request.selected_protocol)
    except WebTransportWireError:
        return ConnectDecision(False, 400, "invalid-wt-protocol")
    if chosen is not None:
        response_headers.append(("WT-Protocol", _protocol_string(chosen)))
    return ConnectDecision(True, 200, "accepted", session_id=request.session_id, response_headers=tuple(response_headers))


def select_wt_protocol(available: Sequence[str], selected: str | None) -> str | None:
    if selected is not None and selected not in available:
        raise WebTransportWireError("WT-Protocol must be listed in WT-Available-Protocols")
    return selected


def _protocol_string(value: str) -> str:
    if not value or not value.isascii() or not value.isprintable():
        raise WebTransportWireError("invalid WT protocol string")
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def encode_protocol_headers(available: Sequence[str], selected: str | None = None) -> dict[str, str]:
    if len(set(available)) != len(available):
        raise WebTransportWireError("duplicate WT protocol")
    headers = {}
    if available:
        headers["WT-Available-Protocols"] = ", ".join(map(_protocol_string, available))
    chosen = select_wt_protocol(available, selected)
    if chosen is not None:
        headers["WT-Protocol"] = _protocol_string(chosen)
    return headers


def parse_protocol_header(value: str) -> tuple[str, ...]:
    """Read an ordered list of Structured Field strings, including escaped quotes."""

    if not value.strip(" \t"):
        return ()
    result = []
    seen = set()
    pos = 0
    while True:
        match = _WT_STRING.match(value, pos)
        if not match:
            raise WebTransportWireError("invalid WT-Available-Protocols string")
        token = re.sub(r'\\(["\\])', r'\1', match[1])
        if token in seen:
            raise WebTransportWireError("duplicate WT protocol")
        result.append(token)
        seen.add(token)
        pos = match.end()
        if pos == len(value):
            return tuple(result)
        if value[pos] != ",":
            raise WebTransportWireError("invalid WT-Available-Protocols separator")
        pos += 1


_WT_STRING = re.compile(r'[ \t]*"((?:[\x20-\x21\x23-\x5b\x5d-\x7e]|\\["\\])+)"[ \t]*')


def negotiate_application_protocol(headers, path, routes):
    """Resolve the app's immutable route policy before writing HTTP/3 status."""
    fields = [v.decode("ascii") for k, v in headers if k.lower() == b"wt-available-protocols"]
    offers = parse_protocol_header(", ".join(fields))
    policy = routes.get(path)
    if policy is None:
        return offers, None, None
    selected = select_wt_protocol(offers, policy(offers))
    response = _protocol_string(selected).encode("ascii") if selected is not None else None
    return offers, selected, response


def parse_webtransport_init_header(value: str) -> dict[str, int]:
    result: dict[str, int] = {}
    key_map = {
        "d": "max_data",
        "u": "max_stream_data_uni",
        "b": "max_stream_data_bidi",
        "su": "max_streams_uni",
        "sb": "max_streams_bidi",
    }
    for raw_part in value.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "=" not in part:
            raise WebTransportWireError("invalid WebTransport-Init item")
        raw_key, raw_value = part.split("=", 1)
        key = key_map.get(raw_key.strip())
        if key is None:
            continue
        try:
            parsed = int(raw_value.strip())
        except ValueError as exc:
            raise WebTransportWireError("invalid WebTransport-Init integer") from exc
        if parsed < 0:
            raise WebTransportWireError("WebTransport-Init values must be non-negative")
        result[key] = parsed
    return result


def encode_capsule(capsule_type: int, payload: bytes = b"") -> bytes:
    return encode_quic_varint(capsule_type) + encode_quic_varint(len(payload)) + payload


def decode_capsule(data: bytes, offset: int = 0) -> tuple[Capsule, int]:
    try:
        capsule_type, offset = decode_quic_varint(data, offset)
        length, offset = decode_quic_varint(data, offset)
    except (ProtocolError, ValueError) as exc:
        raise WebTransportWireError("malformed capsule header") from exc
    end = offset + length
    if end > len(data):
        raise WebTransportWireError("truncated capsule payload")
    return Capsule(capsule_type, data[offset:end]), end


def parse_capsules(data: bytes) -> tuple[Capsule, ...]:
    capsules: list[Capsule] = []
    offset = 0
    while offset < len(data):
        capsule, offset = decode_capsule(data, offset)
        capsules.append(capsule)
    return tuple(capsules)


def encode_varints(*values: int) -> bytes:
    out = bytearray()
    for value in values:
        out.extend(encode_quic_varint(value))
    return bytes(out)


def decode_varints(payload: bytes) -> Iterable[int]:
    offset = 0
    while offset < len(payload):
        value, offset = decode_quic_varint(payload, offset)
        yield value


def encode_stream_capsule(stream_id: int, data: bytes, *, fin: bool = False) -> Capsule:
    capsule_type = CAPSULE_WT_STREAM_FIN if fin else CAPSULE_WT_STREAM
    return Capsule(capsule_type, encode_quic_varint(stream_id) + data)


def decode_stream_capsule_payload(payload: bytes) -> tuple[int, bytes]:
    try:
        stream_id, offset = decode_quic_varint(payload, 0)
    except (ProtocolError, ValueError) as exc:
        raise WebTransportWireError("malformed WT_STREAM capsule") from exc
    return stream_id, payload[offset:]


def encode_stream_error_payload(stream_id: int, error_code: int) -> bytes:
    return encode_varints(stream_id, error_code)


def decode_stream_error_payload(payload: bytes) -> tuple[int, int]:
    return _two_values(list(decode_varints(payload)), "WT_STREAM_ERROR")


def encode_close_session_payload(code: int, reason: str = "") -> bytes:
    reason_bytes = reason.encode("utf-8")
    return code.to_bytes(4, "big") + reason_bytes


def decode_close_session_payload(payload: bytes) -> tuple[int, str]:
    if len(payload) < 4:
        raise WebTransportWireError("WT_CLOSE_SESSION payload too short")
    return int.from_bytes(payload[:4], "big"), payload[4:].decode("utf-8", errors="replace")


def encode_h3_bidi_prefix(session_id: int) -> bytes:
    return encode_varints(H3_FRAME_WEBTRANSPORT_STREAM, session_id)


def decode_h3_bidi_prefix(payload: bytes) -> tuple[int, bytes]:
    values = []
    offset = 0
    for _ in range(2):
        try:
            value, offset = decode_quic_varint(payload, offset)
        except (ProtocolError, ValueError) as exc:
            raise WebTransportWireError("malformed H3 WebTransport bidi prefix") from exc
        values.append(value)
    if values[0] != H3_FRAME_WEBTRANSPORT_STREAM:
        raise WebTransportWireError("missing H3 WT_STREAM frame prefix")
    return values[1], payload[offset:]


def encode_h3_unidi_prefix(session_id: int) -> bytes:
    return encode_varints(H3_STREAM_TYPE_WEBTRANSPORT, session_id)


def decode_h3_unidi_prefix(payload: bytes) -> tuple[int, bytes]:
    values = []
    offset = 0
    for _ in range(2):
        try:
            value, offset = decode_quic_varint(payload, offset)
        except (ProtocolError, ValueError) as exc:
            raise WebTransportWireError("malformed H3 WebTransport unidi prefix") from exc
        values.append(value)
    if values[0] != H3_STREAM_TYPE_WEBTRANSPORT:
        raise WebTransportWireError("missing H3 WT unidi stream type")
    return values[1], payload[offset:]


def encode_h3_datagram_payload(connect_stream_id: int, data: bytes) -> bytes:
    return encode_quic_varint(connect_stream_id // 4) + data


def decode_h3_datagram_payload(payload: bytes) -> tuple[int, bytes]:
    try:
        quarter_stream_id, offset = decode_quic_varint(payload, 0)
    except (ProtocolError, ValueError) as exc:
        raise WebTransportWireError("malformed H3 datagram payload") from exc
    return int(quarter_stream_id) * 4, payload[offset:]


def carrier_for_selection(transport: str, protocol: str) -> Carrier:
    normalized_transport = transport.lower()
    normalized_protocol = protocol.lower().replace("-", "_")
    if normalized_protocol in {"webtransport_h2", "webtransport_http2"}:
        if normalized_transport not in {"tcp", "tls"}:
            raise WebTransportWireError("WebTransport over HTTP/2 requires a TCP/TLS listener")
        return Carrier.H2
    if normalized_protocol in {"webtransport", "webtransport_h3", "webtransport_http3"}:
        if normalized_transport != "udp":
            raise WebTransportWireError("WebTransport over HTTP/3 requires a UDP listener")
        return Carrier.H3
    raise WebTransportWireError("unsupported WebTransport carrier selection")


def constant_registry_snapshot() -> dict[str, dict[str, int]]:
    return {
        "h2_settings": dict(H2_SETTINGS_REGISTRY),
        "h2_capsules": dict(H2_CAPSULE_REGISTRY),
        "h3_draft13": dict(H3_DRAFT13_REGISTRY),
    }


def _flow_from_request(request: ConnectRequest) -> WebTransportFlowController:
    if request.carrier is Carrier.H3:
        init = WebTransportInit.from_h3_settings(request.negotiated_settings)
    else:
        init = WebTransportInit.from_h2_settings_and_header(
            request.negotiated_settings,
            _header(request.headers, HEADER_WEBTRANSPORT_INIT),
        )
    return WebTransportFlowController(
        max_data=init.max_data,
        max_stream_data_uni=init.max_stream_data_uni,
        max_stream_data_bidi=init.max_stream_data_bidi,
        max_streams_uni=init.max_streams_uni,
        max_streams_bidi=init.max_streams_bidi,
    )


def _flow_control_enabled(request: ConnectRequest) -> bool:
    if request.carrier is Carrier.H3:
        return int(request.negotiated_settings.get(SETTING_WT_MAX_SESSIONS, 0)) > 1
    return True


def _header(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return str(value)
    return None


def _required_header(headers: Mapping[str, str], name: str) -> str:
    value = _header(headers, name)
    return "" if value is None else value


def _single_value(values: Sequence[int], context: str) -> int:
    if len(values) != 1:
        raise WebTransportWireError(f"{context} requires one integer")
    return values[0]


def _two_values(values: Sequence[int], context: str) -> tuple[int, int]:
    if len(values) != 2:
        raise WebTransportWireError(f"{context} requires two integers")
    return values[0], values[1]


def exporter_matches(left: bytes, right: bytes) -> bool:
    return compare_digest(left, right)
