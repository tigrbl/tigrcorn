from __future__ import annotations

from .imports import *
from tigrcorn_core.native import WIRE as _wire


def _short_header(cid, number, phase, spin):
    return QuicShortHeaderPacket(cid, number, key_phase=phase, spin_bit=spin).header_bytes()


if _wire is not None:
    _short_header = _wire.short_header


def _python_long_header(kind, version, dcid, scid, number, token, size, minimum):
    from tigrcorn_core.utils.bytes import encode_quic_varint

    if kind not in (0, 1, 2) or len(number) != 4 or len(dcid) > 20 or len(scid) > 20:
        raise ValueError("invalid protected long header")
    prefix = (bytes((0xc3 | kind << 4,)) + version.to_bytes(4, "big")
              + bytes((len(dcid),)) + dcid + bytes((len(scid),)) + scid)
    if kind == 0:
        prefix += encode_quic_varint(len(token)) + token
    # Packet number and authentication tag are included in the Length field.
    original = length = size + 20
    if minimum:
        needed = minimum - len(prefix)
        for width, low, high in ((1, 0, 64), (2, 64, 16384), (4, 16384, 1 << 30), (8, 1 << 30, 1 << 62)):
            length = max(original, low, needed - width)
            if length < high:
                break
    return prefix + encode_quic_varint(length) + number, length - original


_long_header = getattr(_wire, "long_header", _python_long_header)


class QuicConnectionSendMixinEncoding:
    def _record_packet_send(
        self,
        *,
        packet_space: str,
        packet_number: int,
        raw: bytes,
        frames: list[object],
        token: bytes | None = None,
        is_pto_probe: bool = False,
    ) -> None:
        recovery_space = self._recovery_space(packet_space)
        path_state = self._path_state(self._active_path_key)
        ack_eliciting = self._ack_eliciting(frames)
        path_state.recovery.on_packet_sent(
            packet_number,
            len(raw),
            ack_eliciting=ack_eliciting,
            packet_space=recovery_space,
            is_pto_probe=is_pto_probe,
            transmitted=not self._deferred_send_accounting,
        )
        self._sent_packets[(recovery_space, packet_number)] = _SentPacketMeta(
            packet_space=packet_space,
            packet_number=packet_number,
            frames=list(frames),
            raw=raw,
            path_key=path_state.key,
            token=token,
            ack_eliciting=ack_eliciting,
            is_pto_probe=is_pto_probe,
            transmitted=not self._deferred_send_accounting,
        )
        self._wire_datagram_packets[raw] = [(recovery_space, packet_number)]
        if not self._deferred_send_accounting:
            self.bytes_sent += len(raw)
            path_state.bytes_sent += len(raw)
        # Deferred datagrams enter flight in confirm_datagram_sent.
        if ack_eliciting and not self._deferred_send_accounting:
            self._refresh_congestion_snapshot(path_state.recovery)
            self._update_runtime_timers()

    def _encode_long(
        self,
        *,
        packet_type: QuicLongHeaderType,
        packet_space: str,
        frames: list[object],
        token: bytes = b'',
        keys: QuicPacketProtectionKeys,
        is_pto_probe: bool = False,
    ) -> bytes:
        validate_frames_for_packet_space(frames, packet_space, is_client=self.is_client)
        if self.remote_cid is None:
            self.remote_cid = self.local_cid
        if self.is_client and packet_type == QuicLongHeaderType.INITIAL and self._original_destination_connection_id is None:
            self._original_destination_connection_id = self.remote_cid
        state = self._space_state(packet_space)
        packet_number = state.send
        pn_bytes = packet_number.to_bytes(4, 'big')
        plaintext = b''.join(encode_frame(frame) for frame in frames)
        minimum = _MIN_INITIAL_DATAGRAM_SIZE if self.is_client and packet_type == QuicLongHeaderType.INITIAL else 0
        header, padding = _long_header(
            packet_type, self.version, self.remote_cid, self.local_cid, pn_bytes, token, len(plaintext), minimum
        )
        if padding:
            plaintext += bytes(padding)
        raw = protect_quic_packet(
            header,
            plaintext,
            packet_number=packet_number,
            pn_offset=len(header) - len(pn_bytes),
            keys=keys,
        )
        if len(raw) > self._effective_send_datagram_size():
            raise ProtocolError('encoded QUIC packet exceeds effective UDP payload ceiling')
        state.send += 1
        self._sync_packet_number_snapshot()
        self._record_packet_send(
            packet_space=packet_space,
            packet_number=packet_number,
            raw=raw,
            frames=frames,
            token=token or None,
            is_pto_probe=is_pto_probe,
        )
        return raw

    def _encode_initial(self, frames: list[object], *, token: bytes | None = None, is_pto_probe: bool = False) -> bytes:
        self._refresh_tls_key_material()
        client_keys, server_keys = self._initial_keys()
        keys = client_keys if self.is_client else server_keys
        token_bytes = self._retry_token if token is None else token
        return self._encode_long(
            packet_type=QuicLongHeaderType.INITIAL,
            packet_space=PACKET_SPACE_INITIAL,
            frames=frames,
            token=token_bytes,
            keys=keys,
            is_pto_probe=is_pto_probe,
        )

    def _encode_handshake(self, frames: list[object], *, is_pto_probe: bool = False) -> bytes:
        return self._encode_long(
            packet_type=QuicLongHeaderType.HANDSHAKE,
            packet_space=PACKET_SPACE_HANDSHAKE,
            frames=frames,
            keys=self._send_handshake_keys(),
            is_pto_probe=is_pto_probe,
        )

    def _encode_zero_rtt(self, frames: list[object], *, is_pto_probe: bool = False) -> bytes:
        return self._encode_long(
            packet_type=QuicLongHeaderType.ZERO_RTT,
            packet_space=PACKET_SPACE_ZERO_RTT,
            frames=frames,
            keys=self._send_0rtt_keys(),
            is_pto_probe=is_pto_probe,
        )

    def _encode_short(self, frames: list[object], *, is_pto_probe: bool = False) -> bytes:
        validate_frames_for_packet_space(frames, PACKET_SPACE_APPLICATION, is_client=self.is_client)
        if self.remote_cid is None:
            self.remote_cid = self.local_cid
        state = self._space_state(PACKET_SPACE_APPLICATION)
        packet_number = state.send
        pn_bytes = packet_number.to_bytes(4, 'big')
        plaintext = b''.join(encode_frame(frame) for frame in frames)
        header = _short_header(self.remote_cid, pn_bytes, bool(self._send_key_phase), False)
        raw = protect_quic_packet(
            header,
            plaintext,
            packet_number=packet_number,
            pn_offset=1 + len(self.remote_cid),
            keys=self._send_1rtt_keys,
        )
        if len(raw) > self._effective_send_datagram_size():
            raise ProtocolError('encoded QUIC packet exceeds effective UDP payload ceiling')
        state.send += 1
        self._sync_packet_number_snapshot()
        self._record_packet_send(
            packet_space=PACKET_SPACE_APPLICATION,
            packet_number=packet_number,
            raw=raw,
            frames=frames,
            is_pto_probe=is_pto_probe,
        )
        return raw
