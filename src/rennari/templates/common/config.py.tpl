"""Loads the private YAML files."""

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set

import yaml

_TOKEN_RE = re.compile(r"[A-Za-z0-9._~-]{32,256}")


class ConfigError(Exception):
    pass


@dataclass
class ServerConfig:
    host: str
    port: int
    token_app: str
    allowed_origins: List[str]
    recovery: bool
    serializer: Optional[str]


@dataclass
class ClientConfig:
    url: str
    token_app: str
    serializer: Optional[str]


def _load(path: str, allowed: Set[str]) -> Dict[str, Any]:
    try:
        info = os.stat(path)
    except OSError as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    if os.name != "nt" and info.st_mode & 0o077:
        raise ConfigError(f"{path} must be private: run chmod 600 {path}")

    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping")
    unknown = sorted(str(key) for key in set(data) - allowed)
    if unknown:
        raise ConfigError(f"{path}: unknown keys: {', '.join(unknown)}")
    return data


def _token(path: str, data: Dict[str, Any]) -> str:
    token = data.get("TOKEN_APP")
    if not isinstance(token, str) or not _TOKEN_RE.fullmatch(token) or token == "CHANGE_ME":
        raise ConfigError(f"{path}: TOKEN_APP must be 32-256 characters from A-Za-z0-9._~-")
    return token


def _serializer(path: str, data: Dict[str, Any]) -> Optional[str]:
    value = data.get("SERIALIZER")
    if value not in (None, "msgpack", "json"):
        raise ConfigError(f"{path}: SERIALIZER must be msgpack or json, got {value!r}")
    return value


def load_server(path: str) -> ServerConfig:
    data = _load(path, {"LISTEN", "TOKEN_APP", "ALLOWED_ORIGINS", "RECOVERY", "SERIALIZER"})

    listen = str(data.get("LISTEN", "127.0.0.1:8080"))
    host, sep, port = listen.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise ConfigError(f"{path}: LISTEN must look like 127.0.0.1:8080")

    origins = data.get("ALLOWED_ORIGINS") or []
    if not isinstance(origins, list) or not all(isinstance(o, str) for o in origins):
        raise ConfigError(f"{path}: ALLOWED_ORIGINS must be a list of strings")

    recovery = data.get("RECOVERY", False)
    if not isinstance(recovery, bool):
        raise ConfigError(f"{path}: RECOVERY must be true or false")

    return ServerConfig(
        host=host,
        port=int(port),
        token_app=_token(path, data),
        allowed_origins=origins,
        recovery=recovery,
        serializer=_serializer(path, data),
    )


def load_client(path: str) -> ClientConfig:
    data = _load(path, {"URL", "TOKEN_APP", "SERIALIZER"})
    url = data.get("URL", "ws://127.0.0.1:8080")
    if not isinstance(url, str) or not url.startswith(("ws://", "wss://")):
        raise ConfigError(f"{path}: URL must start with ws:// or wss://")
    return ClientConfig(url=url, token_app=_token(path, data), serializer=_serializer(path, data))
