from tigrcorn.transports.quic.recovery import QuicLossRecovery


def test_rtt_and_pto_are_maintained() -> None:
    recovery = QuicLossRecovery(max_datagram_size=1200)
    recovery.on_packet_sent(1, 1200, sent_time=1.0)
    recovery.on_ack_received([1], now=1.1)
    assert recovery.rtt.smoothed_rtt > 0
    assert recovery.pto_timeout() > recovery.rtt.smoothed_rtt
    assert recovery.pto_count == 0


def test_loss_detection_and_cwnd_reduction() -> None:
    recovery = QuicLossRecovery(max_datagram_size=1200)
    for pn, sent in [(1, 1.0), (2, 1.01), (3, 1.02), (4, 1.03), (5, 1.04)]:
        recovery.on_packet_sent(pn, 1200, sent_time=sent)
    initial_cwnd = recovery.congestion_window
    recovery.on_ack_received([5], now=1.20)
    recovery.on_ack_received([5], now=1.20)
    assert 1 not in recovery.outstanding
    assert recovery.congestion_window <= initial_cwnd


def test_pto_backoff_increments() -> None:
    recovery = QuicLossRecovery(max_datagram_size=1200)
    recovery.on_packet_sent(1, 1200, sent_time=1.0)
    first = recovery.next_pto_deadline(now=1.0)
    recovery.on_pto_expired()
    second = recovery.next_pto_deadline(now=1.0)
    assert first is not None
    assert second is not None
    assert second > first


def test_pto_tracks_reordered_sends_ack_loss_and_reactivation():
    from tigrcorn_transports.quic.recovery.core import QuicLossRecovery

    recovery = QuicLossRecovery()
    space = recovery.spaces["application"]
    recovery.on_packet_sent(0, 100, sent_time=0, ack_eliciting=False)
    recovery.on_packet_sent(1, 100, sent_time=2)
    recovery.on_packet_sent(2, 100, sent_time=1)
    assert space.oldest_in_flight() == 1
    recovery.deactivate_packet(2)
    assert space.oldest_in_flight() == 2
    recovery.activate_packet(2, sent_time=3)
    recovery.on_ack_received([1], now=3.01)
    assert space.oldest_in_flight() == 3
    for i in range(100):
        recovery.activate_packet(2, sent_time=4 + i)
    assert space.oldest_in_flight() == 103
    recovery.discard_space("application")
    assert recovery.next_pto_deadline() is None
    assert not recovery.pto_candidates()


def test_ack_of_older_packet_does_not_declare_tail_lost():
    from tigrcorn_transports.quic.recovery.core import QuicLossRecovery

    recovery = QuicLossRecovery()
    recovery.on_packet_sent(1, 100, sent_time=1)
    recovery.on_packet_sent(2, 100, sent_time=1.1)
    recovery.on_ack_received([1], now=1.2)
    assert recovery.detect_lost_packets(now=30) == []
    assert recovery.next_pto_deadline(now=30) == 0
