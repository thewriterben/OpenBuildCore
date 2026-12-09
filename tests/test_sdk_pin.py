"""The MCP SDK pin must admit only versions the server's import works with.

`obc_mcp/requirements.txt` once said `mcp>=1.2` while `server.py` imported
`MCPServer`, which no 1.x release has: the pin admitted versions that could not
run the server, and the failure message told the user to run an install that
changed nothing. These tests hold the pin's lower bound to the measured first
working release, without installing the SDK, so the CI job stays dependency-free.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from obc_mcp import sdk_pin  # noqa: E402

# First released SDK version from which `from mcp.server import MCPServer`
# works. Measured 2026-12-09 by importing `obc_mcp.server` under each version
# (nothing downloaded: venvs built offline from the local uv cache, plus a
# user-site install already on the machine):
#   mcp 1.30.0, Python 3.11.15 (newest 1.x; met the old `>=1.2`): ImportError
#   mcp 2.0.0,  Python 3.14.7: import succeeds, MCPServer with all 8 tools
#   mcp 2.3.0,  Python 3.11.15: import succeeds
# Narrowed first by reading src/mcp/server/__init__.py at every release tag of
# modelcontextprotocol/python-sdk: no 1.x tag exports MCPServer, every 2.x tag
# (2.0.0a1 onward) does. 2.0.0 is the first final release of those.
FIRST_WITH_MCPSERVER = (2, 0, 0)


def padded(version):
    return tuple(version) + (0,) * (3 - len(version))


class PinMatchesImport(unittest.TestCase):
    def test_lower_bound_is_not_below_first_working_release(self):
        _, lower, _ = sdk_pin.read_pin()
        self.assertGreaterEqual(
            padded(lower), FIRST_WITH_MCPSERVER,
            "requirements.txt admits an SDK without mcp.server.MCPServer",
        )

    def test_upper_bound_if_any_is_above_lower(self):
        _, lower, upper = sdk_pin.read_pin()
        if upper is not None:
            self.assertGreater(padded(upper), padded(lower))

    def test_readme_states_the_same_range(self):
        spec, _, _ = sdk_pin.read_pin()
        readme = (ROOT / "obc_mcp" / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"`{spec}`", readme)


class PinParsing(unittest.TestCase):
    def parse(self, text):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "requirements.txt"
            path.write_text(text, encoding="utf-8")
            return sdk_pin.read_pin(path)

    def test_reads_range_and_ignores_comments(self):
        self.assertEqual(
            self.parse("# mcp>=9\nmcp >= 2.0 , <3  # why\n"),
            ("mcp>=2.0,<3", (2, 0), (3,)),
        )

    def test_old_pin_is_caught(self):
        _, lower, _ = self.parse("mcp>=1.2\n")
        self.assertLess(padded(lower), FIRST_WITH_MCPSERVER)

    def test_forms_it_cannot_check_are_refused(self):
        for text in ("mcp\n", "mcp~=2.0\n", "mcp==2.3.0\n", "anyio\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.parse(text)


class FailureMessage(unittest.TestCase):
    exc = ImportError("cannot import name 'MCPServer' from 'mcp.server'")

    def test_missing(self):
        msg = sdk_pin.import_failure_message(self.exc, None)
        self.assertIn("not installed", msg)
        self.assertIn(sdk_pin.read_pin()[0], msg)
        self.assertIn(sdk_pin.INSTALL, msg)

    def test_too_old_names_both_versions(self):
        msg = sdk_pin.import_failure_message(self.exc, "1.30.0")
        self.assertIn("1.30.0", msg)
        self.assertIn("too old", msg)
        self.assertIn(sdk_pin.read_pin()[0], msg)
        self.assertIn(sdk_pin.INSTALL, msg)

    def test_too_new(self):
        _, _, upper = sdk_pin.read_pin()
        if upper is None:
            self.skipTest("no upper bound")
        msg = sdk_pin.import_failure_message(self.exc, ".".join(map(str, upper)) + ".0")
        self.assertIn("written for", msg)

    def test_in_range_does_not_blame_the_version(self):
        msg = sdk_pin.import_failure_message(ImportError("pydantic_core broke"), "2.3.0")
        self.assertIn("pydantic_core broke", msg)
        self.assertNotIn(sdk_pin.INSTALL, msg)


if __name__ == "__main__":
    unittest.main()
