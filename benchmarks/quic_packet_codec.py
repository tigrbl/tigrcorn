"""Compare packet protection with aioquic 1.3.0 native primitives, outside production."""
from os import urandom
from statistics import median
from timeit import repeat

from aioquic._crypto import AEAD, HeaderProtection
from tigrcorn_transports.quic.crypto.keys import QuicPacketProtectionKeys
from tigrcorn_transports.quic.crypto.packets import protect_quic_packet, unprotect_quic_packet, reconstruct_packet_number


def main():
    keys = QuicPacketProtectionKeys(b"", urandom(16), urandom(12), urandom(16))
    aead = AEAD(b"aes-128-gcm", keys.key, keys.iv)
    hp = HeaderProtection(b"aes-128-ecb", keys.hp)
    prefix = b"@abcdefgh"
    offset = len(prefix)
    payload = urandom(1024)

    def current(header, number):
        return protect_quic_packet(header, payload, packet_number=number, pn_offset=offset, keys=keys)

    def native(header, number):
        return hp.apply(header, aead.encrypt(payload, header, number))

    def decode(packet):
        header, number = hp.remove(packet, offset)
        number = reconstruct_packet_number(number, 8 * (len(header) - offset), -1)
        return header, number, aead.decrypt(packet[len(header):], header, number)

    header = prefix + bytes([1])
    packet = current(header, 1)
    assert packet == native(header, 1)
    assert decode(packet) == unprotect_quic_packet(packet, pn_offset=offset, keys=keys)
    for n in range(2, 128):
        sample = prefix + bytes([n])
        encoded = current(sample, n)
        assert native(sample, n) == encoded
        assert decode(encoded) == (sample, n, payload)
    for name, fn in (
        ("current seal", lambda: current(header, 1)),
        ("native seal", lambda: native(header, 1)),
        ("current open", lambda: unprotect_quic_packet(packet, pn_offset=offset, keys=keys)),
        ("native open", lambda: decode(packet)),
    ):
        print(name, round(median(repeat(fn, number=5000, repeat=7))*200, 3), "us")


if __name__ == "__main__":
    main()
