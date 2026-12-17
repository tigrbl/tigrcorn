"""TLS 1.3 application data from OpenSSL to a native Tigrcorn TCP connection."""

import asyncio
import os
import sys
import subprocess
from pathlib import Path
import ssl
import pytest

from tigrcorn_security.tls.connection import PackageOwnedTLSConnection
from tigrcorn_security.tls.models import ServerTLSContext
from tigrcorn_security.tls13.handshake.hybrid import _hybrid_group_available


@pytest.mark.parametrize(
    "group,name",
    [
        (4588, "X25519MLKEM768"),
        (4587, "SecP256r1MLKEM768"),
        (4589, "SecP384r1MLKEM1024"),
        (512, "MLKEM512"),
        (513, "MLKEM768"),
        (514, "MLKEM1024"),
    ],
)
def test_openssl_client(group, name, tmp_path):
    if ssl.OPENSSL_VERSION_INFO < (3, 5) or not _hybrid_group_available(group):
        pytest.skip("OpenSSL 3.5 and ML-KEM required")
    # OpenSSL reads system_default during library initialization.
    config = tmp_path / "client.cnf"
    config.write_text(
        f"openssl_conf=init\n[init]\nssl_conf=ssl\n[ssl]\nsystem_default=defaults\n[defaults]\nGroups={name}\n"
    )
    subprocess.run(
        [sys.executable, __file__, str(group)],
        check=True,
        timeout=20,
        env={
            **os.environ,
            "OPENSSL_CONF": str(config),
            "PYTHONPATH": os.pathsep.join(sys.path),
        },
    )


async def exchange(group):
    certs = Path(__file__).parent / "fixtures_certs"
    cert = certs / "interop-localhost-cert.pem"
    ctx = ServerTLSContext(
        cert.read_bytes(),
        (certs / "interop-localhost-key.pem").read_bytes(),
        None,
        (),
        ("http/1.1",),
        False,
        None,
        named_groups=(group,),
    )
    result = asyncio.get_running_loop().create_future()

    async def serve(reader, writer):
        try:
            conn = PackageOwnedTLSConnection(reader, writer, ctx)
            await conn.handshake()
            assert await conn.readexactly(4) == b"ping"
            result.set_result(conn._driver.negotiated_group)
        except Exception as err:
            result.set_exception(err)
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    async with server:
        client = ssl.create_default_context(cafile=str(cert))
        client.set_alpn_protocols(["http/1.1"])
        _, writer = await asyncio.open_connection(
            "127.0.0.1",
            server.sockets[0].getsockname()[1],
            ssl=client,
            server_hostname="localhost",
        )
        writer.write(b"ping")
        await writer.drain()
        assert await result == group
        writer.close()


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(exchange(int(sys.argv[1])), 10))
