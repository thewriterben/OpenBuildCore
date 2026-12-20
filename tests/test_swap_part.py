"""Tests for swap_part: a bom line's part replaced by one of its alternates (ADR-0025).

The functions below are the real records' (OpenPartsCore 24e42ace) cut down to
what the pin map reads; the shipped-data tests read the records themselves.
"""
import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import swap_part  # noqa: E402
import validate  # noqa: E402

F = frozenset
ADAFRUIT = "electronic/adafruit-2652-bme280-stemma-qt"
SPARKFUN = "electronic/sparkfun-15440-bme280-qwiic"
OLED = "electronic/adafruit-326-oled-128x64-stemma-qt"
SPARKFUN_OLED = "electronic/sparkfun-23453-oled-128x64-qwiic"
LEAD = "electronic/lead-jst-sh-1.0-4pin"
FUNCTIONS = {
    ADAFRUIT: {"VIN": F({"power_in"}), "3Vo": F({"power_out"}), "GND": F({"ground"}),
               "SCK": F({"i2c_scl", "spi_sck"}), "SDO": F({"spi_miso", "address_select"}),
               "SDI": F({"i2c_sda", "spi_mosi"}), "CS": F({"spi_cs"})},
    SPARKFUN: {"3V3": F({"power_in"}), "GND": F({"ground"}),
               "SDA": F({"i2c_sda", "spi_mosi"}), "SCL": F({"i2c_scl", "spi_sck"}),
               "ADR": F({"spi_miso", "address_select"}), "CS": F({"spi_cs"})},
}
HINT = {"source": "adafruit", "kind": "maker-part-number", "value": "2652",
        "checked_on": "2026-12-13", "region": None, "lead_time_days": None}
I2C = [("3V3", "VIN"), ("GND", "GND"), ("SDA", "SDI"), ("SCL", "SCK")]


def line(ref, part, alternates=None, qty=1, optional=False, hints=None, role="sensor"):
    return {"ref": ref, "part_id": part, "qty": qty, "role": role,
            "alternates": alternates, "distributor_hints": hints, "optional": optional}


def manifest(wires=I2C, alternates=(SPARKFUN,), optional=False, requires=None, extra=()):
    """A version 1 manifest with a board U1 and the Adafruit BME280 as U2."""
    return {
        "schema_version": 1,
        "id": "probe",
        "bom": [line("U1", "boards/mcu", role="controller"),
                line("U2", ADAFRUIT, list(alternates), optional=optional, hints=[dict(HINT)]),
                *extra],
        "requires": requires if requires is not None else [
            {"part_id": "boards/mcu", "qty": 1}, {"part_id": ADAFRUIT, "qty": 1}],
        "wiring": [{"net": net, "from": f"U1.{net}", "to": f"U2.{pin}"} for net, pin in wires],
        "steps": [{"n": 1, "text": "Plug it in.", "parts": ["U1", "U2"]}],
    }


def bom_line(project, ref):
    return next(entry for entry in project["bom"] if entry["ref"] == ref)


class SwapTests(unittest.TestCase):
    def swap(self, project, ref="U2", alternate=SPARKFUN):
        return swap_part.swap(project, ref, alternate, FUNCTIONS)

    def test_each_wire_end_on_the_line_moves_to_its_mapped_pin(self):
        swapped = self.swap(manifest())
        self.assertEqual(swapped["wiring"], [
            {"net": "3V3", "from": "U1.3V3", "to": "U2.3V3"},
            {"net": "GND", "from": "U1.GND", "to": "U2.GND"},
            {"net": "SDA", "from": "U1.SDA", "to": "U2.SDA"},
            {"net": "SCL", "from": "U1.SCL", "to": "U2.SCL"}])

    def test_an_end_on_the_line_is_rewritten_on_either_side_of_a_wire(self):
        project = manifest(wires=[])
        project["wiring"] = [{"net": "SDA", "from": "U2.SDI", "to": "U1.SDA"}]
        self.assertEqual(self.swap(project)["wiring"],
                         [{"net": "SDA", "from": "U2.SDA", "to": "U1.SDA"}])

    def test_a_ref_that_prefixes_another_is_left_alone(self):
        project = manifest(extra=[line("U20", ADAFRUIT)])
        project["requires"][1]["qty"] = 2
        project["wiring"].append({"net": "SDA", "from": "U1.SDA", "to": "U20.SDI"})
        self.assertEqual(self.swap(project)["wiring"][-1]["to"], "U20.SDI")

    def test_the_line_takes_the_alternate_and_the_old_part_takes_its_place(self):
        project = manifest(alternates=("electronic/other", SPARKFUN, "electronic/third"))
        swapped = bom_line(self.swap(project), "U2")
        self.assertEqual(swapped["part_id"], SPARKFUN)
        self.assertEqual(swapped["alternates"],
                         ["electronic/other", ADAFRUIT, "electronic/third"])

    def test_the_distributor_hints_are_dropped_and_the_rest_of_the_line_kept(self):
        swapped = bom_line(self.swap(manifest()), "U2")
        self.assertIsNone(swapped["distributor_hints"])
        self.assertEqual((swapped["qty"], swapped["role"], swapped["optional"]),
                         (1, "sensor", False))

    def test_other_lines_and_the_steps_are_unchanged(self):
        project = manifest()
        swapped = self.swap(project)
        self.assertEqual(bom_line(swapped, "U1"), bom_line(project, "U1"))
        self.assertEqual(swapped["steps"], project["steps"])

    def test_the_printed_parts_are_unchanged(self):
        # ADR-0031: a swap never rewrites a printed part, so a swapped preview
        # can list the shipped ones as they are.
        for printed in (None, [{"ref": "CASE", "model": "probe-case/0.1", "params": None,
                                "file": None, "material": "pla",
                                "fit_critical": ["sensor-window"]}]):
            with self.subTest(printed=printed):
                project = dict(manifest(), printed_parts=copy.deepcopy(printed))
                self.assertEqual(self.swap(project)["printed_parts"], printed)

    def test_the_manifest_given_is_not_changed(self):
        project = manifest()
        before = copy.deepcopy(project)
        self.swap(project)
        self.assertEqual(project, before)

    def test_swapping_back_gives_the_manifest_without_its_hints(self):
        project = manifest()
        back = self.swap(self.swap(project), alternate=ADAFRUIT)
        bom_line(project, "U2")["distributor_hints"] = None
        self.assertEqual(back, project)

    def test_a_line_with_no_wires_is_swapped_with_nothing_to_map(self):
        swapped = self.swap(manifest(wires=[]))
        self.assertEqual(bom_line(swapped, "U2")["part_id"], SPARKFUN)


class RequiresTests(unittest.TestCase):
    def requires_after(self, project, ref="U2"):
        return swap_part.swap(project, ref, SPARKFUN, FUNCTIONS)["requires"]

    def test_the_requirement_for_the_old_part_names_the_alternate_in_its_place(self):
        self.assertEqual(self.requires_after(manifest()), [
            {"part_id": "boards/mcu", "qty": 1}, {"part_id": SPARKFUN, "qty": 1}])

    def test_a_requirement_keeps_its_note(self):
        project = manifest()
        project["requires"][1]["note"] = "the sensor"
        self.assertEqual(self.requires_after(project)[1],
                         {"part_id": SPARKFUN, "qty": 1, "note": "the sensor"})

    def test_a_requirement_without_qty_counts_one(self):
        project = manifest(requires=[{"part_id": "boards/mcu"}, {"part_id": ADAFRUIT}])
        self.assertEqual(self.requires_after(project),
                         [{"part_id": "boards/mcu"}, {"part_id": SPARKFUN, "qty": 1}])

    def test_only_the_lines_count_moves_when_the_old_part_has_other_lines(self):
        project = manifest(extra=[line("U4", ADAFRUIT)])
        project["requires"][1]["qty"] = 2
        self.assertEqual(self.requires_after(project), [
            {"part_id": "boards/mcu", "qty": 1}, {"part_id": ADAFRUIT, "qty": 1},
            {"part_id": SPARKFUN, "qty": 1}])

    def test_the_count_joins_a_requirement_the_alternate_already_has(self):
        project = manifest(extra=[line("U4", SPARKFUN)])
        project["requires"].append({"part_id": SPARKFUN, "qty": 1})
        self.assertEqual(self.requires_after(project), [
            {"part_id": "boards/mcu", "qty": 1}, {"part_id": SPARKFUN, "qty": 2}])

    def test_a_count_spread_over_two_requirements_is_taken_in_order(self):
        project = manifest()
        bom_line(project, "U2")["qty"] = 3
        project["requires"][1:] = [{"part_id": ADAFRUIT, "qty": 2},
                                   {"part_id": ADAFRUIT, "qty": 2}]
        project["bom"].append(line("U4", ADAFRUIT))
        self.assertEqual(self.requires_after(project), [
            {"part_id": "boards/mcu", "qty": 1}, {"part_id": SPARKFUN, "qty": 3},
            {"part_id": ADAFRUIT, "qty": 1}])

    def test_an_optional_lines_swap_leaves_requires_alone(self):
        project = manifest(optional=True, requires=[{"part_id": "boards/mcu", "qty": 1}])
        self.assertEqual(self.requires_after(project), [{"part_id": "boards/mcu", "qty": 1}])

    def test_an_optional_line_leaves_the_count_of_a_required_line_of_its_part(self):
        # U4 holds the Adafruit count; the optional U2 holds none of it to move.
        project = manifest(optional=True, extra=[line("U4", ADAFRUIT)])
        self.assertEqual(self.requires_after(project), project["requires"])

    def test_a_new_requirement_counts_the_alternates_lines_named_by_capability(self):
        # U4 is a SparkFun line counted only by a capability; once U2 is one too,
        # the SparkFun requirement must hold both lines (ADR-0022).
        project = manifest(requires=[{"part_id": "boards/mcu", "qty": 1},
                                     {"part_id": ADAFRUIT, "qty": 1},
                                     {"capability": "sensor.humidity"}],
                           extra=[line("U4", SPARKFUN, qty=2), line("U5", SPARKFUN, optional=True)])
        self.assertEqual(self.requires_after(project), [
            {"part_id": "boards/mcu", "qty": 1}, {"part_id": SPARKFUN, "qty": 3},
            {"capability": "sensor.humidity"}])

    def test_an_inserted_requirement_counts_the_alternates_lines_too(self):
        project = manifest(requires=[{"part_id": "boards/mcu", "qty": 1},
                                     {"part_id": ADAFRUIT, "qty": 2},
                                     {"capability": "sensor.humidity"}],
                           extra=[line("U4", ADAFRUIT), line("U5", SPARKFUN)])
        self.assertEqual(self.requires_after(project), [
            {"part_id": "boards/mcu", "qty": 1}, {"part_id": ADAFRUIT, "qty": 1},
            {"part_id": SPARKFUN, "qty": 2}, {"capability": "sensor.humidity"}])

    def test_the_first_requirement_emptied_is_the_one_renamed(self):
        project = manifest(requires=[
            {"part_id": ADAFRUIT, "qty": 1, "note": "first"},
            {"part_id": "boards/mcu", "qty": 1},
            {"part_id": ADAFRUIT, "qty": 1, "note": "second"}])
        bom_line(project, "U2")["qty"] = 2
        self.assertEqual(self.requires_after(project), [
            {"part_id": SPARKFUN, "qty": 2, "note": "first"},
            {"part_id": "boards/mcu", "qty": 1}])

    def test_a_requirement_by_capability_is_left_alone(self):
        project = manifest(requires=[{"part_id": "boards/mcu", "qty": 1},
                                     {"capability": "sensor.humidity"}])
        self.assertEqual(self.requires_after(project), project["requires"])


class RefusalTests(unittest.TestCase):
    def refused(self, project, ref="U2", alternate=SPARKFUN, functions=FUNCTIONS):
        with self.assertRaises(swap_part.SwapRefused) as caught:
            swap_part.swap(project, ref, alternate, functions)
        return "\n".join(caught.exception.reasons)

    def test_a_pin_sharing_a_function_with_no_pin_refuses_the_swap(self):
        reasons = self.refused(manifest(wires=[("3V3", "3Vo")]))
        self.assertIn("U2.3Vo on electronic/sparkfun-15440-bme280-qwiic: no pin shares", reasons)

    def test_a_pin_sharing_functions_with_several_refuses_and_lists_them(self):
        functions = dict(FUNCTIONS, **{SPARKFUN: dict(FUNCTIONS[SPARKFUN],
                                                       SDA2=F({"i2c_sda"}))})
        reasons = self.refused(manifest(), functions=functions)
        self.assertIn("U2.SDI", reasons)
        self.assertIn('"SDA", "SDA2"', reasons)

    def test_a_clash_refuses_the_swap(self):
        functions = dict(FUNCTIONS, **{SPARKFUN: {"3V3": F({"power_in", "ground"}),
                                                  "SDA": F({"i2c_sda"}),
                                                  "SCL": F({"i2c_scl"})}})
        reasons = self.refused(manifest(), functions=functions)
        self.assertIn("U2.VIN", reasons)
        self.assertIn("U2.GND", reasons)
        self.assertIn("another wired pin also maps to", reasons)

    def test_an_alternate_without_a_pin_list_refuses_a_wired_line(self):
        functions = {ADAFRUIT: FUNCTIONS[ADAFRUIT]}
        self.assertIn("not compared", self.refused(manifest(), functions=functions))

    def test_every_pin_to_wire_by_hand_is_listed_not_only_the_first(self):
        reasons = self.refused(manifest(wires=[("3V3", "3Vo"), ("CS", "CS"), ("X", "SDO")]),
                               alternate=SPARKFUN,
                               functions={ADAFRUIT: FUNCTIONS[ADAFRUIT],
                                          SPARKFUN: {"3V3": F({"power_in"})}})
        for pin in ("3Vo", "CS", "SDO"):
            self.assertIn(f"U2.{pin}", reasons)

    def test_an_unknown_ref_is_refused_with_the_refs_there_are(self):
        reasons = self.refused(manifest(), ref="U9")
        self.assertIn("U9", reasons)
        self.assertIn('"U1", "U2"', reasons)

    def test_a_part_the_line_does_not_list_as_an_alternate_is_refused(self):
        reasons = self.refused(manifest(), alternate="electronic/other")
        self.assertIn("electronic/other", reasons)
        self.assertIn(SPARKFUN, reasons)

    def test_a_version_0_manifest_is_refused(self):
        project = manifest()
        project["schema_version"] = 0
        self.assertIn("version 1", self.refused(project))


class CheckProjectTextTests(unittest.TestCase):
    def test_the_text_given_is_checked_in_place_of_the_file(self):
        path = validate.ROOT / "data" / "projects" / "env-monitor-modules.json"
        errors = validate.check_project(path, set(), set(), {}, {}, text="[]")
        self.assertEqual(errors, ["env-monitor-modules.json: the top level is an array, "
                                  "not an object"])


class NarrowerNotesTests(unittest.TestCase):
    """narrower_notes (ADR-0032), on records cut down to what it reads."""

    OTHER = "electronic/another-bme280"
    FUNCTIONS = {ADAFRUIT: {"VIN": F({"power_in"}), "SDI": F({"i2c_sda"})},
                 SPARKFUN: {"3V3": F({"power_in"}), "SDA": F({"i2c_sda"})},
                 OTHER: {"V+": F({"power_in"}), "DA": F({"i2c_sda"})}}
    PROJECT = {"bom": [{"ref": "U2", "part_id": ADAFRUIT, "alternates": [SPARKFUN, OTHER]}],
               "wiring": [{"net": "3V3", "from": "U1.3V3", "to": "U2.VIN"},
                          {"net": "SDA", "from": "U1.SDA", "to": "U2.SDI"}]}

    def notes(self, domains, alternate=SPARKFUN):
        with mock.patch.object(validate, "load_pin_functions", return_value=self.FUNCTIONS), \
                mock.patch.object(validate, "load_pin_domains", return_value=domains):
            return swap_part.narrower_notes(self.PROJECT, "U2", alternate, Path("unused"))

    def test_only_a_narrower_pin_gets_a_note(self):
        # VIN keeps a range that holds the old one; SDI's does not.
        domains = {ADAFRUIT: {"VIN": (3.0, 5.0), "SDI": (3.0, 5.0)},
                   SPARKFUN: {"3V3": (2.7, 5.5), "SDA": (1.8, 3.6)}}
        self.assertEqual(self.notes(domains), [
            "note: U2.SDI -> SDA: 3 to 5 V -> 1.8 to 3.6 V, narrower: check the supply fits "
            "1.8 to 3.6 V"])

    def test_the_other_alternates_pins_get_no_note(self):
        domains = {ADAFRUIT: {"VIN": (3.0, 5.0), "SDI": (3.0, 5.0)},
                   SPARKFUN: {"3V3": (3.0, 5.0), "SDA": (3.0, 5.0)},
                   self.OTHER: {"V+": (3.3, 3.3), "DA": (3.3, 3.3)}}
        self.assertEqual(self.notes(domains), [])
        self.assertEqual(len(self.notes(domains, alternate=self.OTHER)), 2)


class ShippedSwapTests(unittest.TestCase):
    parts = validate.ROOT.parent / "OpenPartsCore"
    path = validate.ROOT / "data" / "projects" / "env-monitor-modules.json"

    def setUp(self):
        if not (self.parts / "data").exists():
            self.skipTest("OpenPartsCore not checked out alongside this repo")

    def test_both_modules_swap_and_the_result_passes_the_validator(self):
        text = swap_part.swap_file(self.path, "U2", SPARKFUN, self.parts)
        text = swap_part.swap_text(self.path, text, "U3", SPARKFUN_OLED, self.parts)
        swapped = json.loads(text)
        self.assertEqual([wire["to"] for wire in swapped["wiring"]], [
            "U2.3V3", "U2.GND", "U2.SDA", "U2.SCL", "U3.3V3", "U3.GND", "U3.SDA", "U3.SCL"])
        self.assertEqual(swapped["requires"][1], {"part_id": SPARKFUN, "qty": 1})
        provides = validate.load_provides(self.parts)
        errors = validate.check_project(
            self.path, set(provides), set().union(*provides.values()), provides,
            validate.load_pins(self.parts), text=text)
        self.assertEqual(errors, [])

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["swap_part.py", "--parts", str(self.parts), *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = swap_part.main()
        return code, out.getvalue(), err.getvalue()

    def test_the_command_prints_the_swapped_manifest_and_writes_nothing(self):
        before = {p: p.read_bytes() for p in (validate.ROOT / "data").rglob("*") if p.is_file()}
        code, out, err = self.run_main("env-monitor-modules", "U2", SPARKFUN)
        self.assertEqual(code, 0)
        self.assertEqual(err, "".join(
            f"note: U2.{pin}: 3 to 5 V -> 1.8 to 3.6 V, narrower: check the supply fits "
            "1.8 to 3.6 V\n" for pin in ("VIN -> 3V3", "SDI -> SDA", "SCK -> SCL")))
        self.assertEqual(bom_line(json.loads(out), "U2")["part_id"], SPARKFUN)
        after = {p: p.read_bytes() for p in (validate.ROOT / "data").rglob("*") if p.is_file()}
        self.assertEqual(after, before)

    def test_the_notes_change_nothing_printed_and_only_narrower_pins_get_one(self):
        # ADR-0032: the manifest on stdout is swap_file's whatever the ranges,
        # and a pin whose ranges are not stated gets no note.
        _, noted, _ = self.run_main("env-monitor-modules", "U2", SPARKFUN)
        with mock.patch.object(validate, "load_pin_domains", return_value={}):
            code, out, err = self.run_main("env-monitor-modules", "U2", SPARKFUN)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, noted)
        self.assertEqual(out, swap_part.swap_file(self.path, "U2", SPARKFUN, self.parts))

    def test_the_command_takes_a_manifest_file(self):
        code, out, _ = self.run_main("--manifest", str(self.path), "U3", SPARKFUN_OLED)
        self.assertEqual(code, 0)
        self.assertEqual(bom_line(json.loads(out), "U3")["part_id"], SPARKFUN_OLED)

    def test_a_refused_swap_prints_its_reasons_and_no_manifest(self):
        code, out, err = self.run_main("env-monitor-modules", "U2", OLED)
        self.assertEqual((code, out), (1, ""))
        self.assertIn(OLED, err)

    def test_a_board_line_without_alternates_is_refused(self):
        code, out, err = self.run_main("env-monitor-modules", "U1", SPARKFUN)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no alternates", err)

    def test_a_manifest_file_that_is_not_there_is_a_usage_error(self):
        code, out, err = self.run_main("--manifest", str(self.path.with_name("absent.json")),
                                       "U2", SPARKFUN)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)

    def test_an_unknown_project_id_is_a_usage_error(self):
        code, out, _ = self.run_main("no-such-project", "U2", SPARKFUN)
        self.assertEqual((code, out), (2, ""))

    def test_a_manifest_the_validator_refuses_is_not_swapped(self):
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "env-monitor-modules.json"
            project = json.loads(self.path.read_text(encoding="utf-8"))
            project["requires"] = project["requires"][:1]
            bad.write_text(json.dumps(project), encoding="utf-8")
            code, out, err = self.run_main("--manifest", str(bad), "U2", SPARKFUN)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("env-monitor-modules.json does not pass the validator, so it is not swapped",
                      err)
        self.assertNotIn("the swapped manifest", err)

    def test_a_swapped_manifest_the_validator_refuses_is_not_printed(self):
        project = json.loads(self.path.read_text(encoding="utf-8"))
        with mock.patch.object(swap_part, "swap", return_value=dict(project, requires=[])):
            code, out, err = self.run_main("env-monitor-modules", "U2", SPARKFUN)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("the swapped manifest does not pass the validator", err)


if __name__ == "__main__":
    unittest.main()
