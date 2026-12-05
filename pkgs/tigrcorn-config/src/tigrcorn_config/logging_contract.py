from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .files import ConfigFileError, load_config_source


class LoggingConfigError(RuntimeError):
    pass


_ALLOWED_PROFILE_KEYS = {
    'level',
    'structured',
    'access_log',
    'access_log_file',
    'access_log_format',
    'error_log_file',
    'format',
    'stream',
    'syslog_app_name',
    'syslog_enterprise_id',
    'syslog_msgid',
    'syslog_procid',
    'use_colors',
}


@dataclass(slots=True)
class ResolvedLoggingConfig:
    level: str = 'info'
    structured: bool = False
    access_log: bool = True
    access_log_file: str | None = None
    access_log_format: str | None = None
    error_log_file: str | None = None
    format: str = 'default'
    stream: bool = True
    syslog_app_name: str = 'tigrcorn'
    syslog_enterprise_id: int = 32473
    syslog_msgid: str = '-'
    syslog_procid: str = '-'
    use_colors: bool | None = None
    log_config: str | None = None
    dict_config: dict[str, Any] | None = None
    explicit_fields: tuple[str, ...] = ()


def _coerce_profile_bool(name: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    raise LoggingConfigError(f'logging profile {name!r} must be a boolean')


def load_logging_profile(path: str | Path) -> dict[str, Any]:
    try:
        payload = load_config_source(path)
    except ConfigFileError as exc:
        raise LoggingConfigError(str(exc)) from exc
    if 'logging' in payload and isinstance(payload['logging'], Mapping):
        payload = dict(payload['logging'])
    if not isinstance(payload, Mapping):
        raise LoggingConfigError('log_config must resolve to a mapping or a top-level logging mapping')
    if 'version' in payload:
        return {'dict_config': dict(payload)}
    unknown = sorted(set(payload) - _ALLOWED_PROFILE_KEYS)
    if unknown:
        raise LoggingConfigError(f'log_config contains unsupported keys: {unknown}')
    result: dict[str, Any] = {}
    for key, value in payload.items():
        if key in {'structured', 'access_log', 'stream', 'use_colors'}:
            result[key] = _coerce_profile_bool(key, value)
        elif key in {
            'level',
            'access_log_file',
            'access_log_format',
            'error_log_file',
            'format',
            'syslog_app_name',
            'syslog_procid',
            'syslog_msgid',
        }:
            if value is not None and not isinstance(value, str):
                raise LoggingConfigError(f'logging profile {key!r} must be a string or null')
            result[key] = value
        elif key == 'syslog_enterprise_id':
            if not isinstance(value, int) or value <= 0:
                raise LoggingConfigError("logging profile 'syslog_enterprise_id' must be a positive integer")
            result[key] = value
    if result.get('format') not in {None, 'default', 'json', 'rfc5424'}:
        raise LoggingConfigError("logging profile 'format' must be one of default, json, or rfc5424")
    return result


def resolve_logging_config(level: str = 'info', *, config: Any | None = None) -> ResolvedLoggingConfig:
    resolved = ResolvedLoggingConfig(level=level)
    if config is None:
        return resolved

    explicit_fields = tuple(sorted(set(getattr(config, 'explicit_fields', []) or ())))
    log_config_path = getattr(config, 'log_config', None)
    if log_config_path:
        file_profile = load_logging_profile(log_config_path)
        for key, value in file_profile.items():
            if hasattr(resolved, key):
                setattr(resolved, key, value)
        resolved.log_config = str(log_config_path)

    source_fields = (
        'level',
        'structured',
        'access_log',
        'access_log_file',
        'access_log_format',
        'error_log_file',
        'use_colors',
    )
    if not log_config_path:
        for field_name in source_fields:
            value = getattr(config, field_name, getattr(resolved, field_name))
            setattr(resolved, field_name, value)
    else:
        for field_name in explicit_fields:
            if field_name in source_fields:
                setattr(resolved, field_name, getattr(config, field_name, getattr(resolved, field_name)))

    resolved.explicit_fields = explicit_fields
    return resolved


def validate_logging_contract(config: Any | None) -> None:
    if config is None:
        return
    if getattr(config, 'log_config', None):
        resolve_logging_config(getattr(config, 'level', 'info'), config=config)
