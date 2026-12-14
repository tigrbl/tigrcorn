from __future__ import annotations

import argparse


from .policy_surface import flag_help
from .cli_common import _add_flag_pair


def add_limits(parser: argparse.ArgumentParser) -> None:
    limit_group = parser.add_argument_group("Resource / timeouts / concurrency")
    limit_group.add_argument(
        "--timeout-keep-alive",
        type=float,
        default=None,
        help=flag_help("--timeout-keep-alive"),
    )
    limit_group.add_argument(
        "--read-timeout", type=float, default=None, help=flag_help("--read-timeout")
    )
    limit_group.add_argument(
        "--write-timeout", type=float, default=None, help=flag_help("--write-timeout")
    )
    limit_group.add_argument(
        "--timeout-graceful-shutdown",
        type=float,
        default=None,
        help=flag_help("--timeout-graceful-shutdown"),
    )
    limit_group.add_argument(
        "--limit-concurrency",
        type=int,
        default=None,
        help=flag_help("--limit-concurrency"),
    )
    limit_group.add_argument(
        "--max-connections", type=int, default=None, help=flag_help("--max-connections")
    )
    limit_group.add_argument(
        "--max-tasks", type=int, default=None, help=flag_help("--max-tasks")
    )
    limit_group.add_argument(
        "--max-streams", type=int, default=None, help=flag_help("--max-streams")
    )
    limit_group.add_argument(
        "--max-body-size", type=int, default=None, help=flag_help("--max-body-size")
    )
    limit_group.add_argument(
        "--max-header-size", type=int, default=None, help=flag_help("--max-header-size")
    )
    limit_group.add_argument(
        "--http1-max-incomplete-event-size",
        type=int,
        default=None,
        help=flag_help(
            "--http1-max-incomplete-event-size",
            "Cap buffered incomplete HTTP/1.1 request-head bytes before the parser rejects the request",
        ),
    )
    limit_group.add_argument(
        "--http1-buffer-size",
        type=int,
        default=None,
        help=flag_help(
            "--http1-buffer-size",
            "Read-buffer size used for HTTP/1.1 request-head/body incremental reads",
        ),
    )
    limit_group.add_argument(
        "--http1-header-read-timeout",
        type=float,
        default=None,
        help=flag_help(
            "--http1-header-read-timeout",
            "HTTP/1.1 request-head read timeout in seconds; when set it tightens the generic read/keep-alive timeout",
        ),
    )
    _add_flag_pair(
        limit_group,
        "--http1-keep-alive",
        "--no-http1-keep-alive",
        dest="http1_keep_alive",
        help_text=flag_help("--http1-keep-alive", "HTTP/1.1 connection persistence"),
    )
    limit_group.add_argument(
        "--http2-max-concurrent-streams",
        type=int,
        default=None,
        help=flag_help(
            "--http2-max-concurrent-streams",
            "Advertised HTTP/2 MAX_CONCURRENT_STREAMS value for inbound peer-created streams",
        ),
    )
    limit_group.add_argument(
        "--http2-max-headers-size",
        type=int,
        default=None,
        help=flag_help(
            "--http2-max-headers-size",
            "HTTP/2-specific request-header and decoded header-list size cap",
        ),
    )
    limit_group.add_argument(
        "--http2-max-frame-size",
        type=int,
        default=None,
        help=flag_help(
            "--http2-max-frame-size",
            "Advertised HTTP/2 MAX_FRAME_SIZE for inbound peer frames",
        ),
    )
    _add_flag_pair(
        limit_group,
        "--http2-adaptive-window",
        "--no-http2-adaptive-window",
        dest="http2_adaptive_window",
        help_text=flag_help(
            "--http2-adaptive-window", "HTTP/2 adaptive receive-window growth"
        ),
    )
    limit_group.add_argument(
        "--http2-initial-connection-window-size",
        type=int,
        default=None,
        help=flag_help(
            "--http2-initial-connection-window-size",
            "HTTP/2 connection-level receive window target; values below 65535 are clamped to the protocol default",
        ),
    )
    limit_group.add_argument(
        "--http2-initial-stream-window-size",
        type=int,
        default=None,
        help=flag_help(
            "--http2-initial-stream-window-size",
            "Advertised HTTP/2 INITIAL_WINDOW_SIZE for peer-created streams",
        ),
    )
    limit_group.add_argument(
        "--http2-keep-alive-interval",
        type=float,
        default=None,
        help=flag_help(
            "--http2-keep-alive-interval",
            "Idle interval before the server sends an HTTP/2 connection-level PING",
        ),
    )
    limit_group.add_argument(
        "--http2-keep-alive-timeout",
        type=float,
        default=None,
        help=flag_help(
            "--http2-keep-alive-timeout",
            "HTTP/2 keep-alive PING acknowledgement timeout in seconds",
        ),
    )
    limit_group.add_argument(
        "--websocket-max-message-size",
        type=int,
        default=None,
        help=flag_help("--websocket-max-message-size"),
    )
    limit_group.add_argument(
        "--websocket-max-queue",
        type=int,
        default=None,
        help=flag_help(
            "--websocket-max-queue",
            "Maximum queued inbound WebSocket messages before transport backpressure is applied",
        ),
    )
    limit_group.add_argument(
        "--websocket-ping-interval",
        type=float,
        default=None,
        help=flag_help("--websocket-ping-interval"),
    )
    limit_group.add_argument(
        "--websocket-ping-timeout",
        type=float,
        default=None,
        help=flag_help("--websocket-ping-timeout"),
    )
    limit_group.add_argument(
        "--idle-timeout", type=float, default=None, help=flag_help("--idle-timeout")
    )
