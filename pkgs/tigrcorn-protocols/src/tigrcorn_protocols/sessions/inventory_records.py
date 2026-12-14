from __future__ import annotations

from dataclasses import dataclass, field
from time import monotonic
from typing import Any



ConnectionState = str
ProtocolSessionState = str


def peer_id_from_address(address: str | None) -> str:
    if not address:
        return "peer:unknown"
    return f"peer:addr:{address}"


@dataclass(slots=True)
class PeerIdentity:
    peer_id: str
    kind: str = "address"
    address: str | None = None
    connection_ids: set[str] = field(default_factory=set)
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "connection_ids": sorted(self.connection_ids),
            "kind": self.kind,
            "metadata": _jsonable(self.metadata),
            "peer_id": self.peer_id,
        }


@dataclass(slots=True)
class ConnectionRecord:
    connection_id: str
    transport: str
    protocols: tuple[str, ...]
    listener_id: str
    peer_id: str
    remote_address: str | None = None
    local_address: str | None = None
    opened_at: float = field(default_factory=monotonic)
    closed_at: float | None = None
    state: ConnectionState = "open"
    counters: dict[str, int] = field(default_factory=dict)
    security: dict[str, Any] = field(default_factory=dict)
    session_ids: set[str] = field(default_factory=set)

    def as_dict(self) -> dict[str, Any]:
        return {
            "closed_at": self.closed_at,
            "connection_id": self.connection_id,
            "counters": {key: self.counters[key] for key in sorted(self.counters)},
            "listener_id": self.listener_id,
            "local_address": self.local_address,
            "opened_at": self.opened_at,
            "peer_id": self.peer_id,
            "protocols": sorted(self.protocols),
            "remote_address": self.remote_address,
            "security": _jsonable(self.security),
            "session_ids": sorted(self.session_ids),
            "state": self.state,
            "transport": self.transport,
        }


@dataclass(slots=True)
class ProtocolSessionRecord:
    session_id: str
    connection_id: str
    kind: str
    state: ProtocolSessionState = "open"
    stream_ids: set[str] = field(default_factory=set)
    counters: dict[str, int] = field(default_factory=dict)
    close_reason: str | None = None
    opened_at: float = field(default_factory=monotonic)
    closed_at: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "closed_at": self.closed_at,
            "close_reason": self.close_reason,
            "connection_id": self.connection_id,
            "counters": {key: self.counters[key] for key in sorted(self.counters)},
            "kind": self.kind,
            "metadata": _jsonable(self.metadata),
            "opened_at": self.opened_at,
            "session_id": self.session_id,
            "state": self.state,
            "stream_ids": sorted(self.stream_ids),
        }


def _jsonable(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, set):
        return sorted(_jsonable(item) for item in value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in sorted(value.items(), key=lambda item: str(item[0]))}
    return value
