from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib


ROOT = Path(__file__).resolve().parents[1]

SMOKE_TESTS = {
    "tigrcorn-config": """
        from pathlib import Path

        from tigrcorn_config import build_config, resolve_effective_defaults

        Path("logging.json").write_text('{"logging": {"level": "debug"}}', encoding="utf-8")
        config = build_config(config={
            "logging": {"log_config": "logging.json"},
            "metrics": {
                "statsd_host": "localhost:8125",
                "otel_endpoint": "http://localhost:4318",
            },
        })
        assert config.logging.log_config == "logging.json"
        assert config.metrics.statsd_host == "localhost:8125"
        assert "--port" in resolve_effective_defaults()["cli_parser_defaults_by_flag"]
    """,
    "tigrcorn-http": """
        from tigrcorn_http import parse_range_header, parse_structured_field

        ranges = parse_range_header(b"bytes=1-3", resource_length=5)
        assert [(item.start, item.end) for item in ranges] == [(1, 3)]
        assert parse_structured_field("priority", "u=3")["u"].value == 3
    """,
    "tigrcorn-static": """
        import asyncio
        from pathlib import Path

        from tigrcorn_static import StaticFilesApp

        Path("index.html").write_bytes(b"hello")
        messages = []

        async def receive():
            raise AssertionError("Static response must not read a request body")

        async def send(message):
            messages.append(message)

        scope = {"type": "http", "method": "GET", "path": "/", "headers": [(b"range", b"bytes=1-3")]}
        asyncio.run(StaticFilesApp(".")(scope, receive, send))
        assert messages[0]["status"] == 206
        assert messages[1]["body"] == b"ell"
    """,
}


def _declared_source_paths(distribution: str) -> list[str]:
    package_root = ROOT / "pkgs" / distribution
    manifest = tomllib.loads((package_root / "pyproject.toml").read_text(encoding="utf-8"))
    paths = [str(package_root / "src")]
    for requirement in manifest["project"]["dependencies"]:
        name, _, _ = requirement.partition("==")
        assert name.startswith("tigrcorn-"), requirement
        paths.extend(_declared_source_paths(name))
    return list(dict.fromkeys(paths))


@pytest.mark.parametrize("distribution", SMOKE_TESTS)
def test_standalone_package_entry_points(distribution: str, tmp_path: Path) -> None:
    source_paths = _declared_source_paths(distribution)
    script = f"import sys\nsys.path[:0] = {source_paths!r}\n"
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", script + dedent(SMOKE_TESTS[distribution])],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
