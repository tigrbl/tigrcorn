"""Connection-local Initial keys and sizing for handshake fragments."""
from __future__ import annotations

from .imports import *


def _width(value: int) -> int:
    if not 0 <= value < 1 << 62:
        raise ValueError("value outside QUIC varint range")
    if value < 64:
        return 1
    if value < 16384:
        return 2
    return 4 if value < 1 << 30 else 8


def _capacity(budget: int) -> int:
    """Maximum length whose bytes and length prefix fit the budget."""
    if budget <= 64:
        return budget - 1
    if budget <= 16385:
        return budget - 2
    if budget <= (1 << 30) + 3:
        return max(16383, budget - 4)
    return max((1 << 30) - 1, budget - 8)


def _frame_size(frame):
    if type(frame) is QuicCryptoFrame:
        return 1 + _width(frame.offset) + _width(len(frame.data)) + len(frame.data)
    if type(frame) is QuicStreamFrame:
        return (1 + _width(frame.stream_id) + (_width(frame.offset) if frame.offset else 0)
                + _width(len(frame.data)) + len(frame.data))
    if type(frame) is QuicDatagramFrame:
        return 1 + _width(len(frame.data)) + len(frame.data)
    return len(encode_frame(frame))


class QuicPacketSetupMixin:
    def _keys_for_initial_id(self, connection_id: bytes):
        # Only the current Initial destination ID is eligible. Retry can
        # change it. Never retain a peer-controlled collection of old IDs.
        cached = self._initial_key_pair
        if cached is None or cached[0] != connection_id or cached[1] != self.version:
            cached = (bytes(connection_id), self.version, derive_initial_packet_protection_keys(connection_id))
            self._initial_key_pair = cached
        return cached[2]

    def _initial_keys(self, *, destination_connection_id: bytes | None = None) -> tuple[QuicPacketProtectionKeys, QuicPacketProtectionKeys]:
        if destination_connection_id is not None:
            connection_id = destination_connection_id
        elif self.is_client:
            connection_id = self.remote_cid or self._original_destination_connection_id or self.local_cid
        else:
            connection_id = self._retry_source_connection_id or self.local_cid or self._original_destination_connection_id or self.remote_cid
        return self._keys_for_initial_id(connection_id)

    def _recv_initial_keys(self, packet: QuicLongHeaderPacket) -> tuple[QuicPacketProtectionKeys, QuicPacketProtectionKeys]:
        if self.is_client:
            connection_id = self.remote_cid or self._retry_source_connection_id or self._original_destination_connection_id or packet.source_connection_id
        else:
            connection_id = packet.destination_connection_id
        return self._keys_for_initial_id(connection_id)

    def _header_prefix_size(self, space, token=None):
        destination = self.remote_cid or self.local_cid
        if space == PACKET_SPACE_APPLICATION:
            return 1 + len(destination)
        size = 7 + len(destination) + len(self.local_cid)
        if space == PACKET_SPACE_INITIAL:
            length = len(self._retry_token if token is None else token)
            size += _width(length) + length
        elif space not in (PACKET_SPACE_HANDSHAKE, PACKET_SPACE_ZERO_RTT):
            raise KeyError(space)
        return size

    def _packet_wire_size(self, *, packet_space, frames, token=None) -> int:
        # The encoder uses a four-byte packet number and a 16-byte tag.
        protected = 4 + 16 + sum(_frame_size(frame) for frame in frames)
        size = self._header_prefix_size(packet_space, token) + protected
        if packet_space != PACKET_SPACE_APPLICATION:
            size += _width(protected)
        if packet_space == PACKET_SPACE_INITIAL and self.is_client:
            return max(size, _MIN_INITIAL_DATAGRAM_SIZE)
        return size

    def _crypto_chunk_size(self, *, packet_space: str, offset: int, remaining: bytes) -> int:
        if not remaining:
            return 0
        budget = self._effective_send_datagram_size()
        available = budget - self._header_prefix_size(packet_space)
        if packet_space != PACKET_SPACE_APPLICATION:
            available = _capacity(available)
        available = _capacity(available - 4 - 16 - 1 - _width(offset))
        if available <= 0 or (self.is_client and packet_space == PACKET_SPACE_INITIAL
                              and budget < _MIN_INITIAL_DATAGRAM_SIZE):
            raise ProtocolError("effective UDP payload ceiling cannot carry a QUIC CRYPTO frame")
        return min(len(remaining), available)

    def _stream_capacity(self, budget, stream_id, offset):
        header = self._header_prefix_size(PACKET_SPACE_APPLICATION)
        fields = 1 + _width(stream_id) + (_width(offset) if offset else 0)
        return _capacity(budget - header - 4 - 16 - fields)

    def _ensure_application_keys(self):
        """Only the explicit non-TLS transport needs provisional 1-RTT material."""
        if self._client_application_secret is not None:
            return
        if self.handshake_driver is not None:
            raise ProtocolError("application packet protection keys are not available")
        client = derive_secret(self._non_tls_traffic_secret, b"client 1rtt")
        server = derive_secret(self._non_tls_traffic_secret, b"server 1rtt")
        self.client_1rtt_keys = derive_quic_packet_protection_keys(client)
        self.server_1rtt_keys = derive_quic_packet_protection_keys(server)
        self._client_application_secret = client
        self._server_application_secret = server

    @property
    def client_1rtt_keys(self):
        if self._client_keys is None:
            self._ensure_application_keys()
        return self._client_keys

    @client_1rtt_keys.setter
    def client_1rtt_keys(self, keys):
        self._client_keys = keys

    @property
    def server_1rtt_keys(self):
        if self._server_keys is None:
            self._ensure_application_keys()
        return self._server_keys

    @server_1rtt_keys.setter
    def server_1rtt_keys(self, keys):
        self._server_keys = keys
