import time

from tigrcorn.config.defaults import default_config
from tigrcorn.config.model import ListenerConfig
from tigrcorn.observability.logging import AccessLogger, configure_logging
from tigrcorn.protocols.http3.handler import HTTP3DatagramHandler, HTTP3Session
from tigrcorn.transports.quic import QuicConnection, decode_packet
from tigrcorn.transports.quic.connection import PACKET_SPACE_APPLICATION
from tigrcorn.transports.quic.packets import QuicShortHeaderPacket


import pytest

def _pair() -> tuple[QuicConnection, QuicConnection]:
    client = QuicConnection(is_client=True, secret=b'shared', local_cid=b'cli1cli1', remote_cid=b'srv1srv1')
    server = QuicConnection(is_client=False, secret=b'shared', local_cid=b'srv1srv1', remote_cid=b'cli1cli1')
    return client, server

def test_ack_driven_loss_detection_queues_retransmission():
    client, server = _pair()
    packets = [client.send_stream_data(0, chunk, fin=False) for chunk in (b'a', b'b', b'c', b'd')]
    server.receive_datagram(packets[2])
    server.receive_datagram(packets[3])
    acknowledgements = server.take_pending_datagrams()
    assert len(acknowledgements) == 1
    client.receive_datagram(acknowledgements[0])
    retransmissions = client.take_pending_datagrams()
    assert retransmissions
    retransmit_packet = decode_packet(retransmissions[0], destination_connection_id_length=len(server.local_cid))
    assert isinstance(retransmit_packet, QuicShortHeaderPacket)
    events = []
    for datagram in retransmissions:
        events.extend(server.receive_datagram(datagram))
    assert any(event.kind == 'stream' and event.stream_id == 0 and event.data == b'a' for event in events)
def test_pto_expiry_generates_probe_packets():
    client, _server = _pair()
    client.send_stream_data(0, b'probe-me', fin=False)
    outstanding = client.recovery.spaces[PACKET_SPACE_APPLICATION].outstanding[0]
    outstanding.sent_time = time.monotonic() - 2.0
    client._update_runtime_timers(now=time.monotonic())
    probes = client.drain_scheduled_datagrams()
    assert probes
    assert client.recovery.pto_count > 0
def test_recovery_state_is_tracked_per_path_after_rebinding():
    stationary = QuicConnection(is_client=False, secret=b'shared', local_cid=b'srv1srv1', remote_cid=b'cli1cli1')
    mover = QuicConnection(is_client=True, secret=b'shared', local_cid=b'cli1cli1', remote_cid=b'srv1srv1')
    stationary.receive_datagram(mover.send_stream_data(0, b'first', fin=False), addr=('127.0.0.1', 1000))
    first_path = stationary.recovery
    candidate_events = stationary.receive_datagram(
        mover.send_stream_data(4, b'second', fin=False),
        addr=('127.0.0.1', 1001),
    )
    assert not any(event.kind == 'path_migrated' for event in candidate_events)
    assert stationary.recovery is first_path

    challenge_seen = False
    for datagram in stationary.take_pending_datagrams():
        events = mover.receive_datagram(datagram)
        challenge_seen = challenge_seen or any(event.kind == 'path_challenge' for event in events)
    assert challenge_seen
    validation_events = []
    for datagram in mover.take_pending_datagrams():
        validation_events.extend(
            stationary.receive_datagram(datagram, addr=('127.0.0.1', 1001))
        )
    assert any(event.kind == 'path_migrated' for event in validation_events)
    second_path = stationary.recovery
    assert first_path is not second_path
    assert ('127.0.0.1', 1000) in stationary._path_states
    assert ('127.0.0.1', 1001) in stationary._path_states


def test_integrity_error_cannot_nominate_or_activate_a_new_path():
    stationary = QuicConnection(is_client=False, secret=b'shared', local_cid=b'srv1srv1', remote_cid=b'cli1cli1')
    mover = QuicConnection(is_client=True, secret=b'shared', local_cid=b'cli1cli1', remote_cid=b'srv1srv1')
    original_addr = ('127.0.0.1', 1000)
    spoofed_addr = ('192.0.2.55', 9000)
    stationary.receive_datagram(mover.send_stream_data(0, b'first', fin=False), addr=original_addr)
    original_recovery = stationary.recovery
    tampered = bytearray(mover.send_stream_data(4, b'tampered', fin=False))
    tampered[-1] ^= 0x01

    events = stationary.receive_datagram(bytes(tampered), addr=spoofed_addr)

    assert any(event.kind == 'integrity_error' for event in events)
    assert not any(event.kind in {'path_candidate', 'path_migrated'} for event in events)
    assert stationary._path_addr == original_addr
    assert stationary.recovery is original_recovery
    assert spoofed_addr not in stationary._path_states


def test_path_response_must_arrive_from_the_challenged_address():
    stationary = QuicConnection(is_client=False, secret=b'shared', local_cid=b'srv1srv1', remote_cid=b'cli1cli1')
    mover = QuicConnection(is_client=True, secret=b'shared', local_cid=b'cli1cli1', remote_cid=b'srv1srv1')
    original_addr = ('127.0.0.1', 1000)
    candidate_addr = ('127.0.0.1', 1001)
    wrong_addr = ('127.0.0.1', 1002)
    stationary.receive_datagram(mover.send_stream_data(0, b'first', fin=False), addr=original_addr)
    stationary.receive_datagram(mover.send_stream_data(4, b'second', fin=False), addr=candidate_addr)
    challenge = next(
        data
        for data, path_key in stationary._path_challenge_paths.items()
        if path_key == candidate_addr
    )

    wrong_source_events = stationary.receive_datagram(
        mover.path_response(challenge), addr=wrong_addr
    )

    assert not any(event.kind == 'path_migrated' for event in wrong_source_events)
    assert stationary._path_addr == original_addr
    assert not stationary._path_states[candidate_addr].validated

    matching_events = stationary.receive_datagram(
        mover.path_response(challenge), addr=candidate_addr
    )
    assert any(event.kind == 'path_migrated' for event in matching_events)
    assert stationary._path_addr == candidate_addr
    assert stationary._path_states[candidate_addr].validated

def test_handler_defers_and_flushes_recovery_blocked_datagrams():
    async def app(scope, receive, send):
        raise AssertionError('app should not be invoked')

    handler = HTTP3DatagramHandler(
        app=app,
        config=default_config(),
        listener=ListenerConfig(kind='udp', host='127.0.0.1', port=1, protocols=['http3'], quic_secret=b'shared'),
        access_logger=AccessLogger(configure_logging('warning'), enabled=False),
    )

    class Endpoint:
        def __init__(self):
            self.sent = []
            self.local_addr = ('127.0.0.1', 4433)

        def send(self, data, addr):
            self.sent.append((data, addr))

    endpoint = Endpoint()
    session = HTTP3Session(
        addr=('127.0.0.1', 50000),
        quic=QuicConnection(is_client=False, secret=b'shared', local_cid=b'srv1srv1', remote_cid=b'cli1cli1'),
        address_validated=True,
    )
    session.quic.address_validated = True
    raw = session.quic.send_stream_data(1, b'response', fin=True)
    session.quic.recovery.congestion_window = 0
    handler._queue_or_send(session, raw, endpoint, session.addr)
    assert endpoint.sent == []
    assert len(session.pending_outbound) == 1
    session.quic.recovery.congestion_window = 64_000
    session.quic.recovery.pacing_budget = 64_000
    handler._flush_pending_outbound(session, endpoint)
    assert len(endpoint.sent) == 1
    assert session.pending_outbound == []


def test_contiguous_ack_only_removes_covered_packets_and_retires_deadlines():
    from tigrcorn_transports.quic.streams.frames import QuicAckFrame

    client, _ = _pair()
    for index in range(3):
        client.send_stream_data(0, b"x", fin=False)
    client._handle_ack_frame(QuicAckFrame(largest_acked=1, first_ack_range=1),
                             packet_space=PACKET_SPACE_APPLICATION)
    space = client.recovery.spaces[PACKET_SPACE_APPLICATION]
    assert set(space.outstanding) == {2}
    client._handle_ack_frame(QuicAckFrame(largest_acked=2, first_ack_range=2),
                             packet_space=PACKET_SPACE_APPLICATION)
    client._run_loss_detection()
    assert not space.outstanding
    assert client.congestion.bytes_in_flight == 0
    assert client.next_runtime_deadline() is None


def test_ack_ranges_merge_gaps_duplicates_and_isolate_spaces():
    client, _ = _pair()
    expected = set()
    for n in [8, 10, 3, 9, 9, 4, 7, 6, 1, 0, 2, 5]:
        client._mark_received("application", n)
        expected.add(n)
        assert client._build_ack_frame("application").acknowledged_packets() == sorted(expected)
    client._mark_received("initial", 17)
    assert client._build_ack_frame("initial").acknowledged_packets() == [17]
    assert client._space_state("application").received_ranges == [(0, 10)]


def test_ack_retirement_never_readmits_an_old_packet_or_changes_delay():
    client, _ = _pair()
    for n in range(0, 1000, 2):
        assert client._mark_received("application", n)
    state = client._space_state("application")
    timestamp = state.largest_received_at
    assert len(state.received_ranges) == 64
    assert not client._mark_received("application", 2)
    assert not client._mark_received("application", 998)
    assert client._mark_received("application", 997)
    assert state.largest_received_at == timestamp
    assert client._build_ack_frame("application").acknowledged_packets()[-3:] == [996, 997, 998]
