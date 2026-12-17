# /// script
# requires-python = ">=3.11"
# dependencies = ["aioquic==1.9.3", "cryptography==51.0.1"]
# ///
"""Verify hybrid preference on a public HTTP/3 and WebTransport endpoint.

Run with uv run --script quic_preference.py HOST /session-path.
Each request opens a fresh connection. No media or room data is sent.
"""

import argparse
import asyncio
import ssl
from unittest.mock import patch

from aioquic import tls
from aioquic.asyncio import QuicConnectionProtocol, connect
from aioquic.h3.connection import H3Connection, Setting
from aioquic.h3.events import HeadersReceived
from aioquic.quic.configuration import QuicConfiguration

HYBRID = tls.Group.X25519MLKEM768
CLASSIC = tls.Group.X25519


class Client(QuicConnectionProtocol):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.http = H3Connection(self._quic, enable_webtransport=True)
        self.headers = asyncio.Queue()
        self.settings_received = asyncio.Event()

    def quic_event_received(self, event):
        for item in self.http.handle_event(event):
            if isinstance(item, HeadersReceived):
                self.headers.put_nowait(item)
        if self.http.received_settings is not None:
            self.settings_received.set()

    async def request(self, host, path):
        if path:
            # CONNECT and SETTINGS travel on different streams. Finish the
            # settings exchange before opening the session on a fresh connection.
            await asyncio.wait_for(self.settings_received.wait(), 8)
            await asyncio.wait_for(self.ping(), 8)
        stream = self._quic.get_next_available_stream_id()
        authority = host.encode("ascii")
        headers = [(b":method", b"CONNECT" if path else b"GET")]
        if path:
            headers.append((b":protocol", b"webtransport"))
        headers.extend(
            [
                (b":scheme", b"https"),
                (b":authority", authority),
                (b":path", (path or "/").encode("ascii")),
            ]
        )
        if path:
            headers.extend(
                [
                    (b"origin", b"https://" + authority),
                    (b"sec-webtransport-http3-draft02", b"1"),
                ]
            )
        self.http.send_headers(stream, headers, end_stream=not path)
        self.transmit()
        response = await asyncio.wait_for(self.headers.get(), 8)
        status = dict(response.headers).get(b":status")
        if response.stream_id != stream or status != b"200":
            raise RuntimeError(f"Unexpected response on {response.stream_id}: {status}")
        if path:
            settings = self.http.received_settings or {}
            if response.stream_ended or not all(
                settings.get(k) == 1
                for k in (
                    Setting.ENABLE_CONNECT_PROTOCOL,
                    Setting.H3_DATAGRAM,
                    Setting.ENABLE_WEBTRANSPORT,
                )
            ):
                raise RuntimeError("WebTransport session was not established")


async def verify(host, path, order):
    # aioquic exposes neither group order nor selected group in its event API.
    # The pinned client is single-use and the observers never modify wire data.
    init, send, receive = (
        tls.Context.__init__,
        tls.push_client_hello,
        tls.pull_server_hello,
    )
    offers, selections = [], []

    def configure(ctx, *args, **kwargs):
        init(ctx, *args, **kwargs)
        ctx._supported_groups = list(order)

    def observe_client(buf, hello):
        offers.append(tuple(group for group, _ in hello.key_share))
        return send(buf, hello)

    def observe_server(buf):
        hello = receive(buf)
        if hello.key_share:
            selections.append(tls.Group(hello.key_share[0]))
        return hello

    config = QuicConfiguration(
        is_client=True,
        server_name=host,
        alpn_protocols=["h3"],
        verify_mode=ssl.CERT_REQUIRED,
        max_datagram_frame_size=65536,
        idle_timeout=10,
    )
    async with asyncio.timeout(20):
        with (
            patch.object(tls.Context, "__init__", configure),
            patch.object(tls, "push_client_hello", observe_client),
            patch.object(tls, "pull_server_hello", observe_server),
        ):
            async with connect(
                host, 443, configuration=config, create_protocol=Client
            ) as client:
                if client._quic.tls.alpn_negotiated != "h3":
                    raise RuntimeError("Expected HTTP/3")
                if not offers or offers[0] != order or selections != [HYBRID]:
                    raise RuntimeError(
                        f"Expected hybrid preference, offers={offers}, selected={selections}"
                    )
                await client.request(host, path)
                print(
                    host,
                    path or "/",
                    order[0].name,
                    "first ->",
                    selections[0].name,
                    "HTTP 200",
                )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("path")
    args = parser.parse_args()
    for order in [(CLASSIC, HYBRID), (HYBRID, CLASSIC)]:
        for path in (None, args.path):
            await verify(args.host, path, order)


if __name__ == "__main__":
    asyncio.run(main())
