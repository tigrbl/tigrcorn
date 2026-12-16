from tigrcorn.protocols.websocket.frames import decode_frame, encode_frame


def test_encode_decode_text() -> None:
    raw = encode_frame(opcode=1, payload=b"hello", fin=True, masked=False)
    frame = decode_frame(raw)
    assert frame.opcode == 1
    assert frame.payload == b"hello"


def test_mask_including_partial_words_and_fallback(monkeypatch):
    from tigrcorn.protocols.websocket.frames import _mask_payload

    key = b"abcd"
    for native in (True, False):
        if not native:
            monkeypatch.setitem(_mask_payload.__globals__, "_native_mask", None)
        for size in (0, 1, 3, 4, 5, 125, 126, 65537):
            payload = bytes(range(256)) * (size // 256) + bytes(range(size % 256))
            masked = _mask_payload(key, payload)
            assert masked == bytes(b ^ key[i % 4] for i, b in enumerate(payload))
            assert _mask_payload(key, masked) == payload


def test_segmented_binary_message_owns_an_independent_view():
    import asyncio
    import pytest
    from tigrcorn_protocols.websocket.handler.app_send import _WSAppSend

    class Writer:
        def writelines(self, parts):
            self.parts = parts

        async def drain(self):
            assert lock.locked()

    writer = Writer()
    lock = asyncio.Lock()
    send = _WSAppSend(writer, None, {"accepted": True, "closed": False}, asyncio.Event(), write_lock=lock)
    for size in (3, 126, 65536):
        data = b"x" * size
        with memoryview(data) as view:
            asyncio.run(send({"type": "websocket.send", "bytes": (b"abc", view)}))
        assert b"".join(writer.parts) == encode_frame(opcode=2, payload=b"abc" + data)
    for invalid in (memoryview(bytearray(5)).toreadonly(), memoryview(b"abcd")[::2]):
        with pytest.raises(TypeError):
            asyncio.run(send({"type": "websocket.send", "bytes": (b"abc", invalid)}))
