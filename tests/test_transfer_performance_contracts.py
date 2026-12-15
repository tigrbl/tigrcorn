import asyncio

from tigrcorn.protocols.websocket.frames import _mask_payload


def test_mask_including_partial_words_and_fallback(monkeypatch):
    key = b"abcd"
    for native in (True, False):
        if not native:
            monkeypatch.setitem(_mask_payload.__globals__, "_native_mask", None)
        for size in (0, 1, 3, 4, 5, 125, 126, 65537):
            payload = bytes(range(256)) * (size // 256) + bytes(range(size % 256))
            masked = _mask_payload(key, payload)
            assert masked == bytes(b ^ key[i % 4] for i, b in enumerate(payload))
            assert _mask_payload(key, masked) == payload


def test_body_eof_waits_for_response_and_cancelled_watcher_can_retry():
    from tigrcorn_asgi.receive import HTTPRequestReceive, HTTP2QueuedRequestReceive
    from tigrcorn_asgi.send import HTTPResponseCollector

    async def scenario():
        for receive in (HTTPRequestReceive(b""), HTTP2QueuedRequestReceive()):
            if hasattr(receive, "finish_body"):
                await receive.finish_body()
            send = receive.response = HTTPResponseCollector()
            assert not (await receive())["more_body"]
            first = asyncio.create_task(receive())
            await asyncio.sleep(0)
            assert not first.done()
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            watcher = asyncio.create_task(receive())
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body", "body": b"x", "more_body": True})
            await asyncio.sleep(0)
            assert not watcher.done()
            await send({"type": "http.response.body", "body": b""})
            assert (await asyncio.wait_for(watcher, 1))["type"] == "http.disconnect"

    asyncio.run(scenario())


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


def test_single_body_reuse_obeys_limit_and_explicit_buffer_policy():
    from tigrcorn_asgi.send import HTTPResponseCollector

    async def collect(limit, explicit):
        output = HTTPResponseCollector(spool_threshold=4, single_body_limit=limit)
        try:
            await output({"type": "http.response.start", "status": 200,
                          "tigr.http.response.buffer": explicit})
            data = bytes(range(16))
            output.disconnect_waiter = asyncio.Event()
            await output({"type": "http.response.body", "body": data})
            assert output.disconnect_waiter.is_set()
            assert output.has_spooled_body() == (explicit or limit < len(data))
            if not output.has_spooled_body():
                assert output.body_parts[0] is data
            return output.generated_entity_tag()
        finally:
            output.cleanup()

    assert asyncio.run(collect(16, False)) == asyncio.run(collect(15, False))
    assert asyncio.run(collect(16, False)) == asyncio.run(collect(16, True))
