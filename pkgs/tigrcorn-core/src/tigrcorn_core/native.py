"""Resolve the optional wire backend once before listeners start."""

from importlib import import_module
from os import environ


def wire_backend(name):
    if name == "python":
        return None
    if name != "rust":
        raise ValueError("TIGRCORN_WIRE_BACKEND must be python or rust")
    backend = import_module("tigrcorn_native")
    if getattr(backend, "ABI_VERSION", None) != 1:
        raise RuntimeError("incompatible tigrcorn-native ABI")
    return backend


WIRE = wire_backend(environ.get("TIGRCORN_WIRE_BACKEND", "python"))
