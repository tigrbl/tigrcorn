from __future__ import annotations

from tests.contract_closure_assertions import ContractClosureAssertions


class ASGI3TransportIdentityExtensionTests(ContractClosureAssertions):
    def test_asgi3_transport_identity_extension_contract(self) -> None:
        self.assert_asgi3_extension('tigrcorn.transport')

    def test_connection_and_response_bindings(self):
        import asyncio
        from tigrcorn_asgi.scopes.identity import bind_connection, transport_identity
        from tigrcorn_asgi.send.collector import HTTPResponseCollector

        connection = bind_connection("c")
        for sid in (0, 4):
            rid = str(sid)
            value = transport_identity(connection, request_id=rid, http_stream_id=sid)["tigr.transport_identity"]
            self.assertEqual(value, dict(version=1, connection_id="c", request_id=rid, http_stream_id=rid))
            if not isinstance(connection, str):
                self.assertIs(value.connection, connection)
            send = HTTPResponseCollector()
            self.assertTrue(send.bind_tigr_correlation(rid.encode()))
            self.assertFalse(send.bind_tigr_correlation(b"other"))
            asyncio.run(send({"type": "http.response.start", "status": 200,
                              "headers": [(b"X-Correlation-ID", b"old")]}))
            self.assertEqual(send.headers, [(b"x-correlation-id", rid.encode())])

    def test_plain_identity_does_not_load_contract_models(self):
        import subprocess
        import sys

        subprocess.run(
            [sys.executable, "-c", """
import sys
before = set(sys.modules)
from tigrcorn_asgi.scopes.identity import transport_identity
transport_identity("c", request_id="r")
assert "tigr_asgi_contract" not in set(sys.modules) - before
"""],
            check=True,
        )
