from unittest.mock import Mock

import pytest

from tigrcorn_config.load import build_config
from tigrcorn_core.errors import ConfigError
from tigrcorn_observability.logging import AccessLogger
from tigrcorn_runtime.server.runner import TigrCornServer


def test_default_emits_without_retaining_records():
    logger = Mock()
    access = AccessLogger(logger)
    access.log_http(None, "GET", "/", 200, "HTTP/1.1")
    access.log_ws(None, "/", "open")
    assert logger.info.call_count == 2
    assert access.observability_records.maxlen == 0
    assert not access.observability_records


def test_access_history_plateaus_across_protocols():
    logger = Mock()
    access = AccessLogger(logger, max_access_records=32)
    for index in range(2500):
        access.log_http(None, "GET", f"/{index}", 200, "HTTP/1.1")
        access.log_ws(None, f"/{index}", "open")
    assert logger.info.call_count == 5000
    assert len(access.observability_records) == 32
    assert list(access.observability_records) == [
        call.kwargs["extra"]["observability"] for call in logger.info.call_args_list[-32:]
    ]


@pytest.mark.parametrize("limit", [0, 2])
def test_server_access_history(limit):
    async def app(scope, receive, send):
        pass

    config = build_config(access_log=True)
    config.inventory.max_access_records = limit
    access = TigrCornServer(app, config).access_logger
    access.logger = Mock()
    for _ in range(5):
        access.log_ws(None, "/", "open")
    assert len(access.observability_records) == limit
    assert access.logger.info.call_count == 5


@pytest.mark.parametrize("limit", [-1, True, 1.5, None])
def test_invalid_access_history(limit):
    config = build_config()
    config.inventory.max_access_records = limit
    with pytest.raises(ConfigError, match="max_access_records"):
        config.inventory.validate()
    with pytest.raises(ValueError):
        AccessLogger(Mock(), max_access_records=limit)
