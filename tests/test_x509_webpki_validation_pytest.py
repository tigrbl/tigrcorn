from __future__ import annotations

import threading
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509 import ocsp
from cryptography.x509.oid import (
    AuthorityInformationAccessOID,
    ExtendedKeyUsageOID,
    NameOID,
)

from tigrcorn.errors import ProtocolError
from tigrcorn.security.tls import (
    CertificateValidationPolicy,
    RevocationFetchPolicy,
    RevocationMaterial,
    RevocationMode,
    verify_certificate_chain,
)
from tigrcorn.transports.quic.handshake import generate_self_signed_certificate


_NOW = datetime.now(timezone.utc)


@dataclass(slots=True)
class _ResponseSpec:
    body: bytes
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)


class _RevocationRequestHandler(BaseHTTPRequestHandler):
    server_version = "tigrcorn-test-revocation"
    sys_version = ""

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch()

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch()

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        return

    def _dispatch(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length else b""
        self.server.request_counts[(self.command, self.path)] += 1
        self.server.requests.append(
            (self.command, self.path, body, dict(self.headers.items()))
        )
        spec = self.server.responses.get((self.command, self.path))
        if spec is None:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")
            return
        self.send_response(spec.status)
        for key, value in spec.headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(spec.body)))
        self.end_headers()
        self.wfile.write(spec.body)


class _RevocationHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, responses: dict[tuple[str, str], _ResponseSpec]) -> None:
        super().__init__(("127.0.0.1", 0), _RevocationRequestHandler)
        self.responses = responses
        self.request_counts: Counter[tuple[str, str]] = Counter()
        self.requests: list[tuple[str, str, bytes, dict[str, str]]] = []

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.server_port}{path}"

    def count(self, method: str, path: str) -> int:
        return self.request_counts[(method, path)]


@contextmanager
def revocation_http_server(responses: dict[tuple[str, str], _ResponseSpec]):
    server = _RevocationHTTPServer(responses)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


from tests.fixtures_pkg.webpki_factory import CertificateFactory

def _pem(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def _der_ocsp(response: ocsp.OCSPResponse) -> bytes:
    return response.public_bytes(serialization.Encoding.DER)


def _der_crl(crl: x509.CertificateRevocationList) -> bytes:
    return crl.public_bytes(serialization.Encoding.DER)


def test_accepts_directly_trusted_self_signed_leaf_with_san_and_key_identifiers() -> None:
    cert_pem, _key_pem = generate_self_signed_certificate("server.example")
    leaf = verify_certificate_chain([cert_pem], [cert_pem], server_name="server.example")
    assert leaf.subject.rfc4514_string() == "CN=server.example"


def test_rejects_server_certificate_without_subject_alt_name() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA")
    leaf, _leaf_key = factory.make_server_leaf(
        "server.example", issuer_cert=root, issuer_key=root_key
    )
    with pytest.raises(ProtocolError, match="subjectAltName"):
        verify_certificate_chain([_pem(leaf)], [_pem(root)], server_name="server.example")


def test_rejects_path_length_violation() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA", path_length=0)
    intermediate, intermediate_key = factory.make_ca(
        "Intermediate CA", issuer_cert=root, issuer_key=root_key, path_length=0
    )
    leaf, _leaf_key = factory.make_server_leaf(
        "service.example",
        issuer_cert=intermediate,
        issuer_key=intermediate_key,
        san_dns=("service.example",),
    )
    with pytest.raises(ProtocolError, match="chain verification failed"):
        verify_certificate_chain(
            [_pem(leaf), _pem(intermediate)],
            [_pem(root)],
            server_name="service.example",
        )


def test_rejects_name_constraints_violation() -> None:
    factory = CertificateFactory()
    constraints = x509.NameConstraints(
        permitted_subtrees=[x509.DNSName("allowed.example")], excluded_subtrees=None
    )
    root, root_key = factory.make_ca("Root CA", name_constraints=constraints)
    leaf, _leaf_key = factory.make_server_leaf(
        "service.example",
        issuer_cert=root,
        issuer_key=root_key,
        san_dns=("service.example",),
    )
    with pytest.raises(ProtocolError, match="chain verification failed"):
        verify_certificate_chain([_pem(leaf)], [_pem(root)], server_name="service.example")


def test_rejects_revoked_leaf_when_crl_is_present() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA")
    leaf, _leaf_key = factory.make_server_leaf(
        "service.example",
        issuer_cert=root,
        issuer_key=root_key,
        san_dns=("service.example",),
    )
    crl = factory.make_crl(root, root_key, revoked_serials=(leaf.serial_number,))
    policy = CertificateValidationPolicy(
        revocation_mode=RevocationMode.REQUIRE,
        revocation_material=RevocationMaterial(crls=(crl,)),
    )
    with pytest.raises(ProtocolError, match="revoked"):
        verify_certificate_chain(
            [_pem(leaf)], [_pem(root)], server_name="service.example", policy=policy
        )


def test_requires_revocation_evidence_when_policy_requires_it() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA")
    leaf, _leaf_key = factory.make_server_leaf(
        "service.example",
        issuer_cert=root,
        issuer_key=root_key,
        san_dns=("service.example",),
    )
    policy = CertificateValidationPolicy(revocation_mode=RevocationMode.REQUIRE)
    with pytest.raises(ProtocolError, match="revocation"):
        verify_certificate_chain(
            [_pem(leaf)], [_pem(root)], server_name="service.example", policy=policy
        )


def test_fetches_ocsp_from_aia_and_reuses_cache() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA")
    policy = CertificateValidationPolicy(revocation_mode=RevocationMode.REQUIRE)
    assert policy.revocation_fetch_policy is not None
    with revocation_http_server({}) as server:
        leaf, _leaf_key = factory.make_server_leaf(
            "service.example",
            issuer_cert=root,
            issuer_key=root_key,
            san_dns=("service.example",),
            ocsp_uris=(server.url("/ocsp"),),
        )
        response = factory.make_ocsp_response(
            leaf,
            root,
            root_key,
            next_update=_NOW + timedelta(minutes=30),
        )
        server.responses[("POST", "/ocsp")] = _ResponseSpec(
            body=_der_ocsp(response),
            headers={
                "Content-Type": "application/ocsp-response",
                "Cache-Control": "max-age=600",
            },
        )
        verified = verify_certificate_chain(
            [_pem(leaf)], [_pem(root)], server_name="service.example", policy=policy
        )
        assert verified.serial_number == leaf.serial_number
        assert server.count("POST", "/ocsp") == 1
    verified = verify_certificate_chain(
        [_pem(leaf)], [_pem(root)], server_name="service.example", policy=policy
    )
    assert verified.serial_number == leaf.serial_number
    assert len(policy.revocation_fetch_policy.cache) == 1


def test_fetches_crl_from_distribution_point() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA")
    with revocation_http_server({}) as server:
        leaf, _leaf_key = factory.make_server_leaf(
            "service.example",
            issuer_cert=root,
            issuer_key=root_key,
            san_dns=("service.example",),
            crl_uris=(server.url("/root.crl"),),
        )
        crl = factory.make_crl(root, root_key, revoked_serials=())
        server.responses[("GET", "/root.crl")] = _ResponseSpec(
            body=_der_crl(crl),
            headers={"Content-Type": "application/pkix-crl"},
        )
        policy = CertificateValidationPolicy(revocation_mode=RevocationMode.REQUIRE)
        verified = verify_certificate_chain(
            [_pem(leaf)], [_pem(root)], server_name="service.example", policy=policy
        )
        assert verified.serial_number == leaf.serial_number
        assert server.count("GET", "/root.crl") == 1


def test_soft_fail_allows_unreachable_online_revocation_source() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA")
    leaf, _leaf_key = factory.make_server_leaf(
        "service.example",
        issuer_cert=root,
        issuer_key=root_key,
        san_dns=("service.example",),
        ocsp_uris=("http://127.0.0.1:9/unreachable",),
    )
    policy = CertificateValidationPolicy(
        revocation_mode=RevocationMode.SOFT_FAIL,
        revocation_fetch_policy=RevocationFetchPolicy(timeout_seconds=0.25),
    )
    verified = verify_certificate_chain(
        [_pem(leaf)], [_pem(root)], server_name="service.example", policy=policy
    )
    assert verified.serial_number == leaf.serial_number


def test_require_mode_rejects_stale_ocsp_response() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA")
    with revocation_http_server({}) as server:
        leaf, _leaf_key = factory.make_server_leaf(
            "service.example",
            issuer_cert=root,
            issuer_key=root_key,
            san_dns=("service.example",),
            ocsp_uris=(server.url("/stale-ocsp"),),
        )
        stale_response = factory.make_ocsp_response(
            leaf,
            root,
            root_key,
            next_update=_NOW - timedelta(hours=1),
            this_update=_NOW - timedelta(days=1),
        )
        server.responses[("POST", "/stale-ocsp")] = _ResponseSpec(
            body=_der_ocsp(stale_response),
            headers={"Content-Type": "application/ocsp-response"},
        )
        policy = CertificateValidationPolicy(revocation_mode=RevocationMode.REQUIRE)
        with pytest.raises(
            ProtocolError, match="revocation status could not be established"
        ):
            verify_certificate_chain(
                [_pem(leaf)],
                [_pem(root)],
                server_name="service.example",
                policy=policy,
            )


def test_require_mode_surfaces_fetch_failure_context() -> None:
    factory = CertificateFactory()
    root, root_key = factory.make_ca("Root CA")
    leaf, _leaf_key = factory.make_server_leaf(
        "service.example",
        issuer_cert=root,
        issuer_key=root_key,
        san_dns=("service.example",),
        crl_uris=("http://127.0.0.1:9/missing.crl",),
    )
    policy = CertificateValidationPolicy(
        revocation_mode=RevocationMode.REQUIRE,
        revocation_fetch_policy=RevocationFetchPolicy(timeout_seconds=0.25),
    )
    with pytest.raises(ProtocolError, match="CRL http://127.0.0.1:9/missing.crl"):
        verify_certificate_chain(
            [_pem(leaf)], [_pem(root)], server_name="service.example", policy=policy
        )
