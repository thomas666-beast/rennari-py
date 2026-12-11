"""The ``rennari`` command: ``rennari generate lite_app|app [NAME]``."""

import sys
from typing import List, Optional

from . import __version__
from .generator import (
    APP,
    LITE,
    SOURCE_PATH,
    SOURCE_VERSION,
    GeneratorError,
    Source,
    default_name,
    generate,
)

USAGE = """Usage:
  rennari generate lite_app [NAME] [--path DIR | --version VERSION]   (alias: lite)
  rennari generate app [NAME] [--path DIR | --version VERSION]
  rennari --version
  rennari help

Lite creates one folder with readable server and client programs; App splits
them into server/ and client/ packages with one file per event.
Both use private YAML files that already hold a matching generated TOKEN_APP,
so no token exports are needed.
Defaults: rennari_lite and rennari_app. Existing folders are never replaced.
"""


def _usage_error() -> int:
    sys.stderr.write(USAGE)
    return 2


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        return _usage_error()

    if args[0] in ("help", "--help", "-h") and len(args) == 1:
        sys.stdout.write(USAGE)
        return 0
    if args[0] in ("version", "--version") and len(args) == 1:
        print(f"rennari {__version__}")
        return 0
    if args[0] != "generate":
        return _usage_error()

    positional: List[str] = []
    source: Optional[Source] = None
    rest = args[1:]
    i = 0
    while i < len(rest):
        arg = rest[i]
        if arg in ("--path", "--version"):
            if source is not None or i + 1 >= len(rest):
                return _usage_error()
            value = rest[i + 1]
            if not value or value.startswith("--"):
                return _usage_error()
            source = Source(SOURCE_PATH if arg == "--path" else SOURCE_VERSION, value)
            i += 2
            continue
        if arg.startswith("-"):
            return _usage_error()
        positional.append(arg)
        i += 1

    if not 1 <= len(positional) <= 2:
        return _usage_error()
    if positional[0] in ("lite", "lite_app"):
        kind = LITE
    elif positional[0] == "app":
        kind = APP
    else:
        return _usage_error()
    name = positional[1] if len(positional) == 2 else default_name(kind)

    try:
        created = generate(kind, name, source, ".")
    except GeneratorError as e:
        sys.stderr.write(f"rennari: {e}\n")
        return 2 if str(e).startswith("invalid project name") else 1

    server_cmd, client_cmd = (
        ("python server.py", "python client.py")
        if kind == LITE
        else ("python -m server", "python -m client")
    )
    print(f"Created '{created}'.")
    print("The private YAML files already hold a matching TOKEN_APP. Never commit them.")
    print(
        "From that directory:\n"
        "  python -m venv .venv && . .venv/bin/activate\n"
        "  pip install -r requirements.txt\n"
        f"  {server_cmd}\n"
        f"and in another terminal:\n  {client_cmd}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
