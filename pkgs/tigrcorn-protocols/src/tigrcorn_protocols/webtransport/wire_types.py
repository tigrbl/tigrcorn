from __future__ import annotations


from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Mapping, Sequence

from tigrcorn_core.errors import ProtocolError


WEBTRANSPORT_UPGRADE_TOKEN = "webtransport"
HEADER_WT_AVAILABLE_PROTOCOLS = "wt-available-protocols"
HEADER_WT_PROTOCOL = "wt-protocol"
HEADER_WEBTRANSPORT_INIT = "webtransport-init"
HEADER_LEGACY_H3_DRAFT = "sec-webtransport-http3-draft"

SETTING_ENABLE_CONNECT_PROTOCOL = 0x08
SETTING_H3_DATAGRAM = 0x33
SETTING_ENABLE_WEBTRANSPORT_LEGACY = 0x2B603742
SETTING_WEBTRANSPORT_MAX_SESSIONS = 0x2B60
SETTING_WEBTRANSPORT_INITIAL_MAX_DATA = 0x2B61
SETTING_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_UNI = 0x2B62
SETTING_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_BIDI = 0x2B63
SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_UNI = 0x2B64
SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_BIDI = 0x2B65
SETTING_WT_MAX_SESSIONS = 0x14E9CD29
SETTING_WT_INITIAL_MAX_DATA = SETTING_WEBTRANSPORT_INITIAL_MAX_DATA
SETTING_WT_INITIAL_MAX_STREAMS_UNI = SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_UNI
SETTING_WT_INITIAL_MAX_STREAMS_BIDI = SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_BIDI

H3_FRAME_WEBTRANSPORT_STREAM = 0x41
H3_STREAM_TYPE_WEBTRANSPORT = 0x54
H3_ERROR_WT_APPLICATION_ERROR = 0x52E4A40FA8DB
H3_ERROR_WT_BUFFERED_STREAM_REJECTED = 0x3994BD84
H3_ERROR_WT_SESSION_GONE = 0x170D7B68

CAPSULE_DATAGRAM = 0x00
CAPSULE_WT_CLOSE_SESSION = 0x2843
CAPSULE_WT_DRAIN_SESSION = 0x78AE
CAPSULE_PADDING = 0x190B4D38
CAPSULE_WT_RESET_STREAM = 0x190B4D39
CAPSULE_WT_STOP_SENDING = 0x190B4D3A
CAPSULE_WT_STREAM = 0x190B4D3B
CAPSULE_WT_STREAM_FIN = 0x190B4D3C
CAPSULE_WT_MAX_DATA = 0x190B4D3D
CAPSULE_WT_MAX_STREAM_DATA = 0x190B4D3E
CAPSULE_WT_MAX_STREAMS_BIDI = 0x190B4D3F
CAPSULE_WT_MAX_STREAMS_UNI = 0x190B4D40
CAPSULE_WT_DATA_BLOCKED = 0x190B4D41
CAPSULE_WT_STREAM_DATA_BLOCKED = 0x190B4D42
CAPSULE_WT_STREAMS_BLOCKED_BIDI = 0x190B4D43
CAPSULE_WT_STREAMS_BLOCKED_UNI = 0x190B4D44

H2_SETTINGS_REGISTRY = {
    "SETTINGS_WEBTRANSPORT_MAX_SESSIONS": SETTING_WEBTRANSPORT_MAX_SESSIONS,
    "SETTINGS_WEBTRANSPORT_INITIAL_MAX_DATA": SETTING_WEBTRANSPORT_INITIAL_MAX_DATA,
    "SETTINGS_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_UNI": SETTING_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_UNI,
    "SETTINGS_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_BIDI": SETTING_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_BIDI,
    "SETTINGS_WEBTRANSPORT_INITIAL_MAX_STREAMS_UNI": SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_UNI,
    "SETTINGS_WEBTRANSPORT_INITIAL_MAX_STREAMS_BIDI": SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_BIDI,
}

H3_DRAFT13_REGISTRY = {
    "SETTINGS_WT_MAX_SESSIONS": SETTING_WT_MAX_SESSIONS,
    "SETTINGS_WT_INITIAL_MAX_DATA": SETTING_WT_INITIAL_MAX_DATA,
    "SETTINGS_WT_INITIAL_MAX_STREAMS_UNI": SETTING_WT_INITIAL_MAX_STREAMS_UNI,
    "SETTINGS_WT_INITIAL_MAX_STREAMS_BIDI": SETTING_WT_INITIAL_MAX_STREAMS_BIDI,
    "WT_STREAM_FRAME": H3_FRAME_WEBTRANSPORT_STREAM,
    "WT_UNIDI_STREAM_TYPE": H3_STREAM_TYPE_WEBTRANSPORT,
    "WT_APPLICATION_ERROR": H3_ERROR_WT_APPLICATION_ERROR,
    "WT_BUFFERED_STREAM_REJECTED": H3_ERROR_WT_BUFFERED_STREAM_REJECTED,
    "WT_SESSION_GONE": H3_ERROR_WT_SESSION_GONE,
    "WT_CLOSE_SESSION": CAPSULE_WT_CLOSE_SESSION,
    "WT_DRAIN_SESSION": CAPSULE_WT_DRAIN_SESSION,
    "WT_MAX_STREAMS_BIDI": CAPSULE_WT_MAX_STREAMS_BIDI,
    "WT_MAX_STREAMS_UNI": CAPSULE_WT_MAX_STREAMS_UNI,
    "WT_STREAMS_BLOCKED_BIDI": CAPSULE_WT_STREAMS_BLOCKED_BIDI,
    "WT_STREAMS_BLOCKED_UNI": CAPSULE_WT_STREAMS_BLOCKED_UNI,
    "WT_MAX_DATA": CAPSULE_WT_MAX_DATA,
    "WT_DATA_BLOCKED": CAPSULE_WT_DATA_BLOCKED,
}

H2_CAPSULE_REGISTRY = {
    "DATAGRAM": CAPSULE_DATAGRAM,
    "PADDING": CAPSULE_PADDING,
    "WT_RESET_STREAM": CAPSULE_WT_RESET_STREAM,
    "WT_STOP_SENDING": CAPSULE_WT_STOP_SENDING,
    "WT_STREAM": CAPSULE_WT_STREAM,
    "WT_STREAM_FIN": CAPSULE_WT_STREAM_FIN,
    "WT_MAX_DATA": CAPSULE_WT_MAX_DATA,
    "WT_MAX_STREAM_DATA": CAPSULE_WT_MAX_STREAM_DATA,
    "WT_MAX_STREAMS_BIDI": CAPSULE_WT_MAX_STREAMS_BIDI,
    "WT_MAX_STREAMS_UNI": CAPSULE_WT_MAX_STREAMS_UNI,
    "WT_DATA_BLOCKED": CAPSULE_WT_DATA_BLOCKED,
    "WT_STREAM_DATA_BLOCKED": CAPSULE_WT_STREAM_DATA_BLOCKED,
    "WT_STREAMS_BLOCKED_BIDI": CAPSULE_WT_STREAMS_BLOCKED_BIDI,
    "WT_STREAMS_BLOCKED_UNI": CAPSULE_WT_STREAMS_BLOCKED_UNI,
    "WT_CLOSE_SESSION": CAPSULE_WT_CLOSE_SESSION,
    "WT_DRAIN_SESSION": CAPSULE_WT_DRAIN_SESSION,
}


class Carrier(str, Enum):
    H2 = "h2"
    H3 = "h3"


class StreamDirection(str, Enum):
    BIDI = "bidi"
    UNI = "uni"


class SessionState(str, Enum):
    CONNECTING = "connecting"
    OPEN = "open"
    DRAINING = "draining"
    CLOSED = "closed"


class WebTransportWireError(ProtocolError):
    """Raised when draft WebTransport wire validation fails closed."""


@dataclass(frozen=True, slots=True)
class Capsule:
    capsule_type: int
    payload: bytes = b""

    def encode(self) -> bytes:
        from .wire_codec import encode_capsule
        return encode_capsule(self.capsule_type, self.payload)


@dataclass(frozen=True, slots=True)
class WebTransportInit:
    max_stream_data_uni: int = 0
    max_stream_data_bidi: int = 0
    max_streams_uni: int = 0
    max_streams_bidi: int = 0
    max_data: int = 0

    @classmethod
    def from_h2_settings_and_header(
        cls,
        settings: Mapping[int, int],
        header: str | None = None,
    ) -> "WebTransportInit":
        values = {
            "max_data": int(settings.get(SETTING_WEBTRANSPORT_INITIAL_MAX_DATA, 0)),
            "max_stream_data_uni": int(settings.get(SETTING_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_UNI, 0)),
            "max_stream_data_bidi": int(settings.get(SETTING_WEBTRANSPORT_INITIAL_MAX_STREAM_DATA_BIDI, 0)),
            "max_streams_uni": int(settings.get(SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_UNI, 0)),
            "max_streams_bidi": int(settings.get(SETTING_WEBTRANSPORT_INITIAL_MAX_STREAMS_BIDI, 0)),
        }
        if header:
            from .wire_codec import parse_webtransport_init_header
            for key, value in parse_webtransport_init_header(header).items():
                values[key] = max(values[key], value)
        return cls(**values)

    @classmethod
    def from_h3_settings(cls, settings: Mapping[int, int]) -> "WebTransportInit":
        return cls(
            max_data=int(settings.get(SETTING_WT_INITIAL_MAX_DATA, 0)),
            max_streams_uni=int(settings.get(SETTING_WT_INITIAL_MAX_STREAMS_UNI, 0)),
            max_streams_bidi=int(settings.get(SETTING_WT_INITIAL_MAX_STREAMS_BIDI, 0)),
        )


@dataclass(frozen=True, slots=True)
class ConnectRequest:
    stream_id: int
    headers: Mapping[str, str]
    carrier: Carrier
    negotiated_settings: Mapping[int, int]
    allowed_origins: Sequence[str] = ()
    selected_protocol: str | None = None

    @property
    def session_id(self) -> str:
        return str(self.stream_id)


@dataclass(frozen=True, slots=True)
class ConnectDecision:
    accepted: bool
    status: int
    reason: str
    session_id: str | None = None
    response_headers: tuple[tuple[str, str], ...] = ()


@dataclass(slots=True)
class WebTransportFlowController:
    max_data: int = 0
    max_stream_data_uni: int = 0
    max_stream_data_bidi: int = 0
    max_streams_uni: int = 0
    max_streams_bidi: int = 0
    data_sent: int = 0
    streams_opened_uni: int = 0
    streams_opened_bidi: int = 0
    stream_data_sent: dict[int, int] = field(default_factory=dict)

    def allow_data(self, amount: int) -> None:
        if amount < 0:
            raise WebTransportWireError("flow-control amount must be non-negative")
        if self.max_data and self.data_sent + amount > self.max_data:
            raise WebTransportWireError("WT_MAX_DATA exceeded")
        self.data_sent += amount

    def allow_stream_data(self, stream_id: int, direction: StreamDirection, amount: int) -> None:
        if amount < 0:
            raise WebTransportWireError("flow-control amount must be non-negative")
        limit = self.max_stream_data_uni if direction is StreamDirection.UNI else self.max_stream_data_bidi
        current = self.stream_data_sent.get(stream_id, 0)
        if limit and current + amount > limit:
            raise WebTransportWireError("WT_MAX_STREAM_DATA exceeded")
        self.stream_data_sent[stream_id] = current + amount
        self.allow_data(amount)

    def open_stream(self, direction: StreamDirection) -> int:
        if direction is StreamDirection.UNI:
            if self.max_streams_uni and self.streams_opened_uni >= self.max_streams_uni:
                raise WebTransportWireError("WT_MAX_STREAMS uni exceeded")
            self.streams_opened_uni += 1
            return self.streams_opened_uni - 1
        if self.max_streams_bidi and self.streams_opened_bidi >= self.max_streams_bidi:
            raise WebTransportWireError("WT_MAX_STREAMS bidi exceeded")
        self.streams_opened_bidi += 1
        return self.streams_opened_bidi - 1

    def apply_flow_control_capsule(self, capsule: Capsule) -> None:
        from .wire_codec import decode_varints, _single_value, _two_values
        try:
            values = list(decode_varints(capsule.payload))
        except (ProtocolError, ValueError) as exc:
            raise WebTransportWireError("malformed flow-control capsule") from exc
        if capsule.capsule_type == CAPSULE_WT_MAX_DATA:
            self.max_data = _single_value(values, "WT_MAX_DATA")
            return
        if capsule.capsule_type == CAPSULE_WT_MAX_STREAM_DATA:
            stream_id, limit = _two_values(values, "WT_MAX_STREAM_DATA")
            self.stream_data_sent.setdefault(stream_id, 0)
            if stream_id & 1:
                self.max_stream_data_uni = max(self.max_stream_data_uni, limit)
            else:
                self.max_stream_data_bidi = max(self.max_stream_data_bidi, limit)
            return
        if capsule.capsule_type == CAPSULE_WT_MAX_STREAMS_UNI:
            self.max_streams_uni = _single_value(values, "WT_MAX_STREAMS_UNI")
            return
        if capsule.capsule_type == CAPSULE_WT_MAX_STREAMS_BIDI:
            self.max_streams_bidi = _single_value(values, "WT_MAX_STREAMS_BIDI")
            return
        if capsule.capsule_type == CAPSULE_WT_DATA_BLOCKED:
            _single_value(values, "WT_DATA_BLOCKED")
            return
        if capsule.capsule_type == CAPSULE_WT_STREAM_DATA_BLOCKED:
            _two_values(values, "WT_STREAM_DATA_BLOCKED")
            return
        if capsule.capsule_type == CAPSULE_WT_STREAMS_BLOCKED_BIDI:
            _single_value(values, "WT_STREAMS_BLOCKED_BIDI")
            return
        if capsule.capsule_type == CAPSULE_WT_STREAMS_BLOCKED_UNI:
            _single_value(values, "WT_STREAMS_BLOCKED_UNI")
            return
        raise WebTransportWireError(f"unsupported flow-control capsule {capsule.capsule_type:#x}")


@dataclass(slots=True)
class WebTransportSession:
    session_id: str
    carrier: Carrier
    connect_stream_id: int
    origin: str | None
    path: str
    selected_protocol: str | None = None
    flow: WebTransportFlowController = field(default_factory=WebTransportFlowController)
    flow_control_enabled: bool = True
    state: SessionState = SessionState.OPEN
    streams: dict[int, StreamDirection] = field(default_factory=dict)
    datagrams: list[bytes] = field(default_factory=list)
    close_code: int | None = None
    close_reason: str = ""

    def ensure_open(self) -> None:
        if self.state is SessionState.CLOSED:
            raise WebTransportWireError("WebTransport session is closed")

    def ensure_accepting_traffic(self) -> None:
        self.ensure_open()
        if self.state is SessionState.DRAINING:
            raise WebTransportWireError("WebTransport session is draining")


@dataclass(slots=True)
class BufferedItem:
    session_id: str
    kind: str
    payload: bytes


KeyingMaterialExporter = Callable[[str, bytes, int], bytes]
