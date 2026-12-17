"""RFC 10024 hybrid and optional standalone FIPS 203 TLS key shares."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from ..extensions import (
    GROUP_X25519MLKEM768,
    GROUP_SECP256R1MLKEM768,
    GROUP_SECP384R1MLKEM1024,
    GROUP_MLKEM512,
    GROUP_MLKEM768,
    GROUP_MLKEM1024,
)
from .alerts import AlertDescription, TlsAlertError
from .utils import _raise_tls
from .imports import x25519, ec, serialization

try:
    from cryptography.hazmat.primitives.asymmetric import mlkem
except ImportError:
    mlkem = None

try:
    from pqcrypto.kem import ml_kem_512
except ImportError:
    ml_kem_512 = None


@dataclass(frozen=True, slots=True)
class Profile:
    level: int
    curve_bytes: int = 0

    def join(self, kem, classical):
        # Only the X25519 profile puts the KEM component first.
        return kem + classical if self.curve_bytes == 32 else classical + kem

    def split(self, share, server=False):
        size = {512: (800, 768), 768: (1184, 1088), 1024: (1568, 1568)}[self.level][
            server
        ]
        if len(share) != size + self.curve_bytes:
            _raise_tls(
                AlertDescription.ILLEGAL_PARAMETER, "invalid TLS KEM share length"
            )
        if self.curve_bytes == 32:
            return share[:size], share[size:]
        return share[-size:], share[:-size]

    def classical(self):
        if not self.curve_bytes:
            return None, b""
        if self.curve_bytes == 32:
            key = x25519.X25519PrivateKey.generate()
            return key, key.public_key().public_bytes_raw()
        curve = ec.SECP256R1() if self.curve_bytes == 65 else ec.SECP384R1()
        key = ec.generate_private_key(curve)
        return key, key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )

    def exchange(self, key, peer):
        if not self.curve_bytes:
            return b""
        if self.curve_bytes == 32:
            return key.exchange(x25519.X25519PublicKey.from_public_bytes(peer))
        if peer[0] != 4:
            raise ValueError("expected uncompressed point")
        point = ec.EllipticCurvePublicKey.from_encoded_point(key.curve, peer)
        return key.exchange(ec.ECDH(), point)

    def generate(self):
        if self.level == 512:
            public, private = ml_kem_512.keygen()
            return private, public
        private = getattr(mlkem, f"MLKEM{self.level}PrivateKey").generate()
        return private, private.public_key().public_bytes_raw()

    def encapsulate(self, public):
        if self.level == 512:
            # FIPS 203 section 7.2 modulus check before passing to the backend.
            for offset in range(0, len(public) - 32, 3):
                pair = int.from_bytes(public[offset : offset + 3], "little")
                if pair & 4095 >= 3329 or pair >> 12 >= 3329:
                    raise ValueError("non-canonical encapsulation key")
            ct, secret = ml_kem_512.encaps(public)
            return secret, ct
        cls = getattr(mlkem, f"MLKEM{self.level}PublicKey")
        return cls.from_public_bytes(public).encapsulate()


PROFILES = {
    GROUP_X25519MLKEM768: Profile(768, 32),
    GROUP_SECP256R1MLKEM768: Profile(768, 65),
    GROUP_SECP384R1MLKEM1024: Profile(1024, 97),
    GROUP_MLKEM512: Profile(512),
    GROUP_MLKEM768: Profile(768),
    GROUP_MLKEM1024: Profile(1024),
}


@cache
def _hybrid_group_available(group=GROUP_X25519MLKEM768):
    try:
        profile = PROFILES[group]
        profile.generate()
        profile.classical()
    except (AttributeError, ValueError, RuntimeError, NotImplementedError):
        return False
    except Exception as exc:
        from cryptography.exceptions import UnsupportedAlgorithm

        if not isinstance(exc, UnsupportedAlgorithm):
            raise
        return False
    return True


@dataclass(frozen=True, slots=True, repr=False)
class _HybridClientKey:
    kem: object
    ecdhe: object
    group: int


def _hybrid_client_share(group=GROUP_X25519MLKEM768):
    profile = PROFILES[group]
    kem, public = profile.generate()
    key, classical = profile.classical()
    return _HybridClientKey(kem, key, group), profile.join(public, classical)


def _hybrid_server_share(client_share, group=GROUP_X25519MLKEM768):
    profile = PROFILES[group]
    public, peer = profile.split(client_share)
    key, classical = profile.classical()
    try:
        exchange = profile.exchange(key, peer)
        secret, ct = profile.encapsulate(public)
    except ValueError:
        _raise_tls(AlertDescription.ILLEGAL_PARAMETER, "invalid client key share")
    return profile.join(ct, classical), profile.join(secret, exchange)


def _hybrid_client_secret(key, server_share, group=GROUP_X25519MLKEM768):
    if not isinstance(key, _HybridClientKey) or key.group != group:
        _raise_tls(AlertDescription.INTERNAL_ERROR, "TLS KEM private state unavailable")
    profile = PROFILES[group]
    ct, peer = profile.split(server_share, server=True)
    try:
        exchange = profile.exchange(key.ecdhe, peer)
    except ValueError:
        _raise_tls(AlertDescription.ILLEGAL_PARAMETER, "invalid server key share")
    try:
        secret = (
            ml_kem_512.decaps(key.kem, ct)
            if profile.level == 512
            else key.kem.decapsulate(ct)
        )
    except Exception as exc:
        raise TlsAlertError(
            AlertDescription.INTERNAL_ERROR, "ML-KEM decapsulation failed"
        ) from exc
    return profile.join(secret, exchange)
