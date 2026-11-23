# Server transport identity allocation and projection conformance

Planned verification scenario.

Exercise the server through its normal protocol entry points and compare native state, ASGI scopes, inventory, and supported diagnostics.

1. Send sequential HTTP/1.1 keep-alive requests and concurrent H2 and H3 requests. Verify one connection ID per accepted connection, distinct request IDs, and preserved native stream identity.
2. Upgrade or CONNECT to WebSocket and WT. Verify the handshake request reference, transport session ID lifetime, and close attribution.
3. Interleave lanes from two accepted WT sessions on one QUIC connection. Verify a shared connection ID and distinct transport-session identities, including datagrams, terminal events, and cleanup.
4. Exercise path migration or CID rotation and then reconnect. Verify the stable connection ID across the first transition and fresh connection and session IDs on reconnect.
5. Compare the canonical projection with legacy metadata and run a legacy consumer through the same server.

## Executable suite targets

- Add `tests/test_server_transport_identity_projection.py`.
- Extend `tests/test_contract_quic_connection_identity.py`.
- Extend `tests/test_http3_connection_inventory.py`.
- Extend `tests/test_webtransport_h3_quic_session_events.py`.
- Extend `tests/test_webtransport_h3_quic_datagram_events.py`.
- Extend `tests/test_asgi3_transport_identity_extension.py`.
- Extend `tests/test_webtransport_h2_session_lifecycle.py`.

## Acceptance cases

- Use sequential HTTP/1.1 keep-alive exchanges and concurrent H2 and H3 exchanges. Verify distinct request IDs, the same stable underlying connection ID, and exact native HTTP stream identity. Verify the upgrade or CONNECT request link on WS and WT.
- Exercise CID rotation or path migration, then reconnect. Compare ASGI and inventory keys before and after each transition, including fresh connection and session IDs on reconnect.
- Open two accepted WT sessions on the same QUIC connection and interleave streams and datagrams. Close one session and verify that the sibling continues. Assert lane and terminal-event ownership through the canonical projection and diagnostics.
- Run a legacy consumer against the same producer and compare supported legacy and v1 mappings. Separately exercise capsule-backed H2 fallback and its cleanup.

## Evidence required

Link the executable cases when they land. Keep this test planned until an actual run exercises the listed assertions and produces fresh evidence for the linked claim.
