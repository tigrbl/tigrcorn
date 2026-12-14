"""Connection-local Initial keys and sizing for handshake fragments."""
from __future__ import annotations

from .imports import *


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

    def _packet_wire_size(
        self,
        *,
        packet_space: str,
        frames: list[object],
        token: bytes | None = None,
    ) -> int:
        destination_connection_id = self.remote_cid or self.local_cid
        plaintext_length = sum(len(encode_frame(frame)) for frame in frames)
        protected_payload_length = plaintext_length + 16
        packet_number = self._space_state(packet_space).send.to_bytes(4, 'big')
        if packet_space == PACKET_SPACE_APPLICATION:
            packet = QuicShortHeaderPacket(
                destination_connection_id=destination_connection_id,
                packet_number=packet_number,
                payload=b'\x00' * protected_payload_length,
                key_phase=bool(self._send_key_phase),
            )
            return len(packet.header_bytes()) + protected_payload_length
        packet_type = {
            PACKET_SPACE_INITIAL: QuicLongHeaderType.INITIAL,
            PACKET_SPACE_HANDSHAKE: QuicLongHeaderType.HANDSHAKE,
            PACKET_SPACE_ZERO_RTT: QuicLongHeaderType.ZERO_RTT,
        }[packet_space]
        packet = QuicLongHeaderPacket(
            packet_type=packet_type,
            version=self.version,
            destination_connection_id=destination_connection_id,
            source_connection_id=self.local_cid,
            packet_number=packet_number,
            payload=b'\x00' * protected_payload_length,
            token=(self._retry_token if token is None else token) if packet_space == PACKET_SPACE_INITIAL else b'',
        )
        wire_size = len(packet.header_bytes()) + protected_payload_length
        if packet_space == PACKET_SPACE_INITIAL and self.is_client:
            wire_size = max(wire_size, _MIN_INITIAL_DATAGRAM_SIZE)
        return wire_size

    def _crypto_chunk_size(self, *, packet_space: str, offset: int, remaining: bytes) -> int:
        budget = self._effective_send_datagram_size()
        low, high = 0, min(len(remaining), budget)
        # Try the complete fragment first. For a split, subtract measured
        # header overhead and verify again at the new varint width.
        if high:
            size = self._packet_wire_size(
                packet_space=packet_space,
                frames=[QuicCryptoFrame(offset=offset, data=remaining[:high])],
            )
            if size <= budget:
                return high
            candidate = high - (size - budget)
            if candidate > 0:
                size = self._packet_wire_size(
                    packet_space=packet_space,
                    frames=[QuicCryptoFrame(offset=offset, data=remaining[:candidate])],
                )
                if size == budget and not (
                    self.is_client and packet_space == PACKET_SPACE_INITIAL
                    and budget == _MIN_INITIAL_DATAGRAM_SIZE
                ):
                    return candidate
                if size <= budget:
                    low = candidate
        while low < high:
            candidate = (low + high + 1) // 2
            size = self._packet_wire_size(
                packet_space=packet_space,
                frames=[QuicCryptoFrame(offset=offset, data=remaining[:candidate])],
            )
            if size <= budget:
                low = candidate
            else:
                high = candidate - 1
        if remaining and low == 0:
            raise ProtocolError('effective UDP payload ceiling cannot carry a QUIC CRYPTO frame')
        return low
