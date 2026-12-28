from __future__ import annotations

import asyncio
import ipaddress
import socket
from contextlib import suppress

from tigrcorn_config.connect_allowlist import _split_allow_entry, validate_connect_allow_entry


class ConnectNotAllowedError(PermissionError):
    pass


IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def _canonical_address(address: IPAddress) -> IPAddress:
    unscoped = ipaddress.ip_address(str(address).split('%', 1)[0])
    return getattr(unscoped, 'ipv4_mapped', None) or unscoped


def _addresses_equal(left: IPAddress, right: IPAddress) -> bool:
    return _canonical_address(left) == _canonical_address(right)


def _address_in_network(address: IPAddress, network: IPNetwork) -> bool:
    unscoped = ipaddress.ip_address(str(address).split('%', 1)[0])
    canonical = _canonical_address(address)
    return any(
        candidate.version == network.version and candidate in network
        for candidate in {unscoped, canonical}
    )


def _is_sensitive_address(address: IPAddress) -> bool:
    canonical = _canonical_address(address)
    return (
        not canonical.is_global
        or canonical.is_loopback
        or canonical.is_private
        or canonical.is_link_local
        or canonical.is_unspecified
        or canonical.is_multicast
        or canonical.is_reserved
        or getattr(canonical, 'is_site_local', False)
    )


def parse_connect_authority(authority: str) -> tuple[str, int]:
    if authority.startswith('['):
        end = authority.find(']')
        if end == -1 or end + 2 > len(authority) or authority[end + 1] != ':':
            raise ValueError('invalid CONNECT authority-form target')
        host = authority[1:end]
        port_text = authority[end + 2:]
    else:
        if authority.count(':') != 1:
            raise ValueError('invalid CONNECT authority-form target')
        host, port_text = authority.rsplit(':', 1)
    port = int(port_text)
    if not host or port <= 0 or port > 65535:
        raise ValueError('invalid CONNECT authority-form target')
    return host, port


async def half_close_tcp_writer(writer: asyncio.StreamWriter) -> None:
    if writer.is_closing():
        return
    if writer.can_write_eof():
        with suppress(Exception):
            writer.write_eof()
            await writer.drain()
            return
    writer.close()
    with suppress(Exception):
        await writer.wait_closed()


async def close_tcp_writer(writer: asyncio.StreamWriter) -> None:
    if writer.is_closing():
        return
    writer.close()
    with suppress(Exception):
        await writer.wait_closed()


def is_connect_allowed(host: str, port: int, allowlist: list[str] | tuple[str, ...]) -> bool:
    if not allowlist:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    normalized_host = host.lower()
    for raw in allowlist:
        try:
            host_or_network, port_text = _split_allow_entry(raw)
        except ValueError:
            continue
        if port_text is not None and int(port_text) != port:
            continue
        if '/' in host_or_network:
            if address is None:
                continue
            try:
                network = ipaddress.ip_network(host_or_network, strict=False)
            except ValueError:
                continue
            if _address_in_network(address, network):
                return True
            continue
        if address is not None:
            try:
                allowed_address = ipaddress.ip_address(host_or_network)
            except ValueError:
                pass
            else:
                if _addresses_equal(address, allowed_address):
                    return True
        if normalized_host == host_or_network.lower():
            return True
    return False


async def _open_resolved_connection(
    loop: asyncio.AbstractEventLoop,
    targets: list[tuple[int, int, int, tuple]],
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    last_error: OSError | None = None
    for family, socktype, proto, sockaddr in targets:
        outbound = socket.socket(family=family, type=socktype, proto=proto)
        outbound.setblocking(False)
        try:
            await loop.sock_connect(outbound, sockaddr)
        except OSError as exc:
            last_error = exc
            outbound.close()
            continue
        except BaseException:
            outbound.close()
            raise
        try:
            return await asyncio.open_connection(sock=outbound)
        except BaseException:
            outbound.close()
            raise
    if last_error is not None:
        raise last_error
    raise OSError('CONNECT hostname did not resolve to an IPv4 or IPv6 address')


async def open_connect_connection(
    host: str,
    port: int,
    *,
    allowlist: list[str] | tuple[str, ...] | None = None,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    if allowlist is None:
        return await asyncio.open_connection(host, port)
    if not is_connect_allowed(host, port, allowlist):
        raise ConnectNotAllowedError('CONNECT destination is not allowlisted')

    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(
        host,
        port,
        family=socket.AF_UNSPEC,
        type=socket.SOCK_STREAM,
        proto=socket.IPPROTO_TCP,
    )
    targets: list[tuple[int, int, int, tuple]] = []
    seen: set[tuple[int, int, tuple]] = set()
    for family, socktype, proto, _canonical_name, sockaddr in infos:
        if family not in {socket.AF_INET, socket.AF_INET6}:
            continue
        try:
            address = ipaddress.ip_address(str(sockaddr[0]).split('%', 1)[0])
        except ValueError as exc:
            raise OSError('CONNECT resolver returned a non-numeric address') from exc
        if _is_sensitive_address(address) and not is_connect_allowed(str(address), port, allowlist):
            raise ConnectNotAllowedError('CONNECT hostname resolved to a restricted address')
        key = (family, proto, sockaddr)
        if key in seen:
            continue
        seen.add(key)
        targets.append((family, socktype, proto, sockaddr))
    return await _open_resolved_connection(loop, targets)
