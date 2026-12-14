import os
import socket
import sys
from pathlib import Path

import pytest

_OFFLINE_ERROR = (
    "network is forbidden in offline tests "
    "(AGENTS.md: tests and demo must work offline after installation; "
    "no downloads on imports or test collection)"
)
_ORIGINAL_SOCKET: tuple[object, object, object] | None = None


def _blocked_network(*_args, **_kwargs):
    raise AssertionError(_OFFLINE_ERROR)


def _install_network_guard() -> None:
    global _ORIGINAL_SOCKET
    if _ORIGINAL_SOCKET is not None:
        return
    _ORIGINAL_SOCKET = (
        socket.create_connection,
        socket.socket.connect,
        socket.socket.connect_ex,
    )
    socket.create_connection = _blocked_network
    socket.socket.connect = _blocked_network
    socket.socket.connect_ex = _blocked_network


def _restore_network_guard() -> None:
    global _ORIGINAL_SOCKET
    if _ORIGINAL_SOCKET is None:
        return
    create_connection, connect, connect_ex = _ORIGINAL_SOCKET
    socket.create_connection = create_connection
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    _ORIGINAL_SOCKET = None


def pytest_configure(config):
    _install_network_guard()


def pytest_sessionstart(session):
    _install_network_guard()


def pytest_sessionfinish(session, exitstatus):
    _restore_network_guard()


def pytest_unconfigure(config):
    _restore_network_guard()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(socket, "create_connection", _blocked_network)
    monkeypatch.setattr(socket.socket, "connect", _blocked_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked_network)


@pytest.fixture
def project():
    return Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def dbt() -> Path:
    executable = Path(sys.executable).with_name("dbt")
    if executable.is_file():
        return executable
    if os.environ.get("CHESSLAB_REQUIRE_DBT") == "1":
        pytest.fail("dbt is required but the executable is missing")
    pytest.skip("install the optional dbt extra")


@pytest.fixture(scope="session")
def live_eval_stage(tmp_path_factory):
    """Publish the 100-game fixture once per session. No model and no download."""
    from chess_analytics.analyst.live_eval import stage_live_fixture

    root = Path(__file__).resolve().parents[1]
    return stage_live_fixture(root, tmp_path_factory.mktemp("live-eval-100"))
