"""Initial packet hot paths must preserve wire behavior and session isolation."""

from types import SimpleNamespace

import pytest

from tigrcorn_transports.quic.connection.core import QuicConnection
from tigrcorn_transports.quic.connection import receive
from tigrcorn_transports.quic.connection.imports import (
    FRAME_PADDING, FRAME_PING, PACKET_SPACE_INITIAL, QuicCryptoFrame,
)


def test_default_secret_is_random_and_not_derived_from_the_cid():
    first = QuicConnection(local_cid=b"wire-cid")
    second = QuicConnection(local_cid=b"wire-cid")
    assert len(first.secret) == len(second.secret) == 32
    assert first.secret != second.secret


@pytest.mark.parametrize("empty_secret", [b"", bytearray(), memoryview(b"")])
def test_empty_secret_is_rejected(empty_secret):
    with pytest.raises(ValueError, match="must not be empty"):
        QuicConnection(secret=empty_secret)


def test_explicit_secret_preserves_peer_keys_with_separate_security_domains():
    client = QuicConnection(is_client=True, secret=b"shared", local_cid=b"client")
    server = QuicConnection(is_client=False, secret=b"shared", local_cid=b"server")
    client_domains = {
        client._token_secret,
        client._stateless_reset_secret,
        client._non_tls_traffic_secret,
    }
    assert len(client_domains) == 3
    assert client._token_secret == server._token_secret
    assert client._stateless_reset_secret == server._stateless_reset_secret
    assert client._non_tls_traffic_secret == server._non_tls_traffic_secret
    assert client._stateless_reset_token(b"connection-id") == server._stateless_reset_token(b"connection-id")
    assert client.client_1rtt_keys == server.client_1rtt_keys
    assert client.server_1rtt_keys == server.server_1rtt_keys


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


def test_outbound_flights_preserve_exact_bytes_and_boundaries():
    from tigrcorn_transports.quic.tls_adapter import split_encoded_flights

    def message(tag, data):
        return bytes([tag]) + len(data).to_bytes(3, "big") + data

    hello = message(1, b"abc") + message(2, b"def")
    handshake = message(8, b"extensions") + message(20, b"finished")
    ticket = message(4, b"ticket")
    flights = split_encoded_flights(hello + handshake + ticket)
    assert [(f.packet_space, f.data) for f in flights] == [
        ("initial", hello), ("handshake", handshake), ("application", ticket)
    ]
    assert split_encoded_flights(b"") == []
    for bad in (hello[:-1], hello + b"x", ticket[:3]):
        with pytest.raises(ValueError):
            split_encoded_flights(bad)


@pytest.mark.parametrize("size", [1, 38, 39, 40, 63, 64, 1100, 16383, 16384])
@pytest.mark.parametrize("token", [b"", b"x" * 64])
def test_initial_wire_size_matches_encoded_packet(size, token):
    c = QuicConnection(is_client=False, remote_cid=b"peer", max_datagram_size=32768)
    frame = QuicCryptoFrame(offset=63, data=b"a" * size)
    expected = c._packet_wire_size(packet_space=PACKET_SPACE_INITIAL, frames=[frame], token=token)
    assert len(c._encode_initial([frame], token=token)) == expected


@pytest.mark.parametrize("budget", [63, 64, 65, 66, 16384, 16385, 16386, 16387, 16388, 2**30+4])
def test_varint_capacity_is_exact(budget):
    from tigrcorn_transports.quic.connection.packet_setup import _capacity, _width
    from tigrcorn_core.utils.bytes import encode_quic_varint

    n = _capacity(budget)
    assert _width(n) == len(encode_quic_varint(n))
    assert n + _width(n) <= budget < n + 1 + _width(n+1)


@pytest.mark.parametrize("offset", [0, 63, 64, 16384])
def test_stream_capacity_matches_short_packet(offset):
    from tigrcorn_transports.quic.connection.imports import QuicStreamFrame
    c = QuicConnection(is_client=True, secret=b"test")
    n = c._stream_capacity(1200, 64, offset)
    raw = c._encode_short([QuicStreamFrame(stream_id=64, offset=offset, data=b"x"*n, fin=True)])
    assert len(raw) == 1200


def test_provisional_keys_are_lazy_and_negotiated_keys_are_installed_once(monkeypatch):
    from tigrcorn_transports.quic.connection.imports import ProtocolError
    c = QuicConnection(is_client=True)
    assert c._client_application_secret is None
    driver = SimpleNamespace(_client_handshake_secret=b"c", _server_handshake_secret=b"s", traffic_secrets=None)
    c.handshake_driver = driver
    with pytest.raises(ProtocolError):
        _ = c.client_1rtt_keys
    calls = []

    def derive(secret, *, stage):
        calls.append((secret, stage))
        return SimpleNamespace(secret=secret)

    monkeypatch.setattr(c, "_update_local_transport_parameters", lambda: None)
    monkeypatch.setattr(c, "_derive_tls_packet_protection_keys", derive)
    c._refresh_tls_key_material()
    driver.traffic_secrets = SimpleNamespace(
        client_handshake_secret=b"c", server_handshake_secret=b"s",
        client_early_secret=None, client_application_secret=b"ca", server_application_secret=b"sa",
    )
    c._refresh_tls_key_material()
    c._refresh_tls_key_material()
    assert calls == [(b"c","handshake"), (b"s","handshake"), (b"ca","application"), (b"sa","application")]
    assert c.client_1rtt_keys.secret == b"ca"


@pytest.mark.parametrize("value", [0, 63, 64, 16383, 16384, 2**30, 2**62-1])
@pytest.mark.parametrize("fin", [False, True])
def test_wire_backend_frame_equivalence(value, fin):
    from tigrcorn_transports.quic.streams import codec as quic
    from tigrcorn_protocols.http3 import codec as h3
    from tigrcorn_transports.quic.connection.send_encoding import _short_header
    from tigrcorn_transports.quic.packets import QuicShortHeaderPacket

    frame = quic.QuicStreamFrame(value, value, fin, b"body")
    crypto = quic.QuicCryptoFrame(value, b"crypto")
    for codec, args in ((quic, (frame,)), (quic, (crypto,)), (h3, (value, b"request"))):
        data = b"x" + codec._python_encode(*args)
        assert codec.encode_frame(*args) == data[1:]
        assert codec.decode_frame(data+b"tail", 1) == codec._python_decode(data+b"tail", 1)
        for end in range(1, len(data)):
            with pytest.raises(Exception) as expected:
                codec._python_decode(data[:end], 1)
            with pytest.raises(type(expected.value)) as actual:
                codec.decode_frame(data[:end], 1)
            assert actual.value.args == expected.value.args
    for width in range(1, 5):
        number = bytes(width)
        assert _short_header(b"cid", number, fin, True) == QuicShortHeaderPacket(
            b"cid", number, key_phase=fin, spin_bit=True
        ).header_bytes()


def test_wire_provider_config(monkeypatch):
    import tigrcorn_core.native as native
    assert native.wire_backend("python") is None
    with pytest.raises(ValueError):
        native.wire_backend("other")
    monkeypatch.setattr(native, "import_module", lambda name: SimpleNamespace(ABI_VERSION=0))
    with pytest.raises(RuntimeError):
        native.wire_backend("rust")


def test_implicit_length_stream_consumes_remainder():
    from tigrcorn_transports.quic.streams import codec
    for kind in (8, 9, 12, 13):
        data = bytes([kind, 3, 5, 0, 1])
        assert codec.decode_frame(data) == codec._python_decode(data)
