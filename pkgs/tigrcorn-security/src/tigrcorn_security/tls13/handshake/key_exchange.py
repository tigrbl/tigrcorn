from __future__ import annotations

from .imports import *
from .alerts import *
from .utils import *
from .hybrid import PROFILES, _hybrid_client_secret, _hybrid_client_share, _hybrid_group_available


def _enabled_key_share_groups(groups=None) -> tuple[int, ...]:
    if groups is not None:
        selected = tuple(groups)
        if not selected or len(set(selected)) != len(selected):
            raise ValueError("expected distinct TLS named groups")
        for group in selected:
            if group not in SUPPORTED_GROUPS and (group not in PROFILES or not _hybrid_group_available(group)):
                raise ValueError(f"unsupported or unavailable TLS group: {group}")
        return selected
    if _hybrid_group_available():
        return (GROUP_X25519MLKEM768, *SUPPORTED_GROUPS)
    return SUPPORTED_GROUPS


def _generate_client_key_share(group: int) -> tuple[object, bytes]:
    if group in PROFILES:
        return _hybrid_client_share(group)
    return _generate_key_share(group)


def _derive_client_shared_secret(private_key: object, group: int, peer_key_exchange: bytes) -> bytes:
    if group in PROFILES:
        return _hybrid_client_secret(private_key, peer_key_exchange, group)
    return _derive_shared_secret(private_key, group, peer_key_exchange)

def _generate_key_share(group: int) -> tuple[object, bytes]:
    if group == GROUP_X25519:
        private_key = x25519.X25519PrivateKey.generate()
        public_key = private_key.public_key().public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        )
        return private_key, public_key
    if group == GROUP_SECP256R1:
        private_key = ec.generate_private_key(ec.SECP256R1())
        public_key = private_key.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        return private_key, public_key
    raise ValueError(f'unsupported TLS key share group: {group}')



def _derive_shared_secret(private_key: object, group: int, peer_key_exchange: bytes) -> bytes:
    try:
        if group == GROUP_X25519:
            if not isinstance(private_key, x25519.X25519PrivateKey):
                _raise_tls(AlertDescription.INTERNAL_ERROR, 'x25519 key share state is unavailable')
            peer_public = x25519.X25519PublicKey.from_public_bytes(peer_key_exchange)
            return private_key.exchange(peer_public)
        if group == GROUP_SECP256R1:
            if not isinstance(private_key, ec.EllipticCurvePrivateKey):
                _raise_tls(AlertDescription.INTERNAL_ERROR, 'secp256r1 key share state is unavailable')
            peer_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), peer_key_exchange)
            return private_key.exchange(ec.ECDH(), peer_public)
    except TlsAlertError:
        raise
    except Exception:  # pragma: no cover - crypto backend specifics vary.
        _raise_tls(AlertDescription.ILLEGAL_PARAMETER, 'peer key share could not be processed')
    _raise_tls(AlertDescription.ILLEGAL_PARAMETER, 'unsupported TLS key share group')



def _preferred_supported_group(
    *, enabled_groups: Sequence[int], supported_groups: Sequence[int]
) -> int | None:
    return next((group for group in enabled_groups if group in supported_groups), None)


def _select_cipher_suite(offered: Sequence[int], supported: Sequence[int]) -> int | None:
    for cipher_suite in supported:
        if cipher_suite in offered:
            return cipher_suite
    return None

__all__ = [name for name in globals() if not name.startswith('__')]
