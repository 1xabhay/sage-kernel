"""The testbench declares every package it imports.

A package that only arrives through the SDK disappears the day the SDK drops it.
"""

import ast
import re
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "apps/reachy_mini_testbench"
PACKAGE = APP / "reachy_mini_testbench"


def imported() -> set[str]:
    """Return the top-level modules the package imports, without the stdlib's and its own."""
    found = set()
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                found |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                found.add(node.module.split(".")[0])
    return found - sys.stdlib_module_names - {PACKAGE.name}


def declared() -> set[str]:
    """Return the distributions pyproject.toml depends on, as normalised names."""
    dependencies = tomllib.loads((APP / "pyproject.toml").read_text())["project"]["dependencies"]
    return {re.sub(r"[-_.]+", "-", re.match(r"[\w.-]+", d)[0]).lower() for d in dependencies}


def test_every_imported_package_is_a_declared_dependency():
    provides = packages_distributions()
    names = declared()
    undeclared = sorted(
        module
        for module in imported()
        if not names & {re.sub(r"[-_.]+", "-", d).lower() for d in provides.get(module, [module])}
    )
    assert undeclared == []
