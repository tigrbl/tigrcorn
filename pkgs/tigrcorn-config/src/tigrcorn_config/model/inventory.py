from dataclasses import dataclass

from tigrcorn_core.errors import ConfigError


DEFAULT_CLOSED_HISTORY = 32
DEFAULT_ACCESS_HISTORY = 0


@dataclass(slots=True)
class InventoryConfig:
    max_closed_sessions: int = DEFAULT_CLOSED_HISTORY
    max_closed_connections: int = DEFAULT_CLOSED_HISTORY

    max_access_records: int = DEFAULT_ACCESS_HISTORY

    def validate(self) -> None:
        for name in ("max_closed_sessions", "max_closed_connections", "max_access_records"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ConfigError(f"inventory.{name} must be a nonnegative integer")
