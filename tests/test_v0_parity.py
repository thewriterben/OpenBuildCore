"""Version 0 projects get the answers they got before version 1 was read.

tests/fixtures/advisor_before_v1.py is scripts/advisor.py as it stood at
169586e, the last commit before the advisor read version 1, copied byte for
byte. It is pinned by its git blob id, so an edit to the copy fails here
instead of quietly moving the yardstick.

Both advisors answer for every shipped version 0 project over several
inventories, with and without machines. Their results, shopping lists and
printed reports must match, and the two keys version 1 added must be empty.
A version 1 project in data/projects is left out, since the copy cannot read
one; the eight projects shipped at 169586e must all still be compared.
"""
import contextlib
import hashlib
import importlib.util
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import advisor  # noqa: E402
import machines  # noqa: E402

REFERENCE = ROOT / "tests" / "fixtures" / "advisor_before_v1.py"
# git rev-parse 169586e:scripts/advisor.py
REFERENCE_BLOB = "2801f9a4d1a42c5353bdc3859f9aa9bb441c8b73"
ADDED_IN_V1 = ("filament", "optional")
# The projects data/projects held at 169586e, all version 0.
SHIPPED_BEFORE_V1 = {
    "bird-feeder-cam", "camera-trap", "desk-air-quality", "env-monitor",
    "lora-relay", "macro-keypad", "soil-moisture-nodes", "two-node-mesh",
}

# Stand-ins, so the comparison runs without OpenPartsCore. The shipped
# projects' part ids are absent from it, which exercises "(not in registry)".
STAND_IN = {
    "boards/mcu": {"id": "boards/mcu", "name": "Test MCU",
                   "attributes": {"capabilities": ["gpio", "sensor_read", "i2c"]}},
    "boards/radio": {"id": "boards/radio", "name": "Test radio board",
                     "attributes": {"capabilities": ["gpio", "lora"]}},
    "electronic/sensor": {"id": "electronic/sensor", "name": "Test sensor",
                          "attributes": {"capabilities": ["sensor_read"]}},
}


def load_reference():
    data = REFERENCE.read_bytes()
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    if blob != REFERENCE_BLOB:
        raise AssertionError(f"{REFERENCE.name} is not the file at 169586e "
                             f"(blob {blob}, expected {REFERENCE_BLOB})")
    spec = importlib.util.spec_from_file_location("advisor_before_v1", REFERENCE)
    module = importlib.util.module_from_spec(spec)
    saved = list(sys.path)  # the copy puts its own folder on the path
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = saved
    return module


def printed(fn, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn(*args)
    return out.getvalue()


class VersionZeroParityTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.before = load_reference()
        cls.projects = [p for p in advisor.load_projects(ROOT / "data" / "projects")
                        if advisor.manifest_version(p) == 0]

    def cases(self):
        """(label, registry, owned, machines) for every comparison."""
        declared = machines.load_machines(ROOT / "example" / "machines.json")
        stocks = [("stand-in, empty", STAND_IN, {}),
                  ("stand-in, some", STAND_IN, {"boards/mcu": 1, "electronic/sensor": 2}),
                  ("stand-in, plenty", STAND_IN, {pid: 5 for pid in STAND_IN})]
        if (advisor.DEFAULT_PARTS / "data").is_dir():
            real = advisor.load_registry(advisor.DEFAULT_PARTS)
            stocks += [("real, empty", real, {}),
                       ("real, example", real,
                        advisor.load_inventory(advisor.DEFAULT_INVENTORY, real)),
                       ("real, one of each", real, {pid: 1 for pid in real})]
        for label, registry, owned in stocks:
            for fleet, declared_or_none in (("no machines", None), ("machines", declared)):
                yield f"{label}, {fleet}", registry, owned, declared_or_none

    def test_every_project_shipped_before_version_1_is_still_compared(self):
        # Fails if one of them is removed or rewritten as version 1: its
        # parity would no longer be checked, which has to be a choice.
        missing = SHIPPED_BEFORE_V1 - {p["id"] for p in self.projects}
        self.assertEqual(missing, set(), "no longer compared as version 0")

    def test_results_shopping_lists_and_reports_match(self):
        for label, registry, owned, fleet in self.cases():
            old = [self.before.evaluate(p, owned, registry, fleet) for p in self.projects]
            new = [advisor.evaluate(p, owned, registry, fleet) for p in self.projects]
            with self.subTest(case=label):
                for before, after in zip(old, new):
                    self.assertEqual({k: v for k, v in after.items() if k not in ADDED_IN_V1},
                                     before)
                    self.assertEqual([after[k] for k in ADDED_IN_V1], [[], []])
                    self.assertEqual(printed(advisor.render, after),
                                     printed(self.before.render, before))
                self.assertEqual(advisor.filament_shopping(new), [])
                for simultaneous in (False, True):
                    items = advisor.shopping_list(new, simultaneous)
                    self.assertEqual(items, self.before.shopping_list(old, simultaneous))
                    self.assertEqual(
                        printed(advisor.render_shopping, items, simultaneous, []),
                        printed(self.before.render_shopping, items, simultaneous))


if __name__ == "__main__":
    unittest.main()
