from __future__ import annotations

from importlib import import_module as _import_module
import sys as _sys

_module = _import_module("tigrcorn_certification")
# Aliasing only the package lets Python load the same child under two names
# and overwrite the canonical module's release_gates attribute.
for _child in ("release_gates", "artifacts", "supply_chain"):
    _sys.modules[f"{__name__}.{_child}"] = _import_module(f"tigrcorn_certification.{_child}")
_sys.modules[__name__] = _module
