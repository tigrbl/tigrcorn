from __future__ import annotations

import asyncio

from tigrcorn_transports.listeners.udp import _BatchedUDPReader, _UDPProtocol


class _Transport:
    def get_extra_info(self, name: str):
        if name == "sockname":
            return ("127.0.0.1", 4433)
        return None


def test_udp_dispatch_reserves_a_worker_for_quic_long_headers() -> None:
    asyncio.run(_priority_case())


async def _priority_case() -> None:
    release_media = asyncio.Event()
    all_media_started = asyncio.Event()
    initial_started = asyncio.Event()
    started: list[bytes] = []

    async def callback(packet, _endpoint) -> None:
        started.append(packet.data)
        if packet.data.startswith(b"media"):
            if len([item for item in started if item.startswith(b"media")]) == 3:
                all_media_started.set()
            await release_media.wait()
        elif packet.data == b"\xc0new-initial":
            initial_started.set()

    protocol = _UDPProtocol(callback, dispatch_workers=4)
    protocol.connection_made(_Transport())  # type: ignore[arg-type]
    try:
        for index in range(4):
            protocol.datagram_received(f"media-{index}".encode(), ("127.0.0.1", 50000))
        await asyncio.wait_for(all_media_started.wait(), timeout=0.2)
        protocol.datagram_received(b"\xc0new-initial", ("127.0.0.1", 50001))

        await asyncio.wait_for(initial_started.wait(), timeout=0.2)
        assert b"media-3" not in started
        release_media.set()
        await asyncio.wait_for(protocol.urgent_queue.join(), timeout=0.2)
        await asyncio.wait_for(protocol.normal_queue.join(), timeout=0.2)

        assert started.index(b"\xc0new-initial") < started.index(b"media-3")
    finally:
        protocol.connection_lost(None)


def test_udp_dispatch_uses_a_bounded_worker_set() -> None:
    asyncio.run(_bounded_worker_case())


async def _bounded_worker_case() -> None:
    release = asyncio.Event()

    async def callback(_packet, _endpoint) -> None:
        await release.wait()

    protocol = _UDPProtocol(callback, dispatch_workers=2)
    protocol.connection_made(_Transport())  # type: ignore[arg-type]
    try:
        for index in range(20):
            protocol.datagram_received(bytes([index]), ("127.0.0.1", 50000))
        await asyncio.sleep(0)

        assert len(protocol.tasks) == 2
        assert protocol.urgent_queue.qsize() == 0
        assert protocol.normal_queue.qsize() == 19
    finally:
        release.set()
        protocol.connection_lost(None)


def test_udp_ingress_bounds_datagrams_and_bytes_in_both_lanes() -> None:
    asyncio.run(_bounded_ingress_case())


async def _bounded_ingress_case() -> None:
    async def callback(_packet, _endpoint) -> None:
        return None

    protocol = _UDPProtocol(
        callback,
        dispatch_workers=2,
        urgent_queue_max_datagrams=2,
        normal_queue_max_datagrams=8,
        urgent_queue_max_bytes=64,
        normal_queue_max_bytes=4,
        max_queued_datagrams_per_peer=8,
    )
    protocol.connection_made(_Transport())  # type: ignore[arg-type]
    try:
        protocol.datagram_received(b"\x80urgent-1", ("127.0.0.1", 50001))
        protocol.datagram_received(b"\x80urgent-2", ("127.0.0.1", 50002))
        protocol.datagram_received(b"\x80urgent-3", ("127.0.0.1", 50003))
        protocol.datagram_received(b"aa", ("127.0.0.1", 50004))
        protocol.datagram_received(b"bb", ("127.0.0.1", 50005))
        protocol.datagram_received(b"cc", ("127.0.0.1", 50006))

        assert protocol.urgent_queue.maxsize == 2
        assert protocol.normal_queue.maxsize == 8
        assert protocol.ingress_stats() == {
            "urgent_queue_datagrams": 2,
            "urgent_queue_bytes": 18,
            "urgent_dropped_datagrams": 1,
            "urgent_dropped_bytes": 9,
            "normal_queue_datagrams": 2,
            "normal_queue_bytes": 4,
            "normal_dropped_datagrams": 1,
            "normal_dropped_bytes": 2,
        }
    finally:
        protocol.connection_lost(None)


def test_udp_ingress_peer_quota_preserves_other_peers_and_recovers() -> None:
    asyncio.run(_peer_quota_case())


async def _peer_quota_case() -> None:
    received: list[bytes] = []

    async def callback(packet, _endpoint) -> None:
        received.append(packet.data)

    protocol = _UDPProtocol(
        callback,
        dispatch_workers=2,
        urgent_queue_max_datagrams=4,
        normal_queue_max_datagrams=4,
        urgent_queue_max_bytes=64,
        normal_queue_max_bytes=64,
        max_queued_datagrams_per_peer=2,
    )
    protocol.connection_made(_Transport())  # type: ignore[arg-type]
    crowded_peer = ("127.0.0.1", 50000)
    other_peer = ("127.0.0.1", 50001)
    try:
        protocol.datagram_received(b"first", crowded_peer)
        protocol.datagram_received(b"second", crowded_peer)
        protocol.datagram_received(b"dropped", crowded_peer)
        protocol.datagram_received(b"other", other_peer)
        await asyncio.wait_for(protocol.normal_queue.join(), timeout=0.2)

        assert received == [b"first", b"second", b"other"]
        assert protocol.ingress_stats()["normal_dropped_datagrams"] == 1

        protocol.datagram_received(b"after-drain", crowded_peer)
        await asyncio.wait_for(protocol.normal_queue.join(), timeout=0.2)

        assert received[-1] == b"after-drain"
        assert protocol.ingress_stats()["normal_queue_bytes"] == 0
    finally:
        protocol.connection_lost(None)


def test_udp_dispatch_yields_to_initial_under_continuous_media() -> None:
    asyncio.run(_continuous_media_priority_case())


async def _continuous_media_priority_case() -> None:
    initial_started = asyncio.Event()
    media_started = 0

    async def callback(packet, _endpoint) -> None:
        nonlocal media_started
        if packet.data == b"\xc0new-initial":
            initial_started.set()
            return

        media_started += 1
        if media_started == 1:
            protocol.datagram_received(b"\xc0new-initial", ("127.0.0.1", 50001))
        if media_started < 100:
            protocol.datagram_received(b"media", ("127.0.0.1", 50000))

    protocol = _UDPProtocol(callback, dispatch_workers=2)
    protocol.connection_made(_Transport())  # type: ignore[arg-type]
    try:
        protocol.datagram_received(b"media", ("127.0.0.1", 50000))
        await asyncio.wait_for(initial_started.wait(), timeout=0.2)

        assert media_started <= 2
    finally:
        protocol.connection_lost(None)


def test_udp_dispatch_prioritizes_new_peer_control_behind_media() -> None:
    asyncio.run(_new_peer_control_priority_case())


async def _new_peer_control_priority_case() -> None:
    control_started = asyncio.Event()
    media_started = 0
    new_peer = ("127.0.0.1", 50001)

    async def callback(packet, _endpoint) -> None:
        nonlocal media_started
        if packet.data == b"\x40control":
            control_started.set()
            return
        if packet.data.startswith(b"media"):
            media_started += 1
            if media_started == 1:
                protocol.datagram_received(b"\xc0new-initial", new_peer)
                protocol.datagram_received(b"\x40control", new_peer)

    protocol = _UDPProtocol(callback, dispatch_workers=2)
    protocol.connection_made(_Transport())  # type: ignore[arg-type]
    try:
        for index in range(100):
            protocol.datagram_received(
                f"media-{index}".encode(),
                ("127.0.0.1", 50000),
            )
        await asyncio.wait_for(control_started.wait(), timeout=0.2)

        assert media_started <= 2
    finally:
        protocol.connection_lost(None)


def test_udp_reader_drains_a_bounded_batch_per_readiness_callback() -> None:
    received: list[tuple[bytes, tuple[str, int]]] = []

    class _Protocol:
        def datagram_received(self, data, addr) -> None:
            received.append((data, addr))

    class _Socket:
        def __init__(self) -> None:
            self.packets = [
                (b"media-1", ("127.0.0.1", 50000)),
                (b"media-2", ("127.0.0.1", 50000)),
                (b"\xc0initial", ("127.0.0.1", 50001)),
            ]

        def recvfrom(self, _size):
            if not self.packets:
                raise BlockingIOError
            return self.packets.pop(0)

    reader = _BatchedUDPReader(None, _Protocol(), _Socket())  # type: ignore[arg-type]
    reader._read_ready()

    assert received == [
        (b"media-1", ("127.0.0.1", 50000)),
        (b"media-2", ("127.0.0.1", 50000)),
        (b"\xc0initial", ("127.0.0.1", 50001)),
    ]
