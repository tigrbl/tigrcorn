import statistics, time
from tigrcorn.protocols.http3 import (
    HTTP3ConnectionCore,
    encode_field_section,
    encode_frame,
)
from tigrcorn.protocols.http3.codec import FRAME_HEADERS, FRAME_DATA

head = encode_frame(
    FRAME_HEADERS,
    encode_field_section(
        [(b":method", b"POST"), (b":scheme", b"https"), (b":path", b"/")]
    ),
)
data = encode_frame(FRAME_DATA, b"x" * 32768)
times = []
for i in range(105):
    core = HTTP3ConnectionCore(role="server")
    core.receive_stream_data(0, head)
    start = time.perf_counter_ns()
    state = core.receive_stream_data(0, data[:1024])
    first = sum(map(len, state.body_parts))
    for index in range(1024, len(data), 1024):
        core.receive_stream_data(
            0, data[index : index + 1024], fin=index + 1024 >= len(data)
        )
    times.append((time.perf_counter_ns() - start) / 1000)
    assert state.body == b"x" * 32768
print("H3 32KiB parser first", first, "median", statistics.median(times[5:]))
