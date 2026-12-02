import asyncio
import unittest

from tigrcorn.config.load import build_config
from tigrcorn.server.runner import TigrCornServer
from tigrcorn_config.model import InventoryConfig


async def _start_server(app, *, max_body_size=None, inventory=None):
    config = build_config(
        host="127.0.0.1", port=0, lifespan="off", http_versions=["1.1"],
        max_body_size=max_body_size,
    )
    if inventory is not None:
        config.inventory = inventory
    server = TigrCornServer(app, config)
    await server.start()
    listener = server._listeners[0]
    port = listener.server.sockets[0].getsockname()[1]
    return server, port


class HTTP1ServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_http11_inventory_retention_with_fresh_and_keep_alive_connections(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body"})

        server, port = await _start_server(
            app, inventory=InventoryConfig(max_closed_sessions=3, max_closed_connections=2)
        )

        async def request(reader, writer, path, *, close=False):
            headers = b"Connection: close\r\n" if close else b""
            writer.write(b"GET " + path + b" HTTP/1.1\r\nHost: localhost\r\n" + headers + b"\r\n")
            await writer.drain()
            response = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            self.assertIn(b"204", response.split(b"\r\n", 1)[0])
            if close:
                self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")

        async def wait_for_sessions_to_close():
            while server.connection_inventory()["counts"]["active_sessions"]:
                await asyncio.sleep(0)

        try:
            for _ in range(6):
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                try:
                    await request(reader, writer, b"/fresh", close=True)
                finally:
                    writer.close()
                    await writer.wait_closed()
            counts = server.connection_inventory()["counts"]
            self.assertEqual(counts["connections"], 2)
            self.assertEqual(counts["sessions"], 2)
            self.assertEqual(counts["active_connections"], 0)

            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                for index in range(6):
                    await request(reader, writer, f"/keep-alive-{index}".encode())
                await asyncio.wait_for(wait_for_sessions_to_close(), 2)
                snapshot = server.connection_inventory()
                self.assertEqual(snapshot["counts"]["active_connections"], 1)
                self.assertEqual(snapshot["counts"]["sessions"], 3)
                self.assertEqual(
                    {session["metadata"]["path"] for session in snapshot["sessions"].values()},
                    {"/keep-alive-3", "/keep-alive-4", "/keep-alive-5"},
                )
                connection = next(
                    record for record in snapshot["connections"].values() if record["state"] == "open"
                )
                self.assertEqual(set(connection["session_ids"]), snapshot["sessions"].keys())
            finally:
                writer.close()
                await writer.wait_closed()
        finally:
            await server.close()

    async def test_http11_oversized_body_returns_413(self):
        received = []

        async def app(scope, receive, send):
            while True:
                event = await receive()
                received.append(event["body"])
                if not event["more_body"]:
                    break
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body"})

        server, port = await _start_server(app, max_body_size=5)
        try:
            for payload, status in (
                (b"Content-Length: 6\r\nExpect: 100-continue\r\n\r\n", b"413"),
                (b"Transfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n3\r\n", b"413"),
                (b"Content-Length: 5\r\n\r\nabcde", b"204"),
            ):
                with self.subTest(status=status, payload=payload):
                    reader, writer = await asyncio.open_connection("127.0.0.1", port)
                    try:
                        writer.write(b"POST / HTTP/1.1\r\nHost: localhost\r\n" + payload)
                        await writer.drain()
                        headers = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
                        self.assertEqual(headers.split(b" ", 2)[1], status)
                        if status == b"413":
                            self.assertIn(b"connection: close", headers.lower())
                    finally:
                        writer.close()
                        await writer.wait_closed()
            self.assertEqual(received, [b"abc", b"abcde"])
        finally:
            await server.close()

    async def test_http11_roundtrip(self):
        async def app(scope, receive, send):
            event = await receive()
            self.assertEqual(scope["type"], "http")
            self.assertEqual(scope["path"], "/echo")
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
            await send({"type": "http.response.body", "body": event["body"], "more_body": False})

        server, port = await _start_server(app)
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"POST /echo HTTP/1.1\r\nHost: localhost\r\nContent-Length: 5\r\n\r\nhello")
            await writer.drain()
            data = await reader.read(65535)
            self.assertIn(b"200 OK", data)
            self.assertTrue(data.endswith(b"hello"))
            writer.close()
            await writer.wait_closed()
        finally:
            await server.close()


if __name__ == "__main__":
    unittest.main()
