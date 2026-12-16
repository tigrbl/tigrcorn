# HTTP validators and QUIC delivery

The default `automatic` policy retains generated validators. Use `build_config(config={"http": {"etag_generation": "provided"}})` when the application owns validators or intentionally omits them. Supplied ETags still participate in conditional and range handling across HTTP/1.1, HTTP/2 and HTTP/3. Without a supplied validator, clients lose generated ETag validation in this mode. This avoids a full buffered body hash. Large HTTP/1.1 responses write headers and body separately with the same drain. Three writes per chunk increased call events from 6,859 to 9,610 in the initial run, so chunk framing uses a single join.

QUIC reconciles recovery after packet processing and confirmed transmission, tracks ACK deadlines on state changes, skips empty spaces and bounds long contiguous ACK processing by live metadata. Stream permissions are computed at creation. Fixed diagnostic records retain redaction. Encrypted payload and tag stay together through the codec.

## Optional native experiment

Run `python benchmarks/quic_packet_codec.py` with the local transport packages and aioquic 1.3.0 installed in an isolated environment. The benchmark uses private native primitives only in the experiment. It checks 127 one-byte packet numbers with the same keys and 1 KiB payload. The initial stage 9 medians for seal and open were 4.686 and 4.848 µs versus 0.454 and 0.589 µs for the native primitives. This predates the combined tag change. A production backend still needs broader interoperability, key update, error and packaging coverage. No runtime dependency was added.

## Paired measurements

Windows loopback, 1 MiB except the 32 KiB HTTP/3 lab. Each value is the median across seven baseline runs, five automatic runs or seven final runs. Base uses Tigrbl 201b7da7 and Tigrcorn 06a706b. Auto uses both updated implementations with default settings. Final changes only HTTP/1.1 to `http.etag_generation = "provided"`. The delta and call columns compare Final with Base. Differences between Auto and Final on other protocols show run variability.

| Exchange | Base µs | Auto µs | Final µs | Δ | Base calls | Final calls |
|---|---:|---:|---:|---:|---:|---:|
| H1.1 buffered upload | 1962.3 | 2016.0 | 1844.0 | -6.0% | 3212 | 3187 |
| H1.1 buffered download | 4929.9 | 4956.5 | 2675.2 | -45.7% | 5035 | 5016 |
| WS buffered upload | 2809.5 | 2228.2 | 2217.3 | -21.1% | 5495 | 4139 |
| WS buffered download | 1654.1 | 1860.3 | 1710.5 | +3.4% | 3096 | 3096 |
| H1.1 incremental upload | 1809.3 | 1700.8 | 1692.0 | -6.5% | 3253 | 3228 |
| H1.1 incremental download | 3305.4 | 2683.6 | 3136.4 | -5.1% | 6859 | 6859 |
| WS incremental upload | 2457.1 | 1817.3 | 2076.5 | -15.5% | 5495 | 4139 |
| WS incremental download | 1723.0 | 1714.1 | 1711.4 | -0.7% | 3096 | 3096 |
| S3-double incremental POST | 1128.5 | 917.5 | 923.8 | -18.1% | 1206 | 1206 |
| S3-double incremental GET | 2444.1 | 1015.0 | 1078.0 | -55.9% | 3338 | 1790 |
| S3-double buffered POST | 1161.2 | 824.1 | 911.0 | -21.5% | 1188 | 1188 |
| S3-double buffered GET | 539.7 | 594.9 | 639.1 | +18.4% | 1113 | 1113 |
| H3-lab-32768 incremental download | 18213.6 | 14721.0 | 15673.8 | -13.9% | 39321 | 29602 |

These are complete warm exchanges, including client processing. Four warmups precede 20 HTTP/1.1, 15 WS, 100 in-process S3 or 25 HTTP/3 samples per run. Calls come from one separate profiled exchange per run. Python call events include coroutine resumptions on the event loop thread and exclude native and worker internals. Each event is attributed once by module, with client stack detection for the shared QUIC implementation. Scheduler and unclassified costs remain separate. The client and server share a process. Results include noise and cannot establish isolated server latency.

Buffered HTTP uses regular request and response handlers. Incremental HTTP and persistent WS use transfer operations. The S3 client is a synchronous test double. HTTP/3 uses a local TLS connection, 1 KiB application parts and immediate client ACKs. It does not simulate a WAN. Separate repeated 1 MiB local trials completed for HTTP/3 and WT with medians of 448–821 ms for HTTP/3 and 363–491 ms for WT across the tested cases. These short checks cannot rule out stalls under loss or load.
