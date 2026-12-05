from __future__ import annotations

from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib

from tools.package_boundaries import PACKAGE_BOUNDARIES

ROOT = Path(__file__).resolve().parents[1]


def test_catalog_covers_the_python_workspace() -> None:
    catalog = tomllib.loads((ROOT / "index.toml").read_text(encoding="utf-8"))
    entries = {entry["path"]: entry for entry in catalog["packages"]}
    workspace_paths = {
        manifest.parent.relative_to(ROOT).as_posix()
        for manifest in (ROOT / "pkgs").glob("*/pyproject.toml")
    }
    assert len(entries) == len(catalog["packages"])
    assert set(entries) == workspace_paths | {"."}
    for path, entry in entries.items():
        manifest = tomllib.loads(
            (ROOT / path / "pyproject.toml").read_text(encoding="utf-8")
        )
        assert entry["name"] == manifest["project"]["name"], path


def test_catalog_matches_package_dependency_boundaries() -> None:
    catalog = tomllib.loads((ROOT / "index.toml").read_text(encoding="utf-8"))
    layers = {layer["id"]: layer["order"] for layer in catalog["layers"]}
    entries = {entry["name"]: entry for entry in catalog["packages"]}
    distributions = {boundary.distribution for boundary in PACKAGE_BOUNDARIES}

    assert set(entries["tigrcorn"]["dependencies"]) == distributions
    for boundary in PACKAGE_BOUNDARIES:
        entry = entries[boundary.distribution]
        assert layers[entry["layer"]] == boundary.layer
        assert set(entry["dependencies"]) == distributions.intersection(
            boundary.depends_on
        )
