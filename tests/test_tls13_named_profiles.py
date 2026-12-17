import pytest
from tigrcorn_security.tls13.handshake import QuicTlsHandshakeDriver, TlsAlertError
from tigrcorn_security.tls13.handshake.hybrid import (
    _hybrid_client_secret,
    _hybrid_client_share,
    _hybrid_group_available,
    _hybrid_server_share,
)


@pytest.mark.parametrize("mode", ["stream", "quic"])
@pytest.mark.parametrize(
    "group,client_size,server_size,secret_size",
    [
        (4588, 1216, 1120, 64),
        (4587, 1249, 1153, 64),
        (4589, 1665, 1665, 80),
        (512, 800, 768, 32),
        (513, 1184, 1088, 32),
        (514, 1568, 1568, 32),
    ],
)
def test_named_groups(group, client_size, server_size, secret_size, mode):
    if not _hybrid_group_available(group):
        pytest.skip("backend unavailable")
    key, offer = _hybrid_client_share(group)
    reply, secret = _hybrid_server_share(offer, group)
    assert (len(offer), len(reply), len(secret)) == (
        client_size,
        server_size,
        secret_size,
    )
    if group in (4587, 4589):
        assert offer[0] == reply[0] == 4
    assert _hybrid_client_secret(key, reply, group) == secret
    with pytest.raises(TlsAlertError):
        _hybrid_server_share(offer[:-1], group)
    with pytest.raises(TlsAlertError):
        _hybrid_server_share(bytes([255]) * len(offer), group)
    with pytest.raises(TlsAlertError):
        _hybrid_client_secret(key, reply[:-1], group)
    options = dict(transport_mode=mode, named_groups=[group])
    server = QuicTlsHandshakeDriver(is_client=False, **options)
    client = QuicTlsHandshakeDriver(
        is_client=True, trusted_certificates=[server.certificate_pem], **options
    )
    server.receive(client.receive(server.receive(client.initiate())))
    assert client.negotiated_group == server.negotiated_group == group
    assert client.traffic_secrets == server.traffic_secrets


def test_default_and_invalid_groups():
    default = QuicTlsHandshakeDriver(is_client=True)
    assert not set(default.enabled_groups).intersection({512, 513, 514})
    for groups in ([], [25497], [29, 29]):
        with pytest.raises(ValueError):
            QuicTlsHandshakeDriver(is_client=True, named_groups=groups)


def test_listener_groups():
    from pathlib import Path
    from tigrcorn_config.load import build_config
    from tigrcorn_security.tls.context import build_server_ssl_context

    certs = Path(__file__).parent / "fixtures_certs"
    config = build_config(
        ssl_certfile=str(certs / "interop-localhost-cert.pem"),
        ssl_keyfile=str(certs / "interop-localhost-key.pem"),
        ssl_named_groups=(29, 23),
    )
    assert build_server_ssl_context(config.listeners[0]).named_groups == (29, 23)
