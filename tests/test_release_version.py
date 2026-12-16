"""
The version of the project is written in three places: ``pyproject.toml``
(which the SBOM reads), the OpenAPI schema and the changelog. They said
different things until 1.0.0; this keeps them in step.
"""
import re
import tomllib
from pathlib import Path

from app.main import app

ROOT = Path(__file__).resolve().parents[1]


def test_pyproject_openapi_and_changelog_have_the_same_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    released = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", changelog, flags=re.MULTILINE)

    assert project["version"] == app.version == released[0]
