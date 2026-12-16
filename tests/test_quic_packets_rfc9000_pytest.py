
import pytest
from tigrcorn.transports.quic.packets import (
    QuicLongHeaderPacket,
    QuicLongHeaderType,
    QuicRetryPacket,
    QuicShortHeaderPacket,
    QuicStatelessResetPacket,
    QuicVersionNegotiationPacket,
    decode_packet,
    parse_stateless_reset,
)



def test_initial_long_header_roundtrip():
    packet = QuicLongHeaderPacket(
        packet_type=QuicLongHeaderType.INITIAL,
        version=1,
        destination_connection_id=b'clientcid',
        source_connection_id=b'servercid',
        token=b'token',
        packet_number=b'\x12\x34',
        payload=b'hello-world',
    )
    decoded = decode_packet(packet.encode())
    assert isinstance(decoded, QuicLongHeaderPacket)
    assert isinstance(decoded, QuicLongHeaderPacket)
    assert decoded.packet_type == QuicLongHeaderType.INITIAL
    assert decoded.destination_connection_id == b'clientcid'
    assert decoded.source_connection_id == b'servercid'
    assert decoded.token == b'token'
    assert decoded.packet_number == b'\x12\x34'
    assert decoded.payload == b'hello-world'
    assert decoded.pn_offset == packet.pn_offset
def test_short_header_roundtrip():
    packet = QuicShortHeaderPacket(
        destination_connection_id=b'12345678',
        packet_number=b'\x01\x02',
        payload=b'abc',
        key_phase=True,
        spin_bit=True,
    )
    decoded = decode_packet(packet.encode(), destination_connection_id_length=8)
    assert isinstance(decoded, QuicShortHeaderPacket)
    assert isinstance(decoded, QuicShortHeaderPacket)
    assert decoded.destination_connection_id == b'12345678'
    assert decoded.packet_number == b'\x01\x02'
    assert decoded.payload == b'abc'
    assert decoded.key_phase
    assert decoded.spin_bit
def test_version_negotiation_roundtrip():
    packet = QuicVersionNegotiationPacket(
        destination_connection_id=b'cidA',
        source_connection_id=b'cidB',
        supported_versions=[1, 0x709A50C4],
    )
    decoded = decode_packet(packet.encode())
    assert isinstance(decoded, QuicVersionNegotiationPacket)
    assert isinstance(decoded, QuicVersionNegotiationPacket)
    assert decoded.destination_connection_id == b'cidA'
    assert decoded.source_connection_id == b'cidB'
    assert decoded.supported_versions == [1, 0x709A50C4]
def test_retry_roundtrip_and_validation():
    original_dcid = bytes.fromhex('8394c8f03e515708')
    packet = QuicRetryPacket(
        version=1,
        destination_connection_id=b'',
        source_connection_id=bytes.fromhex('f067a5502a4262b5'),
        token=b'token',
    )
    encoded = packet.encode(original_destination_connection_id=original_dcid)
    decoded = decode_packet(encoded)
    assert isinstance(decoded, QuicRetryPacket)
    assert isinstance(decoded, QuicRetryPacket)
    assert decoded.token == b'token'
    assert decoded.validate(original_destination_connection_id=original_dcid)
def test_stateless_reset_parse():
    token = b'0123456789abcdef'
    packet = QuicStatelessResetPacket(stateless_reset_token=token, unpredictable_bits=b'xxxxx')
    parsed = parse_stateless_reset(packet.encode(), expected_token=token)
    assert parsed.stateless_reset_token == token
    assert parsed.unpredictable_bits == b'xxxxx'


@pytest.mark.parametrize("kind", list(QuicLongHeaderType)[:3])
@pytest.mark.parametrize("size", [0, 43, 44, 45, 1157, 1201, 16363, 16364])
@pytest.mark.parametrize("token_size", [0, 64, 1109])
def test_protected_header_vectors(kind, size, token_size):
    from tigrcorn_transports.quic.connection.send_encoding import _long_header, _python_long_header

    token = bytes(token_size) if kind == 0 else b""
    args = (kind, 1, b"destination", b"source", b"abcd", token, size)
    for minimum in (0, 1200):
        header, padding = _long_header(*args, minimum)
        assert (header, padding) == _python_long_header(*args, minimum)
        packet = QuicLongHeaderPacket(*args[:5], bytes(size + padding + 16), token)
        assert header == packet.header_bytes()
        assert len(header) - 4 == packet.pn_offset
        assert len(header) + size + padding + 16 >= minimum
        if padding:
            packet.payload = packet.payload[:-1]
            assert len(packet.header_bytes()) + len(packet.payload) < minimum


@pytest.mark.parametrize("width", [1, 2, 3, 4])
@pytest.mark.parametrize("key_size", [16, 32])
def test_selected_packet_backend_matches_portable_vectors(width, key_size):
    from tigrcorn_core.errors import ProtocolError
    from tigrcorn_transports.quic.crypto import packets
    from tigrcorn_transports.quic.crypto.keys import QuicPacketProtectionKeys
    from tigrcorn_transports.quic.connection.imports import protect_quic_packet, unprotect_quic_packet

    keys = QuicPacketProtectionKeys(b"", b"k" * key_size, b"v" * 12, b"h" * key_size)
    number = (1 << (8 * width)) - 2
    header = bytes([0x40 + width - 1]) + b"abcdefgh" + number.to_bytes(width, "big")
    params = dict(pn_offset=9, keys=keys)
    for size in (32, 1500 - len(header) - 16, 1501):
        body = bytes(size)
        raw = protect_quic_packet(header, body, packet_number=number, **params)
        assert raw == packets.protect_quic_packet(header, body, packet_number=number, **params)
        assert unprotect_quic_packet(raw, largest_pn=number - 1, **params) == (header, number, body)
        with pytest.raises(ProtocolError):
            unprotect_quic_packet(raw[:-1] + bytes([raw[-1] ^ 1]), largest_pn=number - 1, **params)
    with pytest.raises(ProtocolError):
        unprotect_quic_packet(raw[:28], **params)
