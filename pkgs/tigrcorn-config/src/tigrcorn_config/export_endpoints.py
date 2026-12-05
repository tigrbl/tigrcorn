from __future__ import annotations

import urllib.parse
from urllib.parse import urlparse

STATSD_EXPORT_SCHEMA_VERSION = 'statsd-dogstatsd-v1'
OTEL_EXPORT_SCHEMA_VERSION = 'otlp-http-json-v1'
STATSD_EXPORT_MODES = ('statsd', 'dogstatsd')

def parse_statsd_target(target: str) -> tuple[str, int, str]:
    target = str(target).strip()
    if not target:
        raise ValueError('statsd_host cannot be empty')
    mode = 'statsd'
    if '://' in target:
        parsed = urlparse(target)
        if parsed.scheme not in STATSD_EXPORT_MODES:
            raise ValueError('statsd_host scheme must be statsd:// or dogstatsd://')
        if not parsed.hostname or parsed.port is None:
            raise ValueError('statsd_host URL must include host and port')
        host = parsed.hostname
        port_value = int(parsed.port)
        mode = parsed.scheme
        if port_value <= 0 or port_value > 65535:
            raise ValueError('statsd_host port must be between 1 and 65535')
        return host, port_value, mode
    if target.startswith('[') and ']:' in target:
        host, port = target.rsplit(':', 1)
        host = host[1:-1]
    elif ':' in target:
        host, port = target.rsplit(':', 1)
    else:
        raise ValueError('statsd_host must be host:port')
    port_value = int(port)
    if port_value <= 0 or port_value > 65535:
        raise ValueError('statsd_host port must be between 1 and 65535')
    if not host:
        raise ValueError('statsd_host host cannot be empty')
    return host, port_value, mode


def parse_statsd_host(target: str) -> tuple[str, int]:
    host, port, _mode = parse_statsd_target(target)
    return host, port


def parse_otel_endpoint(endpoint: str) -> str:
    parsed = urllib.parse.urlparse(str(endpoint).strip())
    if parsed.scheme not in {'http', 'https'}:
        raise ValueError('otel_endpoint must use http:// or https://')
    if not parsed.netloc:
        raise ValueError('otel_endpoint must include a network location')
    return urllib.parse.urlunparse(parsed)


def validate_otel_endpoint(endpoint: str | None) -> None:
    if endpoint:
        parse_otel_endpoint(endpoint)
