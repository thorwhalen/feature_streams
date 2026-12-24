"""Test that the declared contents of the wheel follow the folders of the repository."""

from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib")  # python 3.11 and later

ROOT = Path(__file__).parent.parent


def test_every_package_and_module_is_in_the_wheel():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = config["tool"]["hatch"]["build"]["targets"]["wheel"]["only-include"]
    packages = {path.parent.name for path in ROOT.glob("*/__init__.py")}
    modules = {path.name for path in ROOT.glob("*.py")}
    assert packages | modules == set(declared)
    assert "keyboard_stream" in packages and "util.py" in modules


def test_the_required_dependencies_are_declared():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    required = {
        line.split("#")[0].strip()
        for line in lines
        if line.split("#")[0].strip() and "(optional" not in line
    }
    assert required == set(config["project"]["dependencies"])
