"""The advisor reading a schema version 1 manifest (ADR-0008, ADR-0009).

The missing list is checked on three hand-written inventories for each of two
projects: the version 1 test fixture env-monitor-modules (the real project
arrives later, in data/projects/), and the shipped version 0 env-monitor.
Filament is a line per material class, matched to spools by the identity of
their registry records. That version 0 answers did not move is shown apart, in
test_v0_parity.py.
"""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
# What read_inventory returns for a version 0 file holding nothing: obc_mcp's _load
# passes it on whole.
HELD_NOTHING = {"schema_version": 0, "owned": {}, "probably_have": {}, "estimated": None,
                "unidentified": []}
sys.path.insert(0, str(ROOT / "scripts"))

import advisor  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "env-monitor-modules.json"
ENV_MONITOR = ROOT / "data" / "projects" / "env-monitor.json"
HAVE_REAL_REGISTRY = (advisor.DEFAULT_PARTS / "data").is_dir()

BOARD = "boards/placeholder-development-board"
SENSOR = "electronic/placeholder-climate-sensor-breakout"
PIN_COMPATIBLE = "electronic/placeholder-pin-compatible-breakout"
LEAD = "electronic/placeholder-four-way-lead"
DISPLAY = "electronic/placeholder-display"
PETG_SPOOL = "material/stand-in-petg-spool"
PLA_SPOOL = "material/stand-in-pla-spool"
PETG_PELLETS = "material/stand-in-petg-pellets"


def part(pid, name, capabilities=()):
    return {"id": pid, "namespace": pid.split("/")[0], "name": name,
            "attributes": {"capabilities": list(capabilities)}}


def material(pid, name, polymer, form):
    """A material record with the identity block OpenPartsCore's material
    schema requires, for a product that does not exist. The measured values
    that schema also asks for (diameter, net weight) are left out: a stand-in
    is not a product, and a spool is matched by identity, never by a value."""
    return {"id": pid, "namespace": "material", "name": name,
            "attributes": {"identity": {"vendor": "Stand-in", "product": name,
                                        "polymer": polymer, "form": form}}}


REGISTRY = {entry["id"]: entry for entry in (
    part(BOARD, "Placeholder development board", ["gpio", "i2c"]),
    part(SENSOR, "Placeholder climate sensor breakout", ["sensor_read", "i2c"]),
    part(PIN_COMPATIBLE, "Placeholder pin-compatible breakout", ["sensor_read", "i2c"]),
    part(LEAD, "Placeholder four-way lead"),
    part(DISPLAY, "Placeholder display", ["i2c"]),
    material(PETG_SPOOL, "Stand-in PETG spool", "PETG", "filament"),
    material(PLA_SPOOL, "Stand-in PLA spool", "PLA", "filament"),
    material(PETG_PELLETS, "Stand-in PETG pellets", "PETG", "pellet"),
)}


def fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def evaluate(project, owned, registry=REGISTRY):
    return advisor.evaluate(project, owned, registry, None)


def shortfalls(result):
    """The parts half of the missing list: requirement -> how many short."""
    return {gap["requirement"]: gap["qty_short"] for gap in result["gaps"]}


def filament(result):
    """The filament half: material class -> held, missing or unstated."""
    return {line["material"]: line["status"] for line in result["filament"]}


def printed(fn, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn(*args)
    return out.getvalue()


def manifest(requires, bom):
    """A version 1 manifest cut down to what the advisor reads."""
    return {"schema_version": 1, "id": "cut-down", "name": "Cut down",
            "requires": requires, "bom": bom, "printed_parts": None}


def bom_line(ref, pid, alternates=None, optional=False, qty=1):
    return {"ref": ref, "part_id": pid, "qty": qty, "role": None,
            "alternates": alternates, "distributor_hints": None,
            "optional": optional}


class FixtureInventoryTests(unittest.TestCase):
    """env-monitor-modules, version 1, on three inventories."""

    def test_nothing_in_stock(self):
        result = evaluate(fixture(), {})
        self.assertEqual(shortfalls(result), {BOARD: 1, SENSOR: 1, LEAD: 1})
        self.assertEqual(filament(result), {"petg": "missing"})
        self.assertFalse(result["buildable"])
        # The sensor may be bought as itself or as the alternate its bill of
        # materials allows, in that order.
        sensor = next(g for g in result["gaps"] if g["requirement"] == SENSOR)
        self.assertEqual([s["part_id"] for s in sensor["suggestions"]],
                         [SENSOR, PIN_COMPATIBLE])
        # The optional display is short as well, and holds nothing up.
        self.assertEqual([(o["ref"], o["qty_short"]) for o in result["optional"]],
                         [("U3", 1)])

    def test_an_alternate_in_hand_and_a_spool_of_another_class(self):
        result = evaluate(fixture(), {BOARD: 1, PIN_COMPATIBLE: 1, PLA_SPOOL: 1})
        self.assertEqual(shortfalls(result), {LEAD: 1})
        sensor = next(s for s in result["satisfied"] if s["requirement"] == SENSOR)
        self.assertEqual(sensor["allocated"], [{"part_id": PIN_COMPATIBLE, "qty": 1}])
        self.assertEqual(filament(result), {"petg": "missing"})
        self.assertFalse(result["buildable"])

    def test_everything_in_stock(self):
        owned = {BOARD: 1, SENSOR: 1, LEAD: 1, DISPLAY: 1, PETG_SPOOL: 1}
        result = evaluate(fixture(), owned)
        self.assertEqual(shortfalls(result), {})
        self.assertEqual(filament(result), {"petg": "held"})
        self.assertTrue(result["buildable"])
        [line] = result["filament"]
        self.assertEqual(line["spools"], [{"part_id": PETG_SPOOL, "qty": 1}])
        self.assertEqual(line["printed_parts"], ["CASE"])
        [extra] = result["optional"]
        self.assertEqual(extra["allocated"], [{"part_id": DISPLAY, "qty": 1}])
        self.assertEqual(extra["qty_short"], 0)
        # The parts are all here; the case is unknown, as no machines were given.
        self.assertIsNone(result["makeable"])


class FilamentTests(unittest.TestCase):

    def test_the_mass_is_not_estimated_and_the_line_says_why(self):
        [line] = evaluate(fixture(), {})["filament"]
        self.assertIsNone(line["mass_g"])
        self.assertEqual(line["mass_basis"], advisor.MASS_BASIS)

    def test_pellets_of_the_class_are_not_a_spool(self):
        result = evaluate(fixture(), {PETG_PELLETS: 1})
        self.assertEqual(filament(result), {"petg": "missing"})

    def test_a_missing_class_suggests_spools_of_that_class_only(self):
        [line] = evaluate(fixture(), {})["filament"]
        self.assertEqual([s["part_id"] for s in line["suggestions"]], [PETG_SPOOL])

    def test_printed_parts_of_one_class_share_a_line(self):
        project = fixture()
        project["printed_parts"].append(dict(project["printed_parts"][0], ref="LID"))
        [line] = evaluate(project, {PETG_SPOOL: 1})["filament"]
        self.assertEqual(line["printed_parts"], ["CASE", "LID"])

    def test_each_class_is_a_line_of_its_own(self):
        project = fixture()
        project["printed_parts"].append(
            dict(project["printed_parts"][0], ref="KNOB", material="pla"))
        result = evaluate(project, {BOARD: 1, SENSOR: 1, LEAD: 1, PETG_SPOOL: 1})
        self.assertEqual(filament(result), {"petg": "held", "pla": "missing"})
        self.assertFalse(result["buildable"])

    def test_a_part_with_no_material_chosen_holds_nothing_up(self):
        project = fixture()
        project["printed_parts"][0]["material"] = None
        result = evaluate(project, {BOARD: 1, SENSOR: 1, LEAD: 1})
        self.assertEqual(filament(result), {None: "unstated"})
        self.assertTrue(result["buildable"])

    def test_a_spool_a_part_line_took_is_not_counted_again(self):
        project = fixture()
        project["requires"].append({"part_id": PETG_SPOOL, "qty": 1})
        result = evaluate(project, {BOARD: 1, SENSOR: 1, LEAD: 1, PETG_SPOOL: 1})
        self.assertEqual(shortfalls(result), {})
        self.assertEqual(filament(result), {"petg": "missing"})

    def test_filament_is_bought_and_the_case_is_still_made(self):
        # ADR-0006 holds: the case is judged as a made part, and the
        # filament for it is a need, never a made part.
        result = evaluate(fixture(), {})
        self.assertEqual([m["make"] for m in result["fabricate"]], ["placeholder-case"])
        self.assertNotIn("filament:petg", shortfalls(result))

    def test_a_version_0_project_has_no_filament_line(self):
        project = json.loads(ENV_MONITOR.read_text(encoding="utf-8"))
        self.assertTrue(any(r.get("make") for r in project["requires"]))
        self.assertEqual(evaluate(project, {})["filament"], [])


class AlternateTests(unittest.TestCase):

    def test_the_part_itself_is_taken_before_an_alternate(self):
        result = evaluate(fixture(), {BOARD: 1, SENSOR: 1, PIN_COMPATIBLE: 1, LEAD: 1})
        sensor = next(s for s in result["satisfied"] if s["requirement"] == SENSOR)
        self.assertEqual(sensor["allocated"], [{"part_id": SENSOR, "qty": 1}])
        self.assertEqual(sensor["alternates"], [PIN_COMPATIBLE])

    def test_a_need_can_be_met_partly_by_the_part_and_partly_by_an_alternate(self):
        project = manifest([{"part_id": SENSOR, "qty": 2}],
                           [bom_line("U2", SENSOR, [PIN_COMPATIBLE], qty=2)])
        [line] = evaluate(project, {SENSOR: 1, PIN_COMPATIBLE: 1})["satisfied"]
        self.assertEqual(line["allocated"], [{"part_id": SENSOR, "qty": 1},
                                             {"part_id": PIN_COMPATIBLE, "qty": 1}])

    def test_a_line_with_no_alternate_chooses_before_a_line_with_alternates(self):
        # q may be met by p or r. Served first, q would take p, the only part
        # the p line can use, and the project would look short of a p.
        project = manifest(
            [{"part_id": "x/q", "qty": 1}, {"part_id": "x/p", "qty": 1}],
            [bom_line("A", "x/q", ["x/p", "x/r"]), bom_line("B", "x/p")])
        self.assertEqual(shortfalls(evaluate(project, {"x/p": 1, "x/r": 1})), {})

    def test_a_line_with_alternates_chooses_before_a_capability(self):
        registry = {"x/a": part("x/a", "A", ["c"]), "x/b": part("x/b", "B", ["c"])}
        project = manifest(
            [{"capability": "c", "qty": 1}, {"part_id": "x/z", "qty": 1}],
            [bom_line("Z", "x/z", ["x/a"])])
        result = evaluate(project, {"x/a": 1, "x/b": 1}, registry)
        self.assertEqual(shortfalls(result), {})

    def test_lines_sharing_a_part_keep_only_the_alternates_all_of_them_allow(self):
        bom = [bom_line("R1", "x/p", ["x/q", "x/r"]), bom_line("R2", "x/p", ["x/r", "x/s"])]
        self.assertEqual(advisor.alternates_for("x/p", bom), ["x/r"])
        bom.append(bom_line("R3", "x/p"))
        self.assertEqual(advisor.alternates_for("x/p", bom), [])

    def test_a_version_0_project_has_no_alternates_even_with_a_bom_key(self):
        project = {"id": "old", "name": "Old", "requires": [{"part_id": SENSOR, "qty": 1}],
                   "bom": [bom_line("U2", SENSOR, [PIN_COMPATIBLE])]}
        self.assertEqual(shortfalls(evaluate(project, {PIN_COMPATIBLE: 1})), {SENSOR: 1})


class OptionalLineTests(unittest.TestCase):

    def test_an_optional_part_is_never_a_gap_and_never_bought(self):
        result = evaluate(fixture(), {BOARD: 1, SENSOR: 1, LEAD: 1, PETG_SPOOL: 1})
        self.assertTrue(result["buildable"])
        self.assertEqual(result["optional"][0]["qty_short"], 1)
        self.assertEqual(advisor.shopping_list([result], simultaneous=False), [])
        self.assertEqual(advisor.filament_shopping([result]), [])

    def test_an_extra_never_takes_a_part_a_need_could_use(self):
        project = fixture()
        project["bom"][3]["part_id"] = PIN_COMPATIBLE  # U3: an optional second breakout
        result = evaluate(project, {BOARD: 1, PIN_COMPATIBLE: 1, LEAD: 1, PETG_SPOOL: 1})
        self.assertEqual(shortfalls(result), {})
        self.assertEqual(result["optional"][0]["qty_short"], 1)

    def test_a_part_requires_names_is_a_need_even_if_its_line_is_optional(self):
        project = fixture()
        project["requires"].append({"part_id": DISPLAY, "qty": 1})
        result = evaluate(project, {BOARD: 1, SENSOR: 1, LEAD: 1, PETG_SPOOL: 1})
        self.assertEqual(shortfalls(result), {DISPLAY: 1})
        self.assertEqual(result["optional"], [])


class ShoppingAndReportTests(unittest.TestCase):

    def test_filament_is_listed_apart_and_without_a_quantity(self):
        other = fixture()
        other["id"] = "second"
        results = [evaluate(fixture(), {}), evaluate(other, {})]
        items = advisor.shopping_list(results, simultaneous=True)
        self.assertEqual(sorted(i["requirement"] for i in items), sorted([BOARD, SENSOR, LEAD]))
        [spool] = advisor.filament_shopping(results)
        self.assertEqual((spool["material"], spool["unlocks"]),
                         ("petg", ["env-monitor-modules", "second"]))
        self.assertIsNone(spool["mass_g"])

    def test_the_printed_list_puts_filament_after_the_parts(self):
        results = [evaluate(fixture(), {})]
        text = printed(advisor.render_shopping, advisor.shopping_list(results, False),
                       False, advisor.filament_shopping(results))
        self.assertLess(text.index(LEAD), text.index("filament:petg"))

    def test_filament_alone_is_still_something_to_buy(self):
        results = [evaluate(fixture(), {BOARD: 1, SENSOR: 1, LEAD: 1})]
        text = printed(advisor.render_shopping, [], False, advisor.filament_shopping(results))
        self.assertNotIn("Nothing to buy", text)
        self.assertIn("filament:petg", text)

    def test_the_report_names_the_filament_and_the_optional_part(self):
        text = printed(advisor.render, evaluate(fixture(), {}))
        self.assertTrue(text.startswith("[MISSING PARTS]"))
        self.assertIn("NEED filament:petg", text)
        self.assertIn(f"opt  U3 {DISPLAY}", text)


class VersionTests(unittest.TestCase):

    def test_versions_0_and_1_are_read(self):
        self.assertEqual(advisor.manifest_version({}), 0)
        self.assertEqual(advisor.manifest_version({"schema_version": 0}), 0)
        self.assertEqual(advisor.manifest_version(fixture()), 1)

    def test_any_other_version_is_refused(self):
        for version in (2, -1, "1", 1.0, True, None):
            with self.subTest(version=version), self.assertRaises(ValueError):
                advisor.manifest_version({"id": "x", "schema_version": version})

    def test_loading_names_the_file_with_the_unknown_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "later.json").write_text(json.dumps(
                {"schema_version": 2, "id": "later", "name": "Later", "requires": []}),
                encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"later\.json: .*schema_version 2"):
                advisor.load_projects(Path(tmp))

    def test_the_command_line_refuses_it_with_a_message_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "data" / "projects").mkdir(parents=True)
            (tmp / "data" / "projects" / "later.json").write_text(json.dumps(
                {"schema_version": 2, "id": "later", "name": "Later", "requires": []}),
                encoding="utf-8")
            (tmp / "parts" / "data").mkdir(parents=True)
            (tmp / "inventory.json").write_text('{"items": []}', encoding="utf-8")
            argv = ["advisor.py", "what-can-i-build", "--parts", str(tmp / "parts"),
                    "--inventory", str(tmp / "inventory.json")]
            with mock.patch.object(advisor, "ROOT", tmp), \
                    mock.patch.object(sys, "argv", argv), \
                    self.assertRaises(SystemExit) as stopped:
                advisor.main()
        self.assertRegex(str(stopped.exception.code), r"later\.json: .*schema_version 2")


@unittest.skipUnless(HAVE_REAL_REGISTRY, "OpenPartsCore is not checked out beside OpenBuildCore")
class RealRegistryTests(unittest.TestCase):
    """env-monitor, version 0, on three inventories, and the real filament records."""

    @classmethod
    def setUpClass(cls):
        cls.registry = advisor.load_registry(advisor.DEFAULT_PARTS)
        cls.env_monitor = json.loads(ENV_MONITOR.read_text(encoding="utf-8"))

    def evaluate(self, project, owned):
        return advisor.evaluate(project, owned, self.registry, None)

    def test_env_monitor_with_nothing_in_stock(self):
        result = self.evaluate(self.env_monitor, {})
        self.assertEqual(shortfalls(result), {
            "capability:gpio": 1, "electronic/bme280": 1, "electronic/ssd1306": 1,
            "electronic/r-0603": 2, "electronic/c-0603": 2})
        self.assertEqual((result["filament"], result["optional"]), ([], []))

    def test_env_monitor_part_way(self):
        owned = {"boards/esp32-s3": 1, "electronic/bme280": 1, "electronic/r-0603": 1}
        self.assertEqual(shortfalls(self.evaluate(self.env_monitor, owned)), {
            "electronic/ssd1306": 1, "electronic/r-0603": 1, "electronic/c-0603": 2})

    def test_env_monitor_from_the_example_inventory(self):
        owned = advisor.load_inventory(advisor.DEFAULT_INVENTORY, self.registry)
        result = self.evaluate(self.env_monitor, owned)
        self.assertEqual(shortfalls(result), {})
        self.assertTrue(result["buildable"])

    def test_the_real_filament_records_name_their_class(self):
        self.assertEqual(advisor.spool_class(self.registry["material/creality-cr-petg"]), "petg")
        self.assertEqual(advisor.spool_class(self.registry["material/creality-hyper-pla"]), "pla")
        self.assertIsNone(advisor.spool_class(self.registry["boards/esp32-s3"]))

    def test_every_real_record_can_be_asked_its_class(self):
        # A missing class is looked for across the whole registry.
        for pid, entry in self.registry.items():
            with self.subTest(pid=pid):
                advisor.spool_class(entry)

    def test_a_real_petg_spool_meets_the_fixture(self):
        result = self.evaluate(fixture(), {"material/creality-cr-petg": 1})
        self.assertEqual(filament(result), {"petg": "held"})


@unittest.skipUnless(importlib.util.find_spec("mcp"),
                     "needs the MCP SDK, which CI's with-the-sdk job installs")
class McpListProjectsTests(unittest.TestCase):

    def test_each_project_says_its_version_and_an_unstated_difficulty_is_null(self):
        sys.path.insert(0, str(ROOT))
        from obc_mcp import server
        unstated = {"id": "old", "name": "Old", "requires": []}
        written = fixture()
        written["difficulty"] = None
        with mock.patch.object(server, "_load", return_value=({}, HELD_NOTHING, [unstated, written])):
            listed = server.list_projects()
        self.assertEqual([(p["schema_version"], p["difficulty"]) for p in listed],
                         [(0, None), (1, None)])


if __name__ == "__main__":
    unittest.main()
