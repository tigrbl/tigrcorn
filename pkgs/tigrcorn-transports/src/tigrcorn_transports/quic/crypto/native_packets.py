"""Optional packet protection for the pinned aioquic extension ABI."""

from importlib.metadata import version

from tigrcorn_core.errors import ProtocolError
from . import packets

if version("aioquic") != "1.3.0":
    raise ImportError("TIGRCORN_QUIC_CRYPTO=aioquic requires aioquic==1.3.0")

from aioquic._crypto import AEAD, CryptoError, HeaderProtection

# The extension has fixed buffers and expects the caller to validate samples.
_MAX_PACKET = 1500
_GCM = {16: b"aes-128-gcm", 32: b"aes-256-gcm"}
_ECB = {16: b"aes-128-ecb", 32: b"aes-256-ecb"}


def _contexts(keys):
    # Contexts belong to one connection key generation. Never cache keys globally.
    ctx = keys._codec
    if ctx is None or ctx[0] is not keys.key or ctx[1] is not keys.iv or ctx[2] is not keys.hp:
        if len(keys.iv) != 12 or len(keys.key) not in _GCM or len(keys.hp) not in _ECB:
            raise ValueError("unsupported QUIC traffic key size")
        aead = AEAD(_GCM[len(keys.key)], keys.key, keys.iv)
        hp = HeaderProtection(_ECB[len(keys.hp)], keys.hp)
        ctx = keys._codec = (keys.key, keys.iv, keys.hp, aead, hp)
    return ctx


def protect_quic_packet(header, plaintext, *, packet_number, pn_offset, keys):
    size = len(header) + len(plaintext) + 16
    if (pn_offset < 1 or not header or len(header) != pn_offset + (header[0] & 3) + 1
            or pn_offset + 20 > size):
        raise ProtocolError("invalid QUIC header or protection sample")
    if size > _MAX_PACKET:
        return packets.protect_quic_packet(header, plaintext, packet_number=packet_number,
                                           pn_offset=pn_offset, keys=keys)
    ctx = _contexts(keys)
    return ctx[4].apply(header, ctx[3].encrypt(plaintext, header, packet_number))


def unprotect_quic_packet(packet, *, pn_offset, keys, largest_pn=-1):
    if pn_offset < 1 or pn_offset + 20 > len(packet):
        raise ProtocolError("invalid QUIC header protection sample")
    if len(packet) > _MAX_PACKET:
        return packets.unprotect_quic_packet(packet, pn_offset=pn_offset, keys=keys, largest_pn=largest_pn)
    ctx = _contexts(keys)
    try:
        header, truncated = ctx[4].remove(packet, pn_offset)
        bits = 8 * (len(header) - pn_offset)
        number = packets.reconstruct_packet_number(truncated, bits, largest_pn)
        return header, number, ctx[3].decrypt(packet[len(header):], header, number)
    except CryptoError as exc:
        raise ProtocolError("QUIC packet authentication failed") from exc
