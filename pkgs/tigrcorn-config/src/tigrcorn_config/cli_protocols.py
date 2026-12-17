from __future__ import annotations

import argparse


from .policy_surface import flag_help
from .quic_surface import quic_flag_help
from .cli_common import _json_object, _add_flag_pair


def add_protocols(parser: argparse.ArgumentParser) -> None:
    protocol_group = parser.add_argument_group("Protocol / transport")
    protocol_group.add_argument(
        "--http",
        dest="http_versions",
        action="append",
        choices=["1.1", "2", "3"],
        default=None,
        help="Enable an HTTP version",
    )
    protocol_group.add_argument(
        "--protocol",
        dest="protocols",
        action="append",
        choices=[
            "http1",
            "http2",
            "http3",
            "quic",
            "websocket",
            "webtransport",
            "rawframed",
            "custom",
        ],
        default=None,
        help="Enable a listener protocol",
    )
    protocol_group.add_argument(
        "--disable-websocket", action="store_true", default=None
    )
    protocol_group.add_argument(
        "--disable-h2c",
        action="store_true",
        default=None,
        help=flag_help("--disable-h2c"),
    )
    protocol_group.add_argument(
        "--websocket-compression",
        choices=["off", "permessage-deflate"],
        default=None,
        help=flag_help("--websocket-compression"),
    )
    protocol_group.add_argument(
        "--connect-policy",
        choices=["relay", "deny", "allowlist"],
        default=None,
        help=flag_help("--connect-policy"),
    )
    protocol_group.add_argument(
        "--connect-allow",
        action="append",
        default=None,
        help=flag_help(
            "--connect-allow",
            "Repeat or use comma-separated host:port, host, or CIDR entries",
        ),
    )
    protocol_group.add_argument(
        "--trailer-policy",
        choices=["pass", "drop", "strict"],
        default=None,
        help=flag_help("--trailer-policy"),
    )
    protocol_group.add_argument(
        "--content-coding-policy",
        choices=["allowlist", "identity-only", "strict"],
        default=None,
        help=flag_help("--content-coding-policy"),
    )
    protocol_group.add_argument(
        "--content-codings",
        action="append",
        default=None,
        help=flag_help("--content-codings", "Repeat or use comma-separated values"),
    )
    protocol_group.add_argument(
        "--alt-svc",
        action="append",
        default=None,
        help="Advertise Alt-Svc values; repeat or use comma-separated values",
    )
    _add_flag_pair(
        protocol_group,
        "--alt-svc-auto",
        "--no-alt-svc-auto",
        dest="alt_svc_auto",
        help_text="automatic Alt-Svc advertisement for HTTP/3-capable UDP listeners",
    )
    protocol_group.add_argument(
        "--alt-svc-ma",
        type=int,
        default=None,
        help="Alt-Svc max-age for automatic advertisement",
    )
    protocol_group.add_argument(
        "--alt-svc-persist",
        action="store_true",
        default=None,
        help="Set persist=1 on automatic Alt-Svc advertisements",
    )
    protocol_group.add_argument(
        "--quic-require-retry",
        action="store_true",
        default=None,
        help=quic_flag_help("--quic-require-retry"),
    )
    protocol_group.add_argument(
        "--quic-max-datagram-size",
        type=int,
        default=None,
        help=quic_flag_help("--quic-max-datagram-size"),
    )
    protocol_group.add_argument(
        "--quic-idle-timeout",
        type=float,
        default=None,
        help=quic_flag_help("--quic-idle-timeout"),
    )
    protocol_group.add_argument(
        "--ssl-quic-sni",
        action="append",
        metavar="HOST=CHAIN,KEY",
        help="Use a separate certificate chain and key for an exact QUIC SNI hostname (repeatable)",
    )
    protocol_group.add_argument(
        "--quic-early-data-policy",
        choices=["allow", "deny", "require"],
        default=None,
        help=quic_flag_help("--quic-early-data-policy"),
    )
    protocol_group.add_argument(
        "--quic-congestion-control",
        default=None,
        help=quic_flag_help("--quic-congestion-control"),
    )
    protocol_group.add_argument(
        "--quic-congestion-control-options",
        type=_json_object,
        default=None,
        help=quic_flag_help("--quic-congestion-control-options"),
    )
    protocol_group.add_argument(
        "--webtransport-max-sessions",
        type=int,
        default=None,
        help="Maximum concurrently active WebTransport sessions",
    )
    protocol_group.add_argument(
        "--webtransport-max-streams",
        type=int,
        default=None,
        help="Maximum concurrently active WebTransport streams",
    )
    protocol_group.add_argument(
        "--webtransport-max-datagram-size",
        type=int,
        default=None,
        help="Maximum WebTransport datagram payload size",
    )
    protocol_group.add_argument(
        "--webtransport-stream-receive-coalesce-bytes",
        type=int,
        default=None,
        help="Maximum buffered client-stream bytes before emitting an ASGI receive event",
    )
    protocol_group.add_argument(
        "--webtransport-stream-receive-max-delay-ms",
        type=int,
        default=None,
        help="Maximum delay before buffered client-stream bytes are emitted to the ASGI application",
    )
    protocol_group.add_argument(
        "--webtransport-origin",
        action="append",
        default=None,
        help="Allowed WebTransport Origin value; repeat or use comma-separated values",
    )
    protocol_group.add_argument(
        "--webtransport-path", default=None, help="WebTransport CONNECT path prefix"
    )
    protocol_group.add_argument(
        "--webtransport-profile",
        dest="webtransport_profiles",
        action="append",
        default=None,
        help=argparse.SUPPRESS,
    )
    protocol_group.add_argument(
        "--webtransport-preferred-profile", default=None, help=argparse.SUPPRESS
    )
    protocol_group.add_argument(
        "--pipe-mode", choices=["rawframed", "stream"], default=None
    )
    protocol_group.add_argument("--quic-secret", default=None, help=argparse.SUPPRESS)
