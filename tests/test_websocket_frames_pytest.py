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
