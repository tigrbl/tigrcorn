"""Initial packet hot paths must preserve wire behavior and session isolation."""

from types import SimpleNamespace

import pytest

from tigrcorn_transports.quic.connection.core import QuicConnection
from tigrcorn_transports.quic.connection import receive
from tigrcorn_transports.quic.connection.imports import (
    FRAME_PADDING, FRAME_PING, PACKET_SPACE_INITIAL, QuicCryptoFrame,
)


def test_initial_material_is_local_and_follows_destination():
    first = QuicConnection(is_client=True)
    second = QuicConnection(is_client=True)
    original = first._initial_keys(destination_connection_id=b"original")
    assert first._initial_keys(destination_connection_id=b"original") is original
    assert second._initial_keys(destination_connection_id=b"original") is not original
    assert first._initial_keys(destination_connection_id=b"retry") != original
    assert first._initial_keys(destination_connection_id=b"original") == original


def test_padding_does_not_consume_following_frames(monkeypatch):
    client = QuicConnection(is_client=True)
    server = QuicConnection(is_client=False)
    validate = receive.validate_frame_for_packet_space
    seen = []

    def record(frame, *args, **kwargs):
        seen.append(frame)
        return validate(frame, *args, **kwargs)

    monkeypatch.setattr(receive, "validate_frame_for_packet_space", record)
    frames = [FRAME_PADDING] * 100 + [FRAME_PING] + [FRAME_PADDING] * 250 + [FRAME_PING]
    packet = client.send_frames(frames, packet_space=PACKET_SPACE_INITIAL)
    events = server.receive_datagram(packet)
    assert sum(event.kind == "ping" for event in events) == 2
    assert seen.count(FRAME_PADDING) <= 3


@pytest.mark.parametrize("length", [1, 63, 64, 1100, 1180, 1200, 16000])
@pytest.mark.parametrize("client", [True, False])
def test_crypto_fragment_is_maximal(length, client):
    connection = QuicConnection(is_client=client)
    data = b"x" * length
    def size(n):
        return connection._packet_wire_size(
            packet_space=PACKET_SPACE_INITIAL,
            frames=[QuicCryptoFrame(offset=64, data=data[:n])],
        )
    n = connection._crypto_chunk_size(packet_space=PACKET_SPACE_INITIAL, offset=64, remaining=data)
    budget = connection._effective_send_datagram_size()
    assert size(n) <= budget
    assert n == length or size(n + 1) > budget


def test_listener_context_tracks_rotation_and_does_not_share_policy(tmp_path, monkeypatch):
    from tigrcorn_protocols.http3.handler import lifecycle

    cert = tmp_path / "cert"
    cert.write_bytes(b"first")
    listener = SimpleNamespace(ssl_certfile=cert, ssl_keyfile=None, ssl_ca_certs=None)
    handler = lifecycle.HTTP3LifecycleMixin()
    handler.listener = listener
    handler._tls_context = handler._tls_stamp = None
    monkeypatch.setattr(lifecycle, "build_server_ssl_context", lambda listener: object())
    original = handler._listener_tls_context()
    assert handler._listener_tls_context() is original
    cert.write_bytes(b"second")
    assert handler._listener_tls_context() is not original
    listener.ocsp_mode = "required"
    assert handler._listener_tls_context() is not handler._listener_tls_context()
