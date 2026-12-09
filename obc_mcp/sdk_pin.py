"""The MCP SDK range obc_mcp needs, read from `requirements.txt`.

`requirements.txt` is the one place the range is stated. This module reads it
so that the message shown when the SDK import fails, and the test that holds
the pin to the measured first working version, cannot drift from it.

Standard library only: it has to work when the SDK is missing or broken, and
the CI test job installs nothing.
"""
from __future__ import annotations

import re
from importlib import metadata
from pathlib import Path

REQUIREMENTS = Path(__file__).with_name("requirements.txt")
INSTALL = "pip install -r obc_mcp/requirements.txt"

Version = tuple[int, ...]


def parse_version(text: str) -> Version:
    """Leading numeric release of a version string: '2.0.0rc1' -> (2, 0, 0)."""
    match = re.match(r"\d+(?:\.\d+)*", text.strip())
    if not match:
        raise ValueError(f"not a version: {text!r}")
    return tuple(int(part) for part in match.group(0).split("."))


def _padded(version: Version, width: int = 3) -> Version:
    return version + (0,) * (width - len(version))


def read_pin(path: Path = REQUIREMENTS) -> tuple[str, Version, Version | None]:
    """The `mcp` requirement as (spec, lower bound, upper bound or None).

    Only `>=` and `<` clauses are understood. Anything else raises, so a pin
    rewritten in a form this cannot check fails the test instead of passing it.
    """
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        match = re.fullmatch(r"mcp\s*((?:[<>=!~]=?|===)\s*.+)?", line)
        if not match:
            continue
        spec = re.sub(r"\s+", "", match.group(1) or "")
        lower: Version | None = None
        upper: Version | None = None
        for clause in filter(None, spec.split(",")):
            if clause.startswith(">="):
                lower = parse_version(clause[2:])
            elif clause.startswith("<") and not clause.startswith("<="):
                upper = parse_version(clause[1:])
            else:
                raise ValueError(f"unsupported clause {clause!r} in {path.name}")
        if lower is None:
            raise ValueError(f"the mcp requirement in {path.name} has no >= lower bound")
        return "mcp" + spec, lower, upper
    raise ValueError(f"no mcp requirement in {path}")


def installed_version() -> str | None:
    try:
        return metadata.version("mcp")
    except metadata.PackageNotFoundError:
        return None


def import_failure_message(exc: BaseException, installed: str | None) -> str:
    """What to tell the user when `from mcp.server import MCPServer` fails."""
    spec, lower, upper = read_pin()
    if installed is None:
        return f"The MCP SDK is not installed. obc_mcp needs {spec}. Run: {INSTALL}"
    have = _padded(parse_version(installed))
    if have < _padded(lower):
        return (
            f"MCP SDK {installed} is installed, which is too old: obc_mcp needs {spec}. "
            f"Run: {INSTALL} (it upgrades the SDK)"
        )
    if upper is not None and have >= _padded(upper):
        return (
            f"MCP SDK {installed} is installed, but obc_mcp is written for {spec}. "
            f"Run: {INSTALL} (it installs a version in that range)"
        )
    return (
        f"MCP SDK {installed} is installed and meets {spec}, but importing MCPServer "
        f"failed: {exc!r}. The version is not the problem."
    )
