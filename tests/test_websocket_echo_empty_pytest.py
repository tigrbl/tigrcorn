from __future__ import annotations

import pytest

from examples.websocket_echo.app import app


@pytest.mark.asyncio
async def test_empty_text_and_bytes_echo_once_then_disconnect_stops_app() -> None:
    events = [
        {"type": "websocket.connect"},
        {"type": "websocket.receive", "text": ""},
        {"type": "websocket.receive", "bytes": b""},
        {"type": "websocket.disconnect", "code": 1000},
    ]
    sent: list[dict[str, object]] = []

    async def receive() -> dict[str, object]:
        assert events, "app called receive after websocket.disconnect"
        return events.pop(0)

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    await app({"type": "websocket", "path": "/echo"}, receive, send)

    assert not events
    assert sent == [
        {"type": "websocket.accept"},
        {"type": "websocket.send", "text": ""},
        {"type": "websocket.send", "bytes": b""},
    ]
