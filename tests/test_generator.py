import importlib.util
import os
import re
import stat
import sys

import pytest

from rennari import __version__
from rennari import cli
from rennari.generator import (
    APP,
    LITE,
    GeneratorError,
    Source,
    SOURCE_PATH,
    SOURCE_VERSION,
    default_name,
    generate,
    valid_name,
)

KINDS = [LITE, APP]


def files_of(root):
    return [p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts]


@pytest.mark.parametrize("kind", KINDS)
def test_generated_python_compiles(tmp_path, kind):
    root = generate(kind, "chat_demo", None, str(tmp_path))
    sources = [p for p in files_of(root) if p.suffix == ".py"]
    assert sources
    for path in sources:
        compile(path.read_text(encoding="utf-8"), str(path), "exec")


@pytest.mark.parametrize("kind", KINDS)
def test_no_unexpanded_markers(tmp_path, kind):
    root = generate(kind, "chat_demo", None, str(tmp_path))
    for path in files_of(root):
        assert not re.search(r"__[A-Z]+(_[A-Z]+)*__", path.read_text(encoding="utf-8")), path


@pytest.mark.parametrize("kind", KINDS)
def test_both_yaml_files_share_one_private_token(tmp_path, kind):
    root = generate(kind, "chat_demo", None, str(tmp_path))
    ymls = [p for p in files_of(root) if p.suffix == ".yml"]
    assert len(ymls) == 2

    tokens = {re.search(r"^TOKEN_APP: (\S+)$", p.read_text(), re.M).group(1) for p in ymls}
    assert len(tokens) == 1
    assert len(tokens.pop()) == 48

    if os.name != "nt":
        for path in ymls:
            assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_every_project_gets_a_new_token(tmp_path):
    a = generate(LITE, "one", None, str(tmp_path))
    b = generate(LITE, "two", None, str(tmp_path))
    assert (a / "server.yml").read_text() != (b / "server.yml").read_text()


@pytest.mark.parametrize("kind", KINDS)
def test_generated_config_loads_and_refuses_open_files(tmp_path, kind):
    pytest.importorskip("yaml")
    root = generate(kind, "chat_demo", None, str(tmp_path))

    spec = importlib.util.spec_from_file_location(f"config_{kind}", root / "config.py")
    config = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = config
    spec.loader.exec_module(config)

    server_yml = next(p for p in files_of(root) if p.name == "server.yml")
    client_yml = next(p for p in files_of(root) if p.name == "client.yml")

    server = config.load_server(str(server_yml))
    client = config.load_client(str(client_yml))
    assert (server.host, server.port) == ("127.0.0.1", 8080)
    assert server.token_app == client.token_app
    assert server.serializer == client.serializer == "msgpack"
    assert client.url.startswith("ws://")

    if os.name != "nt":
        server_yml.chmod(0o644)
        with pytest.raises(config.ConfigError, match="private"):
            config.load_server(str(server_yml))
        server_yml.chmod(0o600)

    server_yml.write_text(server_yml.read_text() + "TYPO_KEY: 1\n")
    with pytest.raises(config.ConfigError, match="unknown keys"):
        config.load_server(str(server_yml))


def test_layouts(tmp_path):
    lite = generate(LITE, "a", None, str(tmp_path))
    app = generate(APP, "b", None, str(tmp_path))
    lite_names = {str(p.relative_to(lite)) for p in files_of(lite)}
    app_names = {str(p.relative_to(app)) for p in files_of(app)}
    assert {"server.py", "client.py", "config.py", "server.yml", "client.yml",
            "requirements.txt", ".gitignore", "README.md"} <= lite_names
    assert {"server/__main__.py", "server/events/__init__.py", "server/events/ping.py",
            "server/events/chat.py", "server/server.yml", "client/__main__.py",
            "client/events.py", "client/client.yml", "config.py"} <= app_names


@pytest.mark.parametrize("name", ["", "Chat", "1chat", "has space", "server", "rennari", "a/b", "../x", "x" * 65])
def test_invalid_names(tmp_path, name):
    assert not valid_name(name)
    with pytest.raises(GeneratorError, match="invalid project name"):
        generate(LITE, name, None, str(tmp_path))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("name", ["chat", "chat_demo", "chat-demo", "a1"])
def test_valid_names(name):
    assert valid_name(name)


def test_existing_directory_is_never_replaced(tmp_path):
    (tmp_path / "chat").mkdir()
    (tmp_path / "chat" / "keep.txt").write_text("keep")
    with pytest.raises(GeneratorError):
        generate(LITE, "chat", None, str(tmp_path))
    assert (tmp_path / "chat" / "keep.txt").read_text() == "keep"


def test_sources_write_the_requirement(tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]\nname = 'rennari'\n")

    path_project = generate(LITE, "p", Source(SOURCE_PATH, str(checkout)), str(tmp_path))
    assert "rennari @ file://" in (path_project / "requirements.txt").read_text()

    pinned = generate(LITE, "v", Source(SOURCE_VERSION, "0.2.0"), str(tmp_path))
    assert "rennari==0.2.0" in (pinned / "requirements.txt").read_text()

    default = generate(LITE, "d", None, str(tmp_path))
    assert (default / "requirements.txt").read_text().splitlines()[0] == "rennari"


def test_bad_sources_are_refused(tmp_path):
    with pytest.raises(GeneratorError):
        generate(LITE, "x", Source(SOURCE_VERSION, "latest"), str(tmp_path))
    with pytest.raises(GeneratorError):
        generate(LITE, "y", Source(SOURCE_PATH, str(tmp_path / "missing")), str(tmp_path))
    assert not (tmp_path / "x").exists() and not (tmp_path / "y").exists()


def test_default_names():
    assert default_name(LITE) == "rennari_lite"
    assert default_name(APP) == "rennari_app"


def test_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--version"]) == 0
    assert __version__ in capsys.readouterr().out

    assert cli.main(["generate", "lite_app", "my_chat"]) == 0
    assert (tmp_path / "my_chat" / "server.py").is_file()
    assert "Never commit them" in capsys.readouterr().out

    assert cli.main(["generate", "app"]) == 0
    assert (tmp_path / "rennari_app" / "server" / "__main__.py").is_file()

    assert cli.main(["generate", "lite", "my_chat"]) == 1          # exists
    assert cli.main(["generate", "lite", "Bad Name"]) == 2          # invalid name
    assert cli.main(["generate"]) == 2
    assert cli.main(["generate", "nope"]) == 2
    assert cli.main(["generate", "lite", "--path"]) == 2
    assert cli.main(["--bogus"]) == 2
    assert cli.main([]) == 2


def test_version_matches_pyproject():
    tomllib = pytest.importorskip("tomllib")
    here = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(here, "pyproject.toml"), "rb") as f:
        assert tomllib.load(f)["project"]["version"] == __version__
