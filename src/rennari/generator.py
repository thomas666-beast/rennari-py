"""Project generator: a single-folder "lite" project and a split "app" project."""

import os
import re
import secrets
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import List, Optional, Tuple

LITE = "lite"
APP = "app"

SOURCE_REGISTRY = "registry"
SOURCE_PATH = "path"
SOURCE_VERSION = "version"

_NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+([A-Za-z0-9.+-]*)")

# Names that would shadow a library or a project package.
_RESERVED = {
    "rennari", "server", "client", "config", "events", "test", "tests", "main",
    "asyncio", "json", "yaml", "websockets", "msgpack", "typing", "os", "sys",
    "logging", "argparse", "pip", "setuptools",
}


class GeneratorError(Exception):
    pass


@dataclass
class Source:
    kind: str = SOURCE_REGISTRY
    value: Optional[str] = None


def default_name(kind: str) -> str:
    return "rennari_lite" if kind == LITE else "rennari_app"


def valid_name(name: str) -> bool:
    return bool(_NAME_RE.fullmatch(name)) and name not in _RESERVED


def valid_version(version: str) -> bool:
    return bool(_VERSION_RE.fullmatch(version))


def _files(kind: str) -> List[Tuple[str, str, int]]:
    """(destination, template, mode) for every generated file."""
    if kind == LITE:
        return [
            ("requirements.txt", "common/requirements.txt.tpl", 0o644),
            (".gitignore", "lite/gitignore.tpl", 0o644),
            ("README.md", "lite/README.md.tpl", 0o644),
            ("server.yml", "common/server.yml.tpl", 0o600),
            ("client.yml", "common/client.yml.tpl", 0o600),
            ("config.py", "common/config.py.tpl", 0o644),
            ("server.py", "lite/server.py.tpl", 0o644),
            ("client.py", "lite/client.py.tpl", 0o644),
        ]
    if kind == APP:
        return [
            ("requirements.txt", "common/requirements.txt.tpl", 0o644),
            (".gitignore", "app/gitignore.tpl", 0o644),
            ("README.md", "app/README.md.tpl", 0o644),
            ("config.py", "common/config.py.tpl", 0o644),
            ("server/server.yml", "common/server.yml.tpl", 0o600),
            ("server/__init__.py", "app/package_init.py.tpl", 0o644),
            ("server/__main__.py", "app/server_main.py.tpl", 0o644),
            ("server/events/__init__.py", "app/events_init.py.tpl", 0o644),
            ("server/events/ping.py", "app/events_ping.py.tpl", 0o644),
            ("server/events/chat.py", "app/events_chat.py.tpl", 0o644),
            ("client/client.yml", "common/client.yml.tpl", 0o600),
            ("client/__init__.py", "app/package_init.py.tpl", 0o644),
            ("client/__main__.py", "app/client_main.py.tpl", 0o644),
            ("client/events.py", "app/client_events.py.tpl", 0o644),
        ]
    raise GeneratorError(f"unknown project kind {kind!r}")


def _requirement(source: Source) -> str:
    if source.kind == SOURCE_REGISTRY:
        return "rennari"
    if source.kind == SOURCE_VERSION:
        if not source.value or not valid_version(source.value):
            raise GeneratorError(
                f"invalid version {source.value!r} (use a release such as 0.1.0)"
            )
        return f"rennari=={source.value}"
    if source.kind == SOURCE_PATH:
        path = Path(source.value or "").expanduser().resolve()
        if not path.is_dir() or not (path / "pyproject.toml").is_file():
            raise GeneratorError(f"cannot use path {source.value!r}: no pyproject.toml found")
        return f"rennari @ {path.as_uri()}"
    raise GeneratorError("unknown source")


def _template(name: str) -> str:
    return (
        resources.files("rennari")
        .joinpath("templates")
        .joinpath(*name.split("/"))
        .read_text(encoding="utf-8")
    )


def generate(
    kind: str,
    name: str,
    source: Optional[Source] = None,
    base: str = ".",
) -> Path:
    """Create base/name from the templates.

    Never replaces an existing directory, and removes everything it wrote if a
    step fails.
    """
    if not valid_name(name):
        raise GeneratorError(
            f"invalid project name {name!r} (use lowercase letters, digits, '-' or '_', "
            "starting with a letter, e.g. chat_demo)"
        )
    source = source or Source()
    specs = _files(kind)
    requirement = _requirement(source)
    token = secrets.token_hex(24)

    server_config = "server.yml" if kind == LITE else "server/server.yml"
    client_config = "client.yml" if kind == LITE else "client/client.yml"
    replacements = {
        "__NAME__": name,
        "__REQUIREMENT__": requirement,
        "__TOKEN_APP__": token,
        "__SERVER_CONFIG__": server_config,
        "__CLIENT_CONFIG__": client_config,
    }

    rendered = []
    for dest, tpl, mode in specs:
        text = _template(tpl)
        for marker, value in replacements.items():
            text = text.replace(marker, value)
        rendered.append((dest, text, mode))

    root = Path(base) / name
    try:
        root.mkdir()
    except OSError as e:
        raise GeneratorError(
            f"cannot create {str(root)!r} (existing destinations are not overwritten): {e}"
        ) from e

    written: List[Path] = []
    dirs: List[Path] = [root]
    try:
        for dest, text, mode in rendered:
            path = root / dest
            missing = []
            cursor = path.parent
            while not cursor.exists():
                missing.append(cursor)
                cursor = cursor.parent
            for directory in reversed(missing):
                directory.mkdir()
                dirs.append(directory)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            written.append(path)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
    except Exception as e:
        for path in reversed(written):
            try:
                path.unlink()
            except OSError:
                pass
        for directory in reversed(dirs):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise GeneratorError(f"cannot write project: {e}") from e

    return root
