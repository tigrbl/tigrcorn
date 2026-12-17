import pytest

from tigrcorn_security.tls13.handshake.certificates import generate_self_signed_certificate
from tigrcorn_security.tls13.handshake.driver import QuicTlsHandshakeDriver
from tigrcorn_security.tls13.handshake.alerts import TlsAlertError


def test_sni_selection_rotation_and_rejection(tmp_path):
    default, key = generate_self_signed_certificate("main.example")
    cert_path, key_path = tmp_path / "chain.pem", tmp_path / "key.pem"

    def handshake(host, expected):
        server = QuicTlsHandshakeDriver(
            is_client=False, certificate_pem=default, private_key_pem=key,
            sni_certificates={"alias.example": (str(cert_path), str(key_path))},
        )
        client = QuicTlsHandshakeDriver(
            is_client=True, server_name=host, trusted_certificates=(expected,)
        )
        server.receive(client.receive(server.receive(client.initiate())))
        assert server.complete and client.complete
        assert client.peer_certificate_pem == expected
        return server

    primary = handshake("main.example", default)
    with pytest.raises(TlsAlertError):
        handshake("alias.example", default)
    for _ in range(2):
        alias, alias_key = generate_self_signed_certificate("alias.example")
        cert_path.write_bytes(alias)
        key_path.write_bytes(alias_key)
        selected = handshake("alias.example", alias)
        assert selected.server_name == "alias.example"
        assert selected._ticket_key != primary._ticket_key
    key_path.write_bytes(key)
    with pytest.raises(TlsAlertError):
        handshake("alias.example", alias)
    cert_path.write_bytes(default)
    with pytest.raises(TlsAlertError):
        handshake("alias.example", default)


def test_quic_sni_cli(tmp_path):
    import json
    from unittest.mock import patch
    from tigrcorn.cli import main

    entries = {"a.example": ["a.pem", "a.key"], "b.example": ["b.pem", "b.key"]}
    config = tmp_path / "aliases.json"
    config.write_text(json.dumps({"quic": {"sni_certificates": entries}}))
    with patch("tigrcorn.cli.run_config") as run:
        assert main([
            "tests.fixtures_pkg.appmod:app", "--transport", "udp", "--http", "3",
            "--protocol", "webtransport", "--ssl-certfile", "main.pem",
            "--ssl-keyfile", "main.key", "--config", str(config),
        ]) == 0
    assert run.call_args.args[0].quic.sni_certificates == entries
