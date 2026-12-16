from __future__ import annotations

from tigrcorn_transports.quic.connection import QuicConnection


def test_large_stream_write_is_packetized_below_effective_udp_ceiling() -> None:
    connection = QuicConnection(is_client=False, max_datagram_size=1200)
    payload = b"media-segment" * 1000

    packets = connection.send_stream_data_packets(3, payload, fin=True)

    assert len(packets) > 1
    assert all(len(packet) <= 1200 for packet in packets)
    stream = connection.streams.get(3)
    assert stream.send_offset == len(payload)
    assert stream.send_final_size == len(payload)


def test_segmented_packetization_keeps_recovery_views_and_one_fin():
    connection = QuicConnection(is_client=False, max_datagram_size=1200)
    prefix = b"abc" * 500
    payload = b"payload" * 1500
    with memoryview(payload) as view:
        packets = connection.send_stream_data_packets(3, view, prefix=prefix, fin=True)
    frames = [packet.frames[0] for packet in connection._sent_packets.values()]
    assert all(len(packet) <= 1200 for packet in packets)
    assert any(isinstance(frame.data, memoryview) for frame in frames)
    assert b"".join(frame.data for frame in frames) == prefix + payload
    assert [frame.fin for frame in frames] == [False] * (len(frames) - 1) + [True]
    assert connection.flow.connection_bytes_sent == len(prefix) + len(payload)
