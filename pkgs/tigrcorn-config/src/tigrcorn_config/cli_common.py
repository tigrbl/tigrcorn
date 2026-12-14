from __future__ import annotations

import argparse
import json




def _add_flag_pair(
    group: argparse._ArgumentGroup,
    positive: str,
    negative: str,
    *,
    dest: str,
    help_text: str,
) -> None:
    group.add_argument(
        positive, action="store_true", dest=dest, default=None, help=help_text
    )
    group.add_argument(
        negative,
        action="store_false",
        dest=dest,
        default=None,
        help=f"Disable {help_text.lower()}",
    )


def _json_object(value: str) -> dict[str, object]:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(f"invalid JSON object: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("value must be a JSON object")
    return parsed
