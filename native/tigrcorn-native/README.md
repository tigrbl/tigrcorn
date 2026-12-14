# tigrcorn-native

Optional Rust wire primitives for CPython 3.11 through 3.15. Build with
`maturin build --release --locked` in this directory. Install the resulting
wheel alongside Tigrcorn and set `TIGRCORN_WIRE_BACKEND=rust` before import.
The default is `python`. Explicit Rust selection requires compatible ABI 1.

The extension handles QUIC STREAM encoding, STREAM and CRYPTO decoding,
short packet header construction and HTTP/3 envelope encoding and decoding.
Python owns session state, recovery, packet protection, unsupported frames
and error reporting. The native provider has no mutable connection state.
Run `cargo test --release --locked` and the Python wire parity tests with
each backend before enabling it.
