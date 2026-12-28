from __future__ import annotations

from dataclasses import dataclass
from ipaddress import ip_address, ip_network
from typing import Iterable, Sequence

from .headers import get_headers


@dataclass(slots=True)
class ProxyView:
    client: tuple[str, int] | None
    server: tuple[str, int] | tuple[str, None] | None
    scheme: str
    root_path: str


def _decode(value: bytes | None) -> str | None:
    if value is None:
        return None
    return value.decode('latin1', 'ignore').strip() or None


def _normalize_root_path(root_path: str) -> str:
    if not root_path:
        return ''
    root_path = root_path.strip()
    if not root_path:
        return ''
    if not root_path.startswith('/'):
        root_path = '/' + root_path
    return root_path.rstrip('/') or '/'


def _parse_port(value: str) -> int | None:
    if not value.isascii() or not value.isdigit():
        return None
    try:
        port = int(value)
    except ValueError:
        return None
    return port if 0 <= port <= 65535 else None


def _split_host_port(value: str) -> tuple[str, int | None]:
    value = value.strip().strip('"')
    if not value:
        return '', None
    if value.startswith('['):
        closing_bracket = value.find(']')
        if closing_bracket == -1:
            return '', None
        host = value[1:closing_bracket]
        suffix = value[closing_bracket + 1:]
        if not suffix:
            return host, None
        if not suffix.startswith(':'):
            return '', None
        port = _parse_port(suffix[1:])
        return (host, port) if port is not None else ('', None)
    if value.count(':') == 1:
        host, raw_port = value.rsplit(':', 1)
        port = _parse_port(raw_port)
        return (host, port) if port is not None else ('', None)
    return value.strip('[]'), None


def _split_quoted(value: str, delimiter: str) -> list[str]:
    parts: list[str] = []
    start = 0
    quoted = False
    escaped = False
    for index, character in enumerate(value):
        if escaped:
            escaped = False
        elif quoted and character == '\\':
            escaped = True
        elif character == '"':
            quoted = not quoted
        elif character == delimiter and not quoted:
            part = value[start:index].strip()
            if part:
                parts.append(part)
            start = index + 1
    if quoted or escaped:
        return []
    part = value[start:].strip()
    if part:
        parts.append(part)
    return parts


def _header_values(headers: Iterable[tuple[bytes, bytes]], name: bytes) -> list[str]:
    values: list[str] = []
    for value in get_headers(headers, name):
        decoded = _decode(value)
        if decoded is not None:
            values.append(decoded)
    return values


def _csv_values(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        result.extend(_split_quoted(value, ','))
    return result


def _parse_forwarded_element(element: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in _split_quoted(element, ';'):
        if '=' not in part:
            continue
        key, value = part.split('=', 1)
        result[key.strip().lower()] = value.strip().strip('"')
    return result


def _parse_forwarded(header_values: Iterable[str]) -> list[dict[str, str]]:
    return [_parse_forwarded_element(element) for element in _csv_values(header_values)]


def _client_ip(client: tuple[str, int] | None) -> str | None:
    return client[0] if client else None


def _trusted(client: tuple[str, int] | None, allowlist: Sequence[str]) -> bool:
    host = _client_ip(client)
    if host is None:
        return False
    if not allowlist:
        try:
            return ip_address(host).is_loopback
        except ValueError:
            return host in {'localhost'}
    for entry in allowlist:
        item = entry.strip()
        if not item:
            continue
        if item == '*':
            return True
        if item.lower() in {'unix', 'localhost'} and host in {'127.0.0.1', '::1', 'localhost'}:
            return True
        try:
            if '/' in item:
                if ip_address(host) in ip_network(item, strict=False):
                    return True
                continue
            if ip_address(host) == ip_address(item):
                return True
                
        except ValueError:
            if host == item:
                return True
    return False


def _trusted_chain_hop(client: tuple[str, int], allowlist: Sequence[str]) -> bool:
    if any(entry.strip() == '*' for entry in allowlist):
        return False
    return _trusted(client, allowlist)


def _select_forwarded(
    elements: Sequence[dict[str, str]],
    *,
    client: tuple[str, int] | None,
    allowlist: Sequence[str],
) -> tuple[dict[str, str], tuple[str, int] | None]:
    if not elements:
        return {}, None
    selected_index = len(elements) - 1
    selected_client: tuple[str, int] | None = None
    fallback_port = client[1] if client else 0
    for index in range(len(elements) - 1, -1, -1):
        forwarded_for = elements[index].get('for')
        if not forwarded_for:
            break
        try:
            host, port = _split_host_port(forwarded_for)
        except ValueError:
            break
        if not host:
            break
        selected_index = index
        selected_client = (host, port or fallback_port)
        if not _trusted_chain_hop(selected_client, allowlist):
            break
    return elements[selected_index], selected_client


def _select_x_forwarded_client(
    values: Sequence[str],
    *,
    client: tuple[str, int] | None,
    allowlist: Sequence[str],
) -> tuple[str, int] | None:
    selected: tuple[str, int] | None = None
    fallback_port = client[1] if client else 0
    for value in reversed(values):
        try:
            host, port = _split_host_port(value)
        except ValueError:
            break
        if not host:
            break
        selected = (host, port or fallback_port)
        if not _trusted_chain_hop(selected, allowlist):
            break
    return selected


def _last(values: Sequence[str]) -> str | None:
    return values[-1] if values else None


def resolve_proxy_view(
    headers: Iterable[tuple[bytes, bytes]],
    *,
    client: tuple[str, int] | None,
    server: tuple[str, int] | tuple[str, None] | None,
    scheme: str,
    root_path: str = '',
    enabled: bool = False,
    forwarded_allow_ips: Sequence[str] = (),
) -> ProxyView:
    resolved_root = _normalize_root_path(root_path)
    view = ProxyView(client=client, server=server, scheme=scheme, root_path=resolved_root)
    if not enabled or not _trusted(client, forwarded_allow_ips):
        return view

    header_list = list(headers)
    forwarded_elements = _parse_forwarded(_header_values(header_list, b'forwarded'))
    forwarded, forwarded_client = _select_forwarded(
        forwarded_elements,
        client=client,
        allowlist=forwarded_allow_ips,
    )
    xf_for = _csv_values(_header_values(header_list, b'x-forwarded-for'))
    xf_client = _select_x_forwarded_client(
        xf_for,
        client=client,
        allowlist=forwarded_allow_ips,
    )
    xf_proto = _last(_csv_values(_header_values(header_list, b'x-forwarded-proto')))
    xf_host = _last(_csv_values(_header_values(header_list, b'x-forwarded-host')))
    xf_prefix = _last(_csv_values(_header_values(header_list, b'x-forwarded-prefix')))
    x_script_name = _last(_csv_values(_header_values(header_list, b'x-script-name')))

    if forwarded_client:
        view.client = forwarded_client
    elif xf_client:
        view.client = xf_client

    forwarded_proto = forwarded.get('proto')
    if forwarded_proto:
        view.scheme = forwarded_proto
    elif xf_proto:
        view.scheme = xf_proto

    forwarded_host = forwarded.get('host')
    host_value = forwarded_host or xf_host
    if host_value:
        host, port = _split_host_port(host_value)
        if host:
            current_port = server[1] if server else None
            view.server = (host, port if port is not None else current_port)

    prefix = forwarded.get('path') or xf_prefix or x_script_name
    if prefix:
        normalized = _normalize_root_path(prefix)
        if view.root_path and normalized and normalized != view.root_path:
            combined = _normalize_root_path(view.root_path + '/' + normalized.lstrip('/'))
            view.root_path = combined
        else:
            view.root_path = normalized or view.root_path
    return view


def strip_root_path(path: str, raw_path: bytes, root_path: str) -> tuple[str, bytes]:
    normalized = _normalize_root_path(root_path)
    if not normalized or normalized == '/':
        return path, raw_path
    if path == normalized:
        return '/', b'/'
    if path.startswith(normalized + '/'):
        stripped_path = path[len(normalized):] or '/'
        stripped_raw = raw_path[len(normalized.encode('latin1')):] or b'/'
        return stripped_path, stripped_raw
    return path, raw_path
