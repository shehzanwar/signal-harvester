"""A guard for every test: no live sites, and no writing to the real output folder.

The upload reads each source behind its own error guard, so raising here isn't enough:
what was tried is also kept, and fails the test when it ends. Tests marked `live` or
`slow` are left alone.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_OUTPUT = os.path.normcase(str(Path(__file__).resolve().parent.parent / "output"))
_LOCAL = ("127.", "::1", "localhost", "0.0.0.0")
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT
_tried: list[str] = []
_watching = False


def _real(path: object) -> bool:
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    full = os.path.normcase(os.path.abspath(os.fsdecode(path)))
    return full == _OUTPUT or full.startswith(_OUTPUT + os.sep)


def _refuse(what: str) -> None:
    _tried.append(what)
    raise OSError(f"a test may not {what}")


def _audit(event: str, args: tuple) -> None:
    if not _watching:
        return
    if event == "socket.connect":
        address = args[1]
        if isinstance(address, tuple) and not str(address[0]).startswith(_LOCAL):
            _refuse(f"connect to {address[0]}")
    elif event == "open":
        path, mode, flags = args
        writes = set(mode) & set("wax+") if isinstance(mode, str) else flags & _WRITE_FLAGS
        if writes and _real(path):
            _refuse(f"write {path}")
    elif event == "sqlite3.connect" and _real(args[0]):
        _refuse(f"open the real database {args[0]}")
    elif (event in ("os.remove", "os.rename") and _real(args[0])) or (
        event == "os.mkdir" and _real(args[0]) and not os.path.isdir(args[0])
    ):
        _refuse(f"change {args[0]}")


sys.addaudithook(_audit)


@pytest.fixture(autouse=True)
def _offline_and_out_of_output(request: pytest.FixtureRequest):
    global _watching
    if request.node.get_closest_marker("live") or request.node.get_closest_marker("slow"):
        yield
        return
    _tried.clear()
    _watching = True
    try:
        yield
    finally:
        _watching = False
    if _tried:
        pytest.fail("this test tried to " + "; ".join(sorted(set(_tried))[:5]), pytrace=False)
