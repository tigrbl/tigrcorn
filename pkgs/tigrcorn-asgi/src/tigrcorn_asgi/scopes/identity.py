"""Projection of connection and request identities assigned by protocol owners."""

from functools import cache


@cache
def _connection_type():
    """Load the optional Python contract only for a real connection."""
    try:
        from tigr_asgi_contract.transport_identity import BoundConnection
    except ImportError:  # Older contracts support only the plain v1 mapping.
        return None
    return BoundConnection


def bind_connection(connection_id):
    if not connection_id:
        return connection_id
    factory = _connection_type()
    return factory(connection_id) if factory is not None else connection_id


TRANSPORT_IDENTITY_EXTENSION = "tigr.transport_identity"


def transport_identity(
    connection_id,
    *,
    request_id: str | None = None,
    transport_session_id: str | None = None,
    http_stream_id: int | None = None,
) -> dict:
    if connection_id is None:
        return {}
    if not isinstance(connection_id, str) and type(connection_id) is _connection_type():
        if request_id is not None and transport_session_id is None:
            return {TRANSPORT_IDENTITY_EXTENSION: connection_id.request(request_id, http_stream_id)}
        connection_id = connection_id.connection_id
    payload = {"version": 1, "connection_id": connection_id}
    if request_id is not None:
        payload["request_id"] = request_id
    if transport_session_id is not None:
        payload["transport_session_id"] = transport_session_id
    if http_stream_id is not None:
        payload["http_stream_id"] = str(http_stream_id)
    return {TRANSPORT_IDENTITY_EXTENSION: payload}


def stream_request_id(connection_id: str | None, stream_id: int) -> str | None:
    if connection_id is None:
        return None
    return f"{connection_id}:request:{stream_id}"
