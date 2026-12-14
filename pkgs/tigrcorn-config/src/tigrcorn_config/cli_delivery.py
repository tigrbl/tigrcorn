from __future__ import annotations

import argparse


from .policy_surface import flag_help
from .cli_common import _add_flag_pair


def add_delivery(parser: argparse.ArgumentParser) -> None:
    static_group = parser.add_argument_group("Static / delivery")
    static_group.add_argument(
        "--static-path-route",
        dest="static_path_route",
        default=None,
        help="HTTP route prefix served from the mounted static directory",
    )
    static_group.add_argument(
        "--static-path-mount",
        dest="static_path_mount",
        default=None,
        help="Filesystem directory mounted at --static-path-route",
    )
    _add_flag_pair(
        static_group,
        "--static-path-dir-to-file",
        "--no-static-path-dir-to-file",
        dest="static_path_dir_to_file",
        help_text="directory index resolution for the mounted static path",
    )
    static_group.add_argument(
        "--static-path-index-file",
        dest="static_path_index_file",
        default=None,
        help="Index file name served when directory index resolution is enabled",
    )
    static_group.add_argument(
        "--static-path-expires",
        dest="static_path_expires",
        type=int,
        default=None,
        help="Static-response cache TTL in seconds; 0 disables caching headers",
    )

    tls_group = parser.add_argument_group("TLS / security")
    tls_group.add_argument(
        "--ssl-certfile",
        default=None,
        help="Certificate for TLS on TCP/Unix or QUIC-TLS on UDP",
    )
    tls_group.add_argument(
        "--ssl-keyfile",
        default=None,
        help="Private key for TLS on TCP/Unix or QUIC-TLS on UDP",
    )
    tls_group.add_argument(
        "--ssl-keyfile-password",
        default=None,
        help="Password for an encrypted private key PEM used by package-owned TLS/QUIC-TLS listeners",
    )
    tls_group.add_argument(
        "--ssl-ca-certs",
        default=None,
        help="Trusted CA bundle for client-certificate verification",
    )
    tls_group.add_argument(
        "--ssl-require-client-cert",
        action="store_true",
        default=None,
        help="Require peer client certificates",
    )
    tls_group.add_argument("--ssl-ciphers", default=None)
    tls_group.add_argument(
        "--ssl-alpn",
        action="append",
        default=None,
        help=flag_help(
            "--ssl-alpn", "ALPN protocol(s); repeat or use comma-separated values"
        ),
    )
    tls_group.add_argument(
        "--ssl-ocsp-mode",
        choices=["off", "soft-fail", "require"],
        default=None,
        help=flag_help("--ssl-ocsp-mode"),
    )
    tls_group.add_argument(
        "--ssl-ocsp-soft-fail",
        action="store_true",
        default=None,
        help=flag_help("--ssl-ocsp-soft-fail"),
    )
    tls_group.add_argument(
        "--ssl-ocsp-cache-size",
        type=int,
        default=None,
        help=flag_help("--ssl-ocsp-cache-size"),
    )
    tls_group.add_argument(
        "--ssl-ocsp-max-age",
        type=float,
        default=None,
        help=flag_help("--ssl-ocsp-max-age"),
    )
    tls_group.add_argument(
        "--ssl-crl-mode",
        choices=["off", "soft-fail", "require"],
        default=None,
        help=flag_help("--ssl-crl-mode"),
    )
    tls_group.add_argument(
        "--ssl-crl",
        default=None,
        help=flag_help(
            "--ssl-crl",
            "Local CRL file (PEM or DER) loaded into the package-owned revocation material set",
        ),
    )
    tls_group.add_argument(
        "--ssl-revocation-fetch",
        choices=["off", "on"],
        default=None,
        help=flag_help("--ssl-revocation-fetch"),
    )
    tls_group.add_argument(
        "--proxy-headers",
        action="store_true",
        default=None,
        help=flag_help("--proxy-headers"),
    )
    tls_group.add_argument(
        "--forwarded-allow-ips",
        action="append",
        default=None,
        help=flag_help(
            "--forwarded-allow-ips",
            "Trusted forwarded-header peers; repeat or use comma-separated values",
        ),
    )
    tls_group.add_argument(
        "--root-path",
        default=None,
        help=flag_help("--root-path", "ASGI root_path mount prefix"),
    )
    tls_group.add_argument(
        "--server-header",
        nargs="?",
        const="tigrcorn",
        default=None,
        help="Enable or override the Server header value",
    )
    tls_group.add_argument(
        "--no-server-header",
        action="store_true",
        default=False,
        help="Disable the Server header",
    )
    _add_flag_pair(
        tls_group,
        "--date-header",
        "--no-date-header",
        dest="date_header",
        help_text="Date header injection",
    )
    tls_group.add_argument(
        "--header",
        dest="headers",
        action="append",
        default=None,
        help="Default response header in name:value form; repeat to add multiple headers",
    )
    tls_group.add_argument(
        "--server-name",
        action="append",
        default=None,
        help="Allowed Host/:authority value; repeat or use comma-separated values",
    )

    log_group = parser.add_argument_group("Logging / observability")
    log_group.add_argument("--log-level", default=None)
    _add_flag_pair(
        log_group,
        "--access-log",
        "--no-access-log",
        dest="access_log",
        help_text="Access logging",
    )
    log_group.add_argument("--access-log-file", default=None)
    log_group.add_argument("--access-log-format", default=None)
    log_group.add_argument("--error-log-file", default=None)
    log_group.add_argument("--log-config", default=None)
    log_group.add_argument("--structured-log", action="store_true", default=None)
    _add_flag_pair(
        log_group,
        "--use-colors",
        "--no-use-colors",
        dest="use_colors",
        help_text="Colorized logging",
    )
    log_group.add_argument(
        "--metrics",
        action="store_true",
        default=None,
        help="Enable the package-owned metrics endpoint/export pipeline",
    )
    log_group.add_argument(
        "--metrics-bind",
        default=None,
        help="Bind the in-process Prometheus-style metrics endpoint as host:port",
    )
    log_group.add_argument(
        "--statsd-host",
        default=None,
        help="Export metrics to StatsD or DogStatsD using host:port, statsd://host:port, or dogstatsd://host:port",
    )
    log_group.add_argument(
        "--otel-endpoint",
        default=None,
        help="Export metrics and spans to the package-owned OTLP-style HTTP collector endpoint",
    )
