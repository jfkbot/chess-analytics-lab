"""Verify that tests/conftest.py refuses network access at import/collection time."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CONFTEST = Path(__file__).resolve().parent / "conftest.py"
_HARNESS = """
import socket, sys, pytest
orig = (socket.create_connection, socket.socket.connect, socket.socket.connect_ex)
rc = pytest.main(["--collect-only", "-q", sys.argv[1]])
after = (socket.create_connection, socket.socket.connect, socket.socket.connect_ex)
assert after == orig, f"socket not restored: {after!r} != {orig!r}"
raise SystemExit(rc)
"""


def _run_collect(tmp_path: Path, body: str) -> subprocess.CompletedProcess[str]:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(exist_ok=True)
    shutil.copy2(CONFTEST, tests_dir / "conftest.py")
    (tests_dir / "test_probe.py").write_text(body, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-c", _HARNESS, str(tests_dir)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "snippet",
    [
        'import socket\nsocket.create_connection(("127.0.0.1", 1), timeout=0.1)\n',
        'import socket\nwith socket.socket() as s:\n    s.connect(("127.0.0.1", 1))\n',
    ],
)
def test_import_time_network_is_refused_and_socket_restored(tmp_path, snippet):
    result = _run_collect(tmp_path, snippet)
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "network is forbidden in offline tests" in output
    assert "AGENTS.md" in output


def test_clean_collection_succeeds_and_restores_socket(tmp_path):
    result = _run_collect(tmp_path, "def test_ok():\n    assert True\n")
    assert result.returncode == 0, result.stdout + result.stderr
