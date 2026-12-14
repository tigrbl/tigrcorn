from __future__ import annotations

from dataclasses import dataclass

from tigrcorn_security.tls13.messages import (
    Certificate,
    CertificateVerify,
    ClientHello,
    EncryptedExtensions,
    Finished,
    HandshakeMessage,
    HandshakeType,
    NewSessionTicket,
    ServerHello,
    decode_handshake_messages,
)

PACKET_SPACE_INITIAL = 'initial'
PACKET_SPACE_HANDSHAKE = 'handshake'
PACKET_SPACE_APPLICATION = 'application'
PACKET_SPACE_ZERO_RTT = '0rtt'


@dataclass(slots=True)
class QuicTlsFlight:
    packet_space: str
    data: bytes



def message_packet_space(message: HandshakeMessage) -> str:
    if isinstance(message, ClientHello):
        return PACKET_SPACE_INITIAL
    if isinstance(message, ServerHello):
        return PACKET_SPACE_INITIAL
    if isinstance(message, NewSessionTicket):
        return PACKET_SPACE_APPLICATION
    if isinstance(message, (EncryptedExtensions, Certificate, CertificateVerify, Finished)):
        return PACKET_SPACE_HANDSHAKE
    return PACKET_SPACE_HANDSHAKE



def split_handshake_flights(data: bytes) -> list[QuicTlsFlight]:
    flights: list[QuicTlsFlight] = []
    current_space: str | None = None
    payload = bytearray()
    for message in decode_handshake_messages(data):
        encoded = message.encode()
        packet_space = message_packet_space(message)
        if current_space is None:
            current_space = packet_space
        elif current_space != packet_space:
            flights.append(QuicTlsFlight(packet_space=current_space, data=bytes(payload)))
            payload.clear()
            current_space = packet_space
        payload.extend(encoded)
    if current_space is not None and payload:
        flights.append(QuicTlsFlight(packet_space=current_space, data=bytes(payload)))
    return flights


def split_encoded_flights(data: bytes) -> list[QuicTlsFlight]:
    """Group locally generated TLS messages without re-encoding the transcript."""
    flights = []
    start = offset = 0
    space = None
    while offset < len(data):
        if len(data) - offset < 4:
            raise ValueError("truncated TLS handshake header")
        kind = data[offset]
        end = offset + 4 + int.from_bytes(data[offset + 1:offset + 4], "big")
        if end > len(data):
            raise ValueError("truncated TLS handshake body")
        if kind in (HandshakeType.CLIENT_HELLO, HandshakeType.SERVER_HELLO):
            current = PACKET_SPACE_INITIAL
        elif kind == HandshakeType.NEW_SESSION_TICKET:
            current = PACKET_SPACE_APPLICATION
        else:
            current = PACKET_SPACE_HANDSHAKE
        if space is not None and space != current:
            flights.append(QuicTlsFlight(space, data[start:offset]))
            start = offset
        offset, space = end, current
    if space is not None:
        flights.append(QuicTlsFlight(space, data[start:offset]))
    return flights
