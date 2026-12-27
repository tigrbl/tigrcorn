from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from tigrcorn.config.defaults import default_config
from tigrcorn.config.model import ListenerConfig
from tigrcorn.observability.logging import AccessLogger, configure_logging
from tigrcorn.protocols.http3.handler import HTTP3DatagramHandler
from tigrcorn.scheduler import ProductionScheduler, SchedulerPolicy
from tigrcorn.transports.quic import QuicConnection
from tigrcorn.transports.udp.packet import UDPPacket


class _Endpoint:
    local_addr = ("127.0.0.1", 4433)

    def __init__(self) -> None:
        self.sent: list[tuple[bytes, tuple[str, int]]] = []

    def send(self, data: bytes, addr: tuple[str, int]) -> None:
        self.sent.append((data, addr))


async def _app(scope, receive, send) -> None:
    return None


def _handler(
    scheduler: ProductionScheduler,
    *,
    require_retry: bool = False,
) -> HTTP3DatagramHandler:
    return HTTP3DatagramHandler(
        app=_app,
        config=default_config(),
        listener=ListenerConfig(
            kind="udp",
            host="127.0.0.1",
            port=1,
            protocols=["http3"],
            quic_secret=b"shared",
            quic_require_retry=require_retry,
        ),
        access_logger=AccessLogger(configure_logging("warning"), enabled=False),
        scheduler=scheduler,
    )


class QuicConnectionAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_initial_releases_connection_quota(self) -> None:
        scheduler = ProductionScheduler(SchedulerPolicy(max_connections=1))
        handler = _handler(scheduler)
        endpoint = _Endpoint()
        client = QuicConnection(
            is_client=True,
            secret=b"shared",
            local_cid=b"client01",
            remote_cid=b"server01",
        )
        invalid_initial = bytearray(client.build_initial())
        invalid_initial[-1] ^= 1

        await handler.handle_packet(
            UDPPacket(data=bytes(invalid_initial), addr=("127.0.0.1", 50000)),
            endpoint,
        )

        self.assertFalse(handler.sessions)
        self.assertFalse(handler.sessions_by_local_cid)
        self.assertEqual(scheduler.open_connections, 0)

    async def test_quic_sessions_share_scheduler_quota(self) -> None:
        scheduler = ProductionScheduler(SchedulerPolicy(max_connections=1))
        handler = _handler(scheduler)
        endpoint = _Endpoint()
        first = QuicConnection(
            is_client=True,
            secret=b"shared",
            local_cid=b"client01",
            remote_cid=b"server01",
        )
        second = QuicConnection(
            is_client=True,
            secret=b"shared",
            local_cid=b"client02",
            remote_cid=b"server02",
        )

        await handler.handle_packet(
            UDPPacket(data=first.build_initial(), addr=("127.0.0.1", 50000)),
            endpoint,
        )
        await handler.handle_packet(
            UDPPacket(data=second.build_initial(), addr=("127.0.0.1", 50001)),
            endpoint,
        )

        self.assertEqual(len(handler.sessions), 1)
        self.assertEqual(len(handler.sessions_by_local_cid), 1)
        self.assertEqual(scheduler.open_connections, 1)
        await handler.close()
        self.assertEqual(scheduler.open_connections, 0)

    async def test_version_negotiation_does_not_retain_session(self) -> None:
        scheduler = ProductionScheduler(SchedulerPolicy(max_connections=1))
        handler = _handler(scheduler)
        endpoint = _Endpoint()
        client = QuicConnection(
            is_client=True,
            secret=b"shared",
            local_cid=b"client01",
            remote_cid=b"server01",
        )
        unsupported_initial = bytearray(client.build_initial())
        unsupported_initial[1:5] = (0xFACEB00C).to_bytes(4, "big")

        await handler.handle_packet(
            UDPPacket(
                data=bytes(unsupported_initial), addr=("127.0.0.1", 50000)
            ),
            endpoint,
        )

        self.assertTrue(endpoint.sent)
        self.assertFalse(handler.sessions)
        self.assertFalse(handler.sessions_by_local_cid)
        self.assertEqual(scheduler.open_connections, 0)

    async def test_replaced_address_releases_every_session_alias(self) -> None:
        scheduler = ProductionScheduler(SchedulerPolicy(max_connections=2))
        handler = _handler(scheduler, require_retry=True)
        endpoint = _Endpoint()
        addr = ("127.0.0.1", 50000)
        first = QuicConnection(
            is_client=True,
            secret=b"shared",
            local_cid=b"client01",
            remote_cid=b"server01",
        )
        second = QuicConnection(
            is_client=True,
            secret=b"shared",
            local_cid=b"client02",
            remote_cid=b"server02",
        )

        await handler.handle_packet(
            UDPPacket(data=first.build_initial(), addr=addr), endpoint
        )
        first_session = handler.sessions[addr]
        self.assertGreaterEqual(
            sum(
                registered is first_session
                for registered in handler.sessions_by_local_cid.values()
            ),
            2,
        )
        await handler.handle_packet(
            UDPPacket(data=second.build_initial(), addr=addr), endpoint
        )
        second_session = handler.sessions[addr]

        handler._close_session(first_session)

        self.assertIs(handler.sessions[addr], second_session)
        self.assertNotIn(first_session, handler.sessions_by_local_cid.values())
        self.assertEqual(scheduler.open_connections, 1)
        await handler.close()
        self.assertEqual(scheduler.open_connections, 0)

    async def test_handshake_setup_failure_releases_quota(self) -> None:
        scheduler = ProductionScheduler(SchedulerPolicy(max_connections=1))
        handler = _handler(scheduler)
        client = QuicConnection(is_client=True, secret=b"shared", local_cid=b"client01", remote_cid=b"server01")
        packet = UDPPacket(data=client.build_initial(), addr=("127.0.0.1", 50000))
        with patch.object(handler, "_configure_session_handshake", side_effect=RuntimeError("setup")):
            with self.assertRaisesRegex(RuntimeError, "setup"):
                await handler.handle_packet(packet, _Endpoint())
        self.assertEqual(scheduler.open_connections, 0)
        self.assertFalse(handler.sessions)
        await handler.handle_packet(packet, _Endpoint())
        self.assertEqual(scheduler.open_connections, 1)
        await handler.close()

    async def test_rejected_packet_does_not_refresh_established_session(self) -> None:
        scheduler = ProductionScheduler(SchedulerPolicy(max_connections=1))
        handler = _handler(scheduler)
        addr = ("127.0.0.1", 50000)
        endpoint = _Endpoint()
        client = QuicConnection(is_client=True, secret=b"shared", local_cid=b"client01", remote_cid=b"server01")
        await handler.handle_packet(UDPPacket(data=client.build_initial(), addr=addr), endpoint)
        session = handler.sessions[addr]
        before = session.last_activity_at, session.bytes_received, session.quic.remote_cid
        with patch.object(type(session.quic), "receive_datagram", return_value=[Mock(kind="integrity_error")]):
            await handler.handle_packet(UDPPacket(data=client.build_initial(), addr=addr), endpoint)
        self.assertEqual(before, (session.last_activity_at, session.bytes_received, session.quic.remote_cid))
        endpoint.transport = Mock()
        endpoint.transport.is_closing.return_value = False
        with patch.object(handler, "_spawn_protocol_task", side_effect=RuntimeError("busy")):
            handler._fire_session_timer(session, endpoint)
        retry = session.timer_handle
        self.assertIsNotNone(retry)
        self.assertFalse(session.closed)
        await handler.close()
        self.assertTrue(retry.cancelled())
        self.assertEqual(scheduler.open_connections, 0)

    async def test_overlapping_cids_prefer_registered_peer(self) -> None:
        from tigrcorn_transports.quic.packets import QuicShortHeaderPacket

        scheduler = ProductionScheduler(SchedulerPolicy(max_connections=2))
        handler = _handler(scheduler)
        first = Mock(addr=("127.0.0.1", 50000))
        second = Mock(addr=("127.0.0.1", 50001))
        handler.sessions_by_local_cid_length[2][b"ab"] = first
        handler.sessions_by_local_cid_length[4][b"abcd"] = second
        packet = QuicShortHeaderPacket(b"abcd", b"\x01").header_bytes() + b"body"
        self.assertIs(handler._route_short_header(packet, second.addr)[1], second)
        self.assertIs(handler._route_short_header(packet, first.addr)[1], first)
