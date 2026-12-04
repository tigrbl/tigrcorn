"""Protect RFC 10024 hybrid negotiation and fallback in the shared TLS driver."""
import pytest

from tigrcorn_security.tls13 import GROUP_SECP256R1, GROUP_X25519, GROUP_X25519MLKEM768
from tigrcorn_security.tls13.handshake import QuicTlsHandshakeDriver, TlsAlertError
from tigrcorn_security.tls13.handshake import key_exchange
from tigrcorn_security.tls13.handshake.hybrid import (
    _hybrid_client_secret,
    _hybrid_client_share,
    _hybrid_group_available,
    _hybrid_server_share,
)

pytestmark = pytest.mark.skipif(not _hybrid_group_available(), reason="ML-KEM backend unavailable")


@pytest.mark.parametrize("transport_mode", ["stream", "quic"])
@pytest.mark.parametrize("classical_peer", [None, "client", "server"])
def test_shared_handshake_selects_hybrid_or_classical(
    monkeypatch, transport_mode, classical_peer,
):
    with monkeypatch.context() as policy:
        if classical_peer == "server":
            policy.setattr(key_exchange, "_hybrid_group_available", lambda: False)
        server = QuicTlsHandshakeDriver(is_client=False, transport_mode=transport_mode)
    with monkeypatch.context() as policy:
        if classical_peer == "client":
            policy.setattr(key_exchange, "_hybrid_group_available", lambda: False)
        client = QuicTlsHandshakeDriver(
            is_client=True, trusted_certificates=[server.certificate_pem],
            transport_mode=transport_mode,
        )
    server.receive(client.receive(server.receive(client.initiate())))
    expected_group = GROUP_X25519 if classical_peer else GROUP_X25519MLKEM768
    assert client.complete and server.complete
    assert client._local_key_share_group == server._local_key_share_group == expected_group
    assert client.traffic_secrets == server.traffic_secrets


def test_hybrid_rejects_bad_key_share_lengths_and_invalid_public_keys():
    state, client_share = _hybrid_client_share()
    server_share, shared_secret = _hybrid_server_share(client_share)
    assert len(client_share) == 1216
    assert len(server_share) == 1120
    assert len(shared_secret) == 64
    assert _hybrid_client_secret(state, server_share) == shared_secret

    for bad_client_share in (
        client_share[:-1],
        b"\xff" * 1184 + client_share[-32:],
        client_share[:-32] + bytes(32),
    ):
        with pytest.raises(TlsAlertError) as caught:
            _hybrid_server_share(bad_client_share)
        assert caught.value.description == 47

    for bad_server_share in (server_share[:-1], server_share[:-32] + bytes(32)):
        with pytest.raises(TlsAlertError) as caught:
            _hybrid_client_secret(state, bad_server_share)
        assert caught.value.description == 47


def test_hybrid_client_can_retry_with_a_classical_share():
    server = QuicTlsHandshakeDriver(is_client=False)
    server._enabled_key_share_groups = (GROUP_SECP256R1,)
    client = QuicTlsHandshakeDriver(
        is_client=True, trusted_certificates=[server.certificate_pem],
    )
    retry = server.receive(client.initiate())
    retry_share = client.receive(retry)
    server.receive(client.receive(server.receive(retry_share)))
    assert client.complete and server.complete
    assert client._local_key_share_group == server._local_key_share_group == GROUP_SECP256R1
    assert client.traffic_secrets == server.traffic_secrets
