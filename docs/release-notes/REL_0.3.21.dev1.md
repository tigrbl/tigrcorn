# Release notes - tigrcorn 0.3.21.dev1

## Changes since 0.3.20

Python 3.11 through 3.15 are supported. Python 3.10 users should stay on 0.3.20 until they upgrade Python.

- WebTransport negotiates an application protocol during HTTP/3 CONNECT and coordinates stream opening and flow control with the ASGI application.
- Single-worker runners keep admission leases in memory by default. Explicit coordinator paths and supervised workers retain shared file-backed limits.
- Standalone installs include the Config, HTTP and Static import fixes from #70.

Upgrade the top-level tigrcorn package to keep all 16 Python distributions in sync. To roll back, reinstall tigrcorn==0.3.20.

## Package versions

- `tigrcorn`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-asgi`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-certification`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-compat`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-config`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-contract`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-core`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-http`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-observability`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-protocols`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-quic-cc`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-quic-cc-reno`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-runtime`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-security`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-static`: `0.3.20` -> `0.3.21.dev1`
- `tigrcorn-transports`: `0.3.20` -> `0.3.21.dev1`
