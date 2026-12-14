"""Shared HTTP/3 loopback client. A timer must never discard a pending datagram."""
from __future__ import annotations

import asyncio
import socket

from tigrcorn.protocols.http3 import HTTP3ConnectionCore
from tigrcorn.transports.quic import QuicConnection


async def _read_h3_response_with_client_progress(
    sock: socket.socket,
    core: HTTP3ConnectionCore,
    client: QuicConnection,
    addr: tuple[str, int],
) -> tuple[list[tuple[bytes, bytes]], bytes]:
    """Drive QUIC timers while keeping each UDP receive alive until it completes."""
    loop = asyncio.get_running_loop()
    for _ in range(256):
        idle_deadline = loop.time() + 5.0
        receiver = asyncio.create_task(loop.sock_recvfrom(sock, 65535))
        try:
            while not receiver.done():
                for raw in client.take_handshake_datagrams() + client.drain_scheduled_datagrams():
                    sock.sendto(raw, addr)
                remaining = idle_deadline - loop.time()
                if remaining <= 0:
                    raise TimeoutError('timed out waiting for an HTTP/3 response datagram')
                delay = client.next_runtime_deadline()
                # A timer firing must not cancel a receive that may have consumed a datagram.
                timeout = min(remaining, delay) if delay is not None else remaining
                await asyncio.wait((receiver,), timeout=timeout)
            data, _addr = receiver.result()
        finally:
            if not receiver.done():
                receiver.cancel()
                await asyncio.gather(receiver, return_exceptions=True)
        for event in client.receive_datagram(data):
            if event.kind == 'stream' and event.stream_id == 0:
                response = core.receive_stream_data(event.stream_id, event.data, fin=event.fin)
                if response.ended:
                    return response.headers, response.body
    raise AssertionError('timed out waiting for full HTTP/3 response body')
