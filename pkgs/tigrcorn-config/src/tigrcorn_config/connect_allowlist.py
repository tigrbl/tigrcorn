from __future__ import annotations

import ipaddress


def _split_allow_entry(entry: str) -> tuple[str, str | None]:
    entry = entry.strip()
    if not entry:
        raise ValueError('empty CONNECT allowlist entry')
    if entry.startswith('['):
        if ']:' in entry:
            host, port = entry.rsplit(':', 1)
            return host[1:-1], port
        return entry[1:-1], None
    if '/' in entry:
        if entry.count(':') == 1 and entry.rsplit(':', 1)[1].isdigit():
            network, port = entry.rsplit(':', 1)
            return network, port
        return entry, None
    if entry.count(':') == 1 and entry.rsplit(':', 1)[1].isdigit():
        host, port = entry.rsplit(':', 1)
        return host, port
    return entry, None


def validate_connect_allow_entry(entry: str) -> str:
    host_or_network, port_text = _split_allow_entry(entry)
    if port_text is not None:
        port = int(port_text)
        if port <= 0 or port > 65535:
            raise ValueError('invalid CONNECT allowlist port')
    if '/' in host_or_network:
        ipaddress.ip_network(host_or_network, strict=False)
    elif not host_or_network:
        raise ValueError('empty CONNECT allowlist host')
    return entry
