# Bounded QUIC receive history and transfer delivery

Keep at most 64 disjoint ACK ranges and one largest-packet timestamp per number space. In-order receive extends the tail. Reordering can merge gaps. A retirement floor prevents old duplicates from re-entering after eviction. Extremely late data below the floor requires retransmission in a new packet. Sent data still follows loss recovery and flow control. Reconcile probe and loss deadlines once after processing a datagram.

HTTP/3 can packetize a prefix and immutable payload with one credit check and one final offset. Recovery owns its views. Immutable parents up to 64 KiB can be shared across packet slices. Larger owners use ordinary byte slices to avoid retaining a large allocation for a single lost packet. Encryption still produces owned output. HTTP/1.1 accepts immutable body views. Uncompressed WS segments use one locked writelines operation. Compression can coalesce and the underlying transport may still copy.

## Optional packet protection

The default uses the existing cryptography backend. To opt in, install aioquic==1.3.0 in the server environment and set TIGRCORN_QUIC_CRYPTO=aioquic before imports. This uses private native primitives from that exact version. Missing or incompatible versions fail on explicit selection. Remove the setting or use default to roll back. No additional dependency is required by default.

Contexts are held per traffic-key generation. The implementation validates header and sample bounds and routes packets larger than 1,500 bytes to the portable implementation. The [pinned extension source](https://github.com/aiortc/aioquic/blob/1.3.0/src/aioquic/_crypto.c) defines the fixed buffer size. Recheck bounds, interoperability and authentication failures before changing the pin.

## Persistent HTTP/3 results

| Implementation | Median ms | Change | Call events | Server calls |
|---|---:|---:|---:|---:|
| base | 466.92 | +0.0% | 697,556 | 347,581 |
| default | 293.75 | -37.1% | 682,977 | 336,736 |
| native | 187.83 | -59.8% | 612,234 | 329,045 |

Each row summarizes three interleaved fresh processes on Windows. Each process establishes one TLS connection, warms up four times, validates 25 timed 1 MiB incremental downloads with 1 KiB application parts, then profiles one more exchange. Values are medians of the three run medians or profiles. The same corrected client drives timers and sends queued credit and ACK frames on all revisions. Base loads the original production sources from Tigrcorn 0420312 and Tigrbl 98c235b5. Default uses the updated pair. Native enables optional packet protection on both endpoints. Client and server share an event loop. Call counts include coroutine resumptions and exclude native internals. Results include the benchmark client and cannot establish network latency or isolated server performance.

The largest improvement in the stage sweep came from maintaining ACK ranges incrementally. The separate recovery pass change reduced event counts and measured slower in that sweep. Small deltas fluctuate. No loss-injection, WAN or production load claim is made.
