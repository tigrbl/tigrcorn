from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tigrcorn import capabilities
from tigrcorn.cli import main as cli_main
from tigrcorn_certification.artifacts import canonical_json


def test_certify_static_dispatches_to_certification_package(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    mount = tmp_path / "public"
    output = tmp_path / "artifacts"
    mount.mkdir()
    (mount / "asset.txt").write_text("hello", encoding="utf-8")

    rc = cli_main(
        [
            "certify",
            "static",
            "--mount",
            str(mount),
            "--profile",
            "static-origin",
            "--output",
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert rc == 0
    payload = json.loads(captured.out)
    assert payload["passed"] is True
    assert payload["profile"] == "static-origin"

    static_path = output / "static.json"
    manifest_path = output / "manifest.json"
    assert static_path.exists()
    assert manifest_path.exists()
    static_payload = json.loads(static_path.read_text(encoding="utf-8"))
    manifest_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert static_path.read_text(encoding="utf-8") == canonical_json(static_payload)
    assert manifest_path.read_text(encoding="utf-8") == canonical_json(manifest_payload)
    assert static_payload["certification"]["certification_state"] == "certified"
    assert manifest_payload["certification"] == "static"


def test_certify_static_rejects_an_output_file(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    mount = tmp_path / "public"
    mount.mkdir()
    output = tmp_path / "artifacts"
    output.write_bytes(b"keep this file")

    rc = cli_main(["certify", "static", "--mount", str(mount), "--output", str(output)])

    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert str(output) in captured.err
    assert "directory" in captured.err
    assert "Traceback" not in captured.err
    assert output.read_bytes() == b"keep this file"


@pytest.mark.parametrize("filename", ["static.json", "manifest.json"])
def test_certify_static_reports_artifact_write_failure(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    filename: str,
) -> None:
    mount = tmp_path / "public"
    mount.mkdir()
    output = tmp_path / "artifacts"
    target = output / filename
    write_text = Path.write_text

    def fail_write(path: Path, data: str, **kwargs: Any) -> int:
        if path == target:
            raise OSError("disk full")
        return write_text(path, data, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_write)
    rc = cli_main(["certify", "static", "--mount", str(mount), "--output", str(output)])

    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert str(target) in captured.err
    assert "disk full" in captured.err
    assert "Traceback" not in captured.err


def test_certify_unknown_surface_fails_closed(capsys: pytest.CaptureFixture[str]) -> None:
    rc = cli_main(["certify", "unknown"])

    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert "unknown certification surface: unknown" in captured.err


def test_certify_static_fails_closed_when_capability_gate_rejects(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    mount = tmp_path / "public"
    mount.mkdir()

    def reject_static(required: list[str], *, profile: str = "default") -> None:
        raise capabilities.UnsupportedCapabilityError(
            f"capability is not enabled for profile {profile!r}: {required[0]}"
        )

    monkeypatch.setattr(capabilities, "require_supported", reject_static)
    rc = cli_main(
        [
            "certify",
            "static",
            "--mount",
            str(mount),
            "--profile",
            "default",
            "--output",
            str(tmp_path / "artifacts"),
        ]
    )

    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert "delivery.static" in captured.err
