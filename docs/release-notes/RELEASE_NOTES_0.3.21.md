# Release notes - tigrcorn 0.3.21

## Changes since 0.3.20

Python 3.11 through 3.15 are supported. Python 3.10 users should stay on 0.3.20 until they upgrade Python.

- Both the server and its contract adapter require `tigr-asgi-contract==0.3.6` for the WebTransport open extension.
- WebTransport negotiates an application protocol during HTTP/3 CONNECT and coordinates stream opening and flow control with the ASGI application.
- Single-worker runners keep admission leases in memory by default. Explicit coordinator paths and supervised workers retain shared file-backed limits.
- Standalone installs include the Config, HTTP and Static import fixes from #70.

Upgrade the top-level tigrcorn package to keep all 16 Python distributions in sync. To roll back, reinstall tigrcorn==0.3.20.

## Package versions

- `tigrcorn`: `0.3.20` -> `0.3.21`
- `tigrcorn-asgi`: `0.3.20` -> `0.3.21`
- `tigrcorn-certification`: `0.3.20` -> `0.3.21`
- `tigrcorn-compat`: `0.3.20` -> `0.3.21`
- `tigrcorn-config`: `0.3.20` -> `0.3.21`
- `tigrcorn-contract`: `0.3.20` -> `0.3.21`
- `tigrcorn-core`: `0.3.20` -> `0.3.21`
- `tigrcorn-http`: `0.3.20` -> `0.3.21`
- `tigrcorn-observability`: `0.3.20` -> `0.3.21`
- `tigrcorn-protocols`: `0.3.20` -> `0.3.21`
- `tigrcorn-quic-cc`: `0.3.20` -> `0.3.21`
- `tigrcorn-quic-cc-reno`: `0.3.20` -> `0.3.21`
- `tigrcorn-runtime`: `0.3.20` -> `0.3.21`
- `tigrcorn-security`: `0.3.20` -> `0.3.21`
- `tigrcorn-static`: `0.3.20` -> `0.3.21`
- `tigrcorn-transports`: `0.3.20` -> `0.3.21`
