from __future__ import annotations

import argparse
import json

from tigrcorn_core.constants import SUPPORTED_RUNTIMES

from .policy_surface import flag_help
from .quic_surface import quic_flag_help
from .cli_common import _json_object, _add_flag_pair
from .cli_delivery import add_delivery
from .cli_limits import add_limits
from .cli_protocols import add_protocols

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tigrcorn", description="ASGI3-compatible transport server"
    )
    parser.add_argument(
        "app", nargs="?", help="Application import string in module:attr form"
    )

    app_group = parser.add_argument_group("App / process / development")
    app_group.add_argument(
        "--app-interface",
        choices=["auto", "tigr-asgi-contract", "asgi3"],
        default=None,
        help="Application interface dispatch mode",
    )
    app_group.add_argument(
        "--factory",
        action="store_true",
        default=None,
        help="Treat APP as an application factory",
    )
    app_group.add_argument(
        "--app-dir",
        dest="app_dir",
        default=None,
        help="Add a directory to sys.path before loading the app",
    )
    app_group.add_argument(
        "--reload",
        action="store_true",
        default=None,
        help="Enable development autoreload",
    )
    app_group.add_argument(
        "--reload-dir",
        action="append",
        default=None,
        help="Directory to watch for reload",
    )
    app_group.add_argument(
        "--reload-include",
        action="append",
        default=None,
        help="Glob to include in reload watch set",
    )
    app_group.add_argument(
        "--reload-exclude",
        action="append",
        default=None,
        help="Glob to exclude from reload watch set",
    )
    app_group.add_argument(
        "--workers", type=int, default=None, help="Worker process count"
    )
    app_group.add_argument(
        "--worker-class", default=None, help="Worker implementation class"
    )
    app_group.add_argument(
        "--runtime",
        choices=list(SUPPORTED_RUNTIMES),
        default=None,
        help="Runtime backend for sync entrypoints and worker processes",
    )
    app_group.add_argument("--pid", default=None, help="PID file path")
    app_group.add_argument(
        "--worker-healthcheck-timeout",
        type=float,
        default=None,
        help="Worker startup healthcheck timeout in seconds",
    )
    app_group.add_argument(
        "--config",
        default=None,
        help="Config source: file path (.json, .toml, .yaml, .yml, .py), module:<module>, or object:<module>:<name>",
    )
    app_group.add_argument(
        "--env-file",
        dest="env_file",
        default=None,
        help="Load additional prefixed config values from a dotenv file",
    )
    app_group.add_argument(
        "--env-prefix",
        default=None,
        help="Environment variable prefix for config loading",
    )
    app_group.add_argument("--lifespan", choices=["auto", "on", "off"], default=None)
    app_group.add_argument(
        "--limit-max-requests", type=int, default=None, dest="limit_max_requests"
    )
    app_group.add_argument("--max-requests-jitter", type=int, default=None)

    bind_group = parser.add_argument_group("Listener / binding")
    bind_group.add_argument(
        "--bind", action="append", default=None, help="Bind listener as host:port"
    )
    bind_group.add_argument(
        "--host", default=None, help="Bind host for TCP/UDP listeners"
    )
    bind_group.add_argument(
        "--port", default=None, type=int, help="Bind port for TCP/UDP listeners"
    )
    bind_group.add_argument(
        "--uds", default=None, help="Bind Unix domain socket or pipe path"
    )
    bind_group.add_argument(
        "--fd",
        action="append",
        default=None,
        help="Use an inherited file descriptor listener",
    )
    bind_group.add_argument(
        "--endpoint",
        action="append",
        default=None,
        help="Endpoint / raw listener description",
    )
    bind_group.add_argument(
        "--insecure-bind",
        action="append",
        default=None,
        help="Additional insecure bind alongside TLS listener(s)",
    )
    bind_group.add_argument(
        "--quic-bind", action="append", default=None, help="Additional UDP/QUIC bind"
    )
    bind_group.add_argument(
        "--transport", choices=["tcp", "udp", "unix", "pipe", "inproc"], default=None
    )
    bind_group.add_argument("--reuse-port", action="store_true", default=None)
    bind_group.add_argument("--reuse-address", action="store_true", default=None)
    bind_group.add_argument("--backlog", type=int, default=None)
    bind_group.add_argument(
        "--user", default=None, help="User name or uid to own Unix sockets"
    )
    bind_group.add_argument(
        "--group", default=None, help="Group name or gid to own Unix sockets"
    )
    bind_group.add_argument(
        "--umask",
        default=None,
        help="Umask applied while creating Unix sockets (octal or integer)",
    )

    add_delivery(parser)
    add_limits(parser)
    add_protocols(parser)
    from tigrcorn_config.model.admission import ADMISSION_FIELDS, admission_type
    admission = parser.add_argument_group("Transport admission")
    for name in ADMISSION_FIELDS:
        admission.add_argument(
            "--" + name.replace("_", "-"), type=admission_type(name), default=None, help=flag_help("--"+name.replace("_","-"))
        )
    inventory = parser.add_argument_group("Diagnostic inventory")
    inventory.add_argument(
        "--inventory-max-closed-sessions",
        type=int,
        default=None,
        help="Maximum closed session records per worker (default: 1024, 0: retain none)",
    )
    inventory.add_argument(
        "--inventory-max-closed-connections",
        type=int,
        default=None,
        help="Maximum eligible closed connection records per worker (default: 1024, 0: retain none)",
    )
    return parser
