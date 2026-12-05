from __future__ import annotations

import os
import sys

from tigrcorn_config.cli_parser import build_parser as build_parser
from tigrcorn_config.load import build_config_from_namespace
from tigrcorn_runtime.server.bootstrap import run_config
from tigrcorn_runtime.server.reloader import PollingReloader
from tigrcorn_runtime.server.supervisor import ServerSupervisor


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments, build a ServerConfig, and hand off to run_config.

    The CLI entrypoint is intentionally config-driven. The stable import-string
    convenience surface lives in :mod:`tigrcorn_runtime.api` as ``serve_import_string``;
    the CLI does not re-expose that helper as a module-level patch seam.
    """
    parser = build_parser()
    effective_argv = list(sys.argv[1:] if argv is None else argv)
    ns = parser.parse_args(effective_argv)
    config = build_config_from_namespace(ns)
    app_target = config.app.target or ns.app
    if not app_target and not config.static_mount_enabled:
        parser.error(
            "an application import string is required (either as APP or in the config file) unless a static mount is configured"
        )

    if config.app.reload and not PollingReloader.is_child_process():
        reloader = PollingReloader(effective_argv, config=config)
        return reloader.run()

    if (
        config.process.workers > 1
        and os.environ.get("TIGRCORN_INTERNAL_RELOADER_CHILD") != "1"
    ):
        supervisor = ServerSupervisor(app_target=app_target, config=config)
        supervisor.run()
        return 0

    config.app.target = app_target
    run_config(config)
    return 0
