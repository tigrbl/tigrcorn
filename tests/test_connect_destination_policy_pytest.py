import socket
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tigrcorn_protocols.connect import (
    ConnectNotAllowedError,
    is_connect_allowed,
    open_connect_connection,
)


def _address_info(address: str, port: int) -> tuple[int, int, int, str, tuple]:
    if ':' in address:
        return (
            socket.AF_INET6,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            '',
            (address, port, 0, 0),
        )
    return socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', (address, port)


@pytest.mark.parametrize(
    'address',
    [
        '127.0.0.1',
        '10.0.0.8',
        '169.254.1.1',
        '100.64.0.1',
        '0.0.0.0',
        '224.0.0.1',
        '240.0.0.1',
        '::1',
        'fe80::1',
        'fec0::1',
    ],
)
@pytest.mark.asyncio
async def test_allowlisted_hostname_rejects_sensitive_resolution(address: str) -> None:
    loop = MagicMock()
    loop.getaddrinfo = AsyncMock(return_value=[_address_info(address, 443)])
    loop.sock_connect = AsyncMock()

    with (
        patch('tigrcorn_protocols.connect.asyncio.get_running_loop', return_value=loop),
        patch('tigrcorn_protocols.connect.socket.socket') as socket_factory,
        pytest.raises(ConnectNotAllowedError),
    ):
        await open_connect_connection('allowed.example', 443, allowlist=['allowed.example:443'])

    socket_factory.assert_not_called()


@pytest.mark.asyncio
async def test_allowlisted_hostname_rejects_mixed_resolution() -> None:
    loop = MagicMock()
    loop.getaddrinfo = AsyncMock(
        return_value=[
            _address_info('93.184.216.34', 443),
            _address_info('10.0.0.8', 443),
        ]
    )
    loop.sock_connect = AsyncMock()

    with (
        patch('tigrcorn_protocols.connect.asyncio.get_running_loop', return_value=loop),
        patch('tigrcorn_protocols.connect.socket.socket') as socket_factory,
        pytest.raises(ConnectNotAllowedError),
    ):
        await open_connect_connection('allowed.example', 443, allowlist=['allowed.example:443'])

    socket_factory.assert_not_called()


@pytest.mark.asyncio
async def test_allowlisted_hostname_dials_validated_numeric_address() -> None:
    target = _address_info('93.184.216.34', 443)
    loop = MagicMock()
    loop.getaddrinfo = AsyncMock(return_value=[target])
    loop.sock_connect = AsyncMock()
    outbound = MagicMock()
    streams = (MagicMock(), MagicMock())

    with (
        patch('tigrcorn_protocols.connect.asyncio.get_running_loop', return_value=loop),
        patch('tigrcorn_protocols.connect.socket.socket', return_value=outbound),
        patch(
            'tigrcorn_protocols.connect.asyncio.open_connection',
            new=AsyncMock(return_value=streams),
        ) as open_connection,
    ):
        result = await open_connect_connection('allowed.example', 443, allowlist=['allowed.example:443'])

    assert result == streams
    loop.getaddrinfo.assert_awaited_once_with(
        'allowed.example',
        443,
        family=socket.AF_UNSPEC,
        type=socket.SOCK_STREAM,
        proto=socket.IPPROTO_TCP,
    )
    loop.sock_connect.assert_awaited_once_with(outbound, target[4])
    open_connection.assert_awaited_once_with(sock=outbound)


@pytest.mark.asyncio
async def test_numeric_allowlist_preserves_private_destination() -> None:
    target = _address_info('10.0.0.8', 8443)
    loop = MagicMock()
    loop.getaddrinfo = AsyncMock(return_value=[target])
    loop.sock_connect = AsyncMock()
    outbound = MagicMock()
    streams = (MagicMock(), MagicMock())

    with (
        patch('tigrcorn_protocols.connect.asyncio.get_running_loop', return_value=loop),
        patch('tigrcorn_protocols.connect.socket.socket', return_value=outbound),
        patch(
            'tigrcorn_protocols.connect.asyncio.open_connection',
            new=AsyncMock(return_value=streams),
        ),
    ):
        result = await open_connect_connection(
            'internal.example',
            8443,
            allowlist=['internal.example:8443', '10.0.0.0/8:8443'],
        )

    assert result == streams
    loop.sock_connect.assert_awaited_once_with(outbound, target[4])


def test_mapped_address_preserves_numeric_cidr_forms() -> None:
    assert is_connect_allowed('::ffff:127.0.0.1', 443, ['::ffff:127.0.0.0/104'])
    assert is_connect_allowed('::ffff:127.0.0.1', 443, ['127.0.0.0/8'])


@pytest.mark.asyncio
async def test_relay_policy_preserves_hostname_connection() -> None:
    streams = (MagicMock(), MagicMock())
    with patch(
        'tigrcorn_protocols.connect.asyncio.open_connection',
        new=AsyncMock(return_value=streams),
    ) as open_connection:
        result = await open_connect_connection('relay.example', 443)

    assert result == streams
    open_connection.assert_awaited_once_with('relay.example', 443)
