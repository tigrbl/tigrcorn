"""RFC 10024 X25519MLKEM768 key shares backed by cryptography."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from .alerts import AlertDescription, TlsAlertError
from .utils import _raise_tls
from .imports import x25519

try:
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives.asymmetric import mlkem
except ImportError:  # Older cryptography releases still support the classical groups.
    mlkem = None

_MLKEM_PUBLIC_KEY_SIZE = 1184
_MLKEM_CIPHERTEXT_SIZE = 1088
_X25519_PUBLIC_KEY_SIZE = 32


@cache
def _hybrid_group_available() -> bool:
    if mlkem is None:
        return False
    try:
        mlkem.MLKEM768PrivateKey.generate()
    except UnsupportedAlgorithm:
        return False
    return True


@dataclass(frozen=True, slots=True)
class _HybridClientKey:
    kem: mlkem.MLKEM768PrivateKey
    ecdhe: x25519.X25519PrivateKey


def _hybrid_client_share() -> tuple[_HybridClientKey, bytes]:
    kem = mlkem.MLKEM768PrivateKey.generate()
    ecdhe = x25519.X25519PrivateKey.generate()
    return _HybridClientKey(kem, ecdhe), (
        kem.public_key().public_bytes_raw() + ecdhe.public_key().public_bytes_raw()
    )


def _hybrid_server_share(client_share: bytes) -> tuple[bytes, bytes]:
    if len(client_share) != _MLKEM_PUBLIC_KEY_SIZE + _X25519_PUBLIC_KEY_SIZE:
        _raise_tls(AlertDescription.ILLEGAL_PARAMETER, 'invalid X25519MLKEM768 client share length')
    ecdhe = x25519.X25519PrivateKey.generate()
    try:
        peer_ecdhe = x25519.X25519PublicKey.from_public_bytes(client_share[_MLKEM_PUBLIC_KEY_SIZE:])
        ecdhe_secret = ecdhe.exchange(peer_ecdhe)
        peer_kem = mlkem.MLKEM768PublicKey.from_public_bytes(client_share[:_MLKEM_PUBLIC_KEY_SIZE])
        kem_secret, ciphertext = peer_kem.encapsulate()
    except ValueError:
        _raise_tls(AlertDescription.ILLEGAL_PARAMETER, 'invalid X25519MLKEM768 client share')
    return ciphertext + ecdhe.public_key().public_bytes_raw(), kem_secret + ecdhe_secret


def _hybrid_client_secret(key: object, server_share: bytes) -> bytes:
    if not isinstance(key, _HybridClientKey):
        _raise_tls(AlertDescription.INTERNAL_ERROR, 'X25519MLKEM768 client key is unavailable')
    if len(server_share) != _MLKEM_CIPHERTEXT_SIZE + _X25519_PUBLIC_KEY_SIZE:
        _raise_tls(AlertDescription.ILLEGAL_PARAMETER, 'invalid X25519MLKEM768 server share length')
    try:
        peer_ecdhe = x25519.X25519PublicKey.from_public_bytes(server_share[_MLKEM_CIPHERTEXT_SIZE:])
        ecdhe_secret = key.ecdhe.exchange(peer_ecdhe)
    except ValueError:
        _raise_tls(AlertDescription.ILLEGAL_PARAMETER, 'invalid X25519MLKEM768 server X25519 share')
    try:
        kem_secret = key.kem.decapsulate(server_share[:_MLKEM_CIPHERTEXT_SIZE])
    except Exception as exc:
        raise TlsAlertError(AlertDescription.INTERNAL_ERROR, 'ML-KEM-768 decapsulation failed') from exc
    return kem_secret + ecdhe_secret
