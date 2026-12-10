"""The hooks and the installer must run on the oldest Python we support.

Stock macOS ships Python 3.9, and the hook command is plain `python3`. A hook module
that imports something newer (`datetime.UTC` is 3.11) fails on import; the reporter
catches that, logs "import failed; hook disabled" and sends nothing, with no visible
error. These tests run under the repo's Python, so they cannot execute the code on
3.9. They check what breaks there statically: syntax newer than MIN_PYTHON, stdlib
names added after it, and `X | Y` annotations without `from __future__ import
annotations`. They are a guard, not a proof: a run on a real 3.9 is the full check.
"""

from __future__ import annotations

import ast
import os

import pytest

import ccusage
import install
from kirousage import kiro_config

_HERE = os.path.dirname(__file__)
_PLUGIN = os.path.join(_HERE, "..")

# Stdlib names that need a Python newer than 3.9: (module, name) -> first version.
_TOO_NEW = {
    ("datetime", "UTC"): "3.11",
    ("enum", "StrEnum"): "3.11",
    ("typing", "Self"): "3.11",
    ("typing", "Never"): "3.11",
    ("typing", "LiteralString"): "3.11",
    ("typing", "override"): "3.12",
    ("typing", "TypeAlias"): "3.10",
    ("typing", "ParamSpec"): "3.10",
    ("typing", "TypeGuard"): "3.10",
    ("itertools", "pairwise"): "3.10",
    ("contextlib", "aclosing"): "3.10",
    ("asyncio", "TaskGroup"): "3.11",
    ("asyncio", "timeout"): "3.11",
}
_TOO_NEW_MODULES = {"tomllib": "3.11"}


def _shipped_files() -> list[str]:
    """Every file that runs on the user's machine, as the installer ships it."""
    files = [
        os.path.join(_PLUGIN, "installer", "install.py"),
        os.path.join(_PLUGIN, "hooks", "kiro_reporter.py"),
    ]
    kirousage = os.path.dirname(kiro_config.__file__)
    files += [
        os.path.join(kirousage, n)
        for n in sorted(os.listdir(kirousage))
        if n.endswith(".py")
    ]
    core = os.path.dirname(ccusage.__file__)
    files += [os.path.join(core, f"{m}.py") for m in install.CORE_MODULES]
    return files


def violations(source: str) -> list[str]:
    """What in `source` would not run on Python 3.9."""
    tree = ast.parse(source, feature_version=install.MIN_PYTHON)
    found = []
    future_annotations = any(
        isinstance(n, ast.ImportFrom)
        and n.module == "__future__"
        and any(a.name == "annotations" for a in n.names)
        for n in ast.walk(tree)
    )
    aliases: dict[str, str] = {}  # local module name -> module
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                since = _TOO_NEW.get((node.module, a.name))
                if since:
                    found.append(
                        f"line {node.lineno}: {node.module}.{a.name} needs {since}"
                    )
        elif isinstance(node, ast.Import):
            for a in node.names:
                aliases[(a.asname or a.name).split(".")[0]] = a.name
                since = _TOO_NEW_MODULES.get(a.name)
                if since:
                    found.append(f"line {node.lineno}: import {a.name} needs {since}")
        if isinstance(node, ast.ImportFrom) and node.module in _TOO_NEW_MODULES:
            found.append(
                f"line {node.lineno}: {node.module} needs {_TOO_NEW_MODULES[node.module]}"
            )
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            since = _TOO_NEW.get((aliases.get(node.value.id, ""), node.attr))
            if since:
                found.append(
                    f"line {node.lineno}: {aliases[node.value.id]}.{node.attr} needs {since}"
                )
        if isinstance(node, ast.Call) and any(k.arg == "strict" for k in node.keywords):
            if isinstance(node.func, ast.Name) and node.func.id == "zip":
                found.append(f"line {node.lineno}: zip(strict=) needs 3.10")
    if not future_annotations:
        annotations = []
        for node in ast.walk(tree):
            if isinstance(node, ast.arg) and node.annotation:
                annotations.append(node.annotation)
            elif (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.returns
            ):
                annotations.append(node.returns)
            elif isinstance(node, ast.AnnAssign):
                annotations.append(node.annotation)
        for ann in annotations:
            if any(
                isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr)
                for n in ast.walk(ann)
            ):
                found.append(
                    f"line {ann.lineno}: `X | Y` annotation needs 3.10 without "
                    "`from __future__ import annotations`"
                )
    return found


@pytest.mark.parametrize("path", _shipped_files(), ids=os.path.basename)
def test_shipped_module_sticks_to_the_minimum_python(path) -> None:
    with open(path, encoding="utf-8") as fh:
        assert violations(fh.read()) == [], (
            f"{path} does not run on Python {install.MIN_PYTHON}"
        )


def test_the_guard_covers_the_shipped_modules() -> None:
    names = {os.path.basename(p) for p in _shipped_files()}
    assert {
        "install.py",
        "kiro_reporter.py",
        "transcript.py",
        "redact.py",
        "upload.py",
    } <= names


@pytest.mark.parametrize(
    "source",
    [
        "from datetime import UTC, datetime\n",
        "import datetime\nx = datetime.UTC\n",
        "import tomllib\n",
        "from enum import StrEnum\n",
        "from typing import Self\n",
        "x = zip([1], [2], strict=True)\n",
        "def f(x: int | None) -> str | None: ...\n",
        "match 1:\n    case 1: pass\n",
    ],
)
def test_the_guard_catches_what_breaks_on_3_9(source) -> None:
    try:
        assert violations(source)
    except SyntaxError:
        pass  # `match` is rejected outright at feature_version 3.9


@pytest.mark.parametrize(
    "source",
    [
        "from datetime import datetime, timezone\nx = datetime.now(timezone.utc)\n",
        "from __future__ import annotations\ndef f(x: int | None) -> str | None: ...\n",
        "def f(x: 'int | None'): ...\n",
        "import sys\nx = sys.version_info\n",
    ],
)
def test_the_guard_accepts_what_runs_on_3_9(source) -> None:
    assert violations(source) == []
