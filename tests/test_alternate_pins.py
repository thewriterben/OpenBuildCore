"""Tests for alternate_pin_map: where a wired pin goes on a bom line's alternate (ADR-0024).

The functions below are the real records' (OpenPartsCore 24e42ace) cut down to
what the map reads; the shipped-data tests read the records themselves.
"""
import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import validate  # noqa: E402

F = frozenset
ADAFRUIT = "electronic/adafruit-2652-bme280-stemma-qt"
SPARKFUN = "electronic/sparkfun-15440-bme280-qwiic"
FUNCTIONS = {
    ADAFRUIT: {"VIN": F({"power_in"}), "3Vo": F({"power_out"}), "GND": F({"ground"}),
               "SCK": F({"i2c_scl", "spi_sck"}), "SDO": F({"spi_miso", "address_select"}),
               "SDI": F({"i2c_sda", "spi_mosi"}), "CS": F({"spi_cs"})},
    SPARKFUN: {"3V3": F({"power_in"}), "GND": F({"ground"}),
               "SDA": F({"i2c_sda", "spi_mosi"}), "SCL": F({"i2c_scl", "spi_sck"}),
               "ADR": F({"spi_miso", "address_select"}), "CS": F({"spi_cs"})},
}


def manifest(wires, alternates=(SPARKFUN,), part=ADAFRUIT):
    return {
        "bom": [{"ref": "U1", "part_id": "boards/mcu", "alternates": None},
                {"ref": "U2", "part_id": part, "alternates": list(alternates)}],
        "wiring": [{"net": net, "from": f"U1.{net}", "to": f"U2.{pin}"} for net, pin in wires],
    }


def outcomes(rows):
    return [(row["pin"], row["outcome"], row["to"]) for row in rows]


class AlternatePinMapTests(unittest.TestCase):
    def test_each_wired_pin_maps_to_the_one_pin_sharing_a_function(self):
        rows = validate.alternate_pin_map(
            manifest([("3V3", "VIN"), ("GND", "GND"), ("SDA", "SDI"), ("SCL", "SCK")]),
            FUNCTIONS)
        self.assertEqual(outcomes(rows), [("VIN", "mapped", "3V3"), ("GND", "mapped", "GND"),
                                          ("SDI", "mapped", "SDA"), ("SCK", "mapped", "SCL")])
        self.assertEqual({row["alternate"] for row in rows}, {SPARKFUN})

    def test_a_pin_sharing_a_function_with_no_pin_is_listed_not_mapped(self):
        rows = validate.alternate_pin_map(manifest([("3V3", "3Vo")]), FUNCTIONS)
        self.assertEqual(outcomes(rows), [("3Vo", "none", None)])
        self.assertEqual(rows[0]["candidates"], [])

    def test_a_pin_sharing_functions_with_several_pins_is_listed_not_mapped(self):
        functions = dict(FUNCTIONS)
        functions[SPARKFUN] = {"3V3": F({"power_in"}), "GND": F({"ground"}),
                               "SDA": F({"i2c_sda"}), "MOSI": F({"spi_mosi"})}
        rows = validate.alternate_pin_map(manifest([("SDA", "SDI")]), functions)
        self.assertEqual(outcomes(rows), [("SDI", "several", None)])
        self.assertEqual(rows[0]["candidates"], ["SDA", "MOSI"])

    def test_a_record_with_no_pins_is_not_compared_and_named(self):
        rows = validate.alternate_pin_map(
            manifest([("GND", "GND")], alternates=("electronic/other",)), FUNCTIONS)
        self.assertEqual(outcomes(rows), [("GND", "not compared", None)])
        self.assertEqual(rows[0]["unlisted"], "electronic/other")
        rows = validate.alternate_pin_map(
            manifest([("GND", "GND")], part="electronic/other"), FUNCTIONS)
        self.assertEqual(rows[0]["unlisted"], "electronic/other")

    def test_two_pins_on_different_nets_sharing_a_target_clash(self):
        functions = dict(FUNCTIONS)
        functions[ADAFRUIT] = dict(FUNCTIONS[ADAFRUIT], VBAT=F({"power_in"}))
        rows = validate.alternate_pin_map(manifest([("3V3", "VIN"), ("BAT", "VBAT"),
                                                    ("GND", "GND")]), functions)
        self.assertEqual(outcomes(rows), [("VIN", "clash", "3V3"), ("VBAT", "clash", "3V3"),
                                          ("GND", "mapped", "GND")])
        self.assertIn("another wired pin also maps to",
                      validate.alternate_line("p.json", rows[0]))

    def test_two_pins_on_one_net_sharing_a_target_are_mapped(self):
        functions = dict(FUNCTIONS)
        functions[ADAFRUIT] = dict(FUNCTIONS[ADAFRUIT], GND2=F({"ground"}))
        document = manifest([("GND", "GND")])
        document["wiring"].append({"net": "GND", "from": "U1.GND2", "to": "U2.GND2"})
        self.assertEqual(outcomes(validate.alternate_pin_map(document, functions)),
                         [("GND", "mapped", "GND"), ("GND2", "mapped", "GND")])

    def test_a_pin_on_several_wires_is_one_row_per_alternate(self):
        document = manifest([("GND", "GND")])
        document["wiring"].append({"net": "GND", "from": "U2.GND", "to": "U1.GND2"})
        rows = validate.alternate_pin_map(document, FUNCTIONS)
        self.assertEqual(outcomes(rows), [("GND", "mapped", "GND")])

    def test_each_alternate_gets_its_rows_in_order(self):
        functions = dict(FUNCTIONS, **{"electronic/third": {"G": F({"ground"})}})
        rows = validate.alternate_pin_map(
            manifest([("GND", "GND")], alternates=(SPARKFUN, "electronic/third")), functions)
        self.assertEqual([(row["alternate"], row["to"]) for row in rows],
                         [(SPARKFUN, "GND"), ("electronic/third", "G")])

    def test_a_line_without_alternates_or_wires_gives_no_rows(self):
        self.assertEqual(validate.alternate_pin_map(manifest([], alternates=()), FUNCTIONS), [])
        self.assertEqual(validate.alternate_pin_map(manifest([]), FUNCTIONS), [])
        self.assertEqual(validate.alternate_pin_map({}, FUNCTIONS), [])

    def test_a_ref_that_prefixes_another_is_not_confused_with_it(self):
        document = manifest([("GND", "GND")])
        document["bom"].append({"ref": "U22", "part_id": ADAFRUIT, "alternates": None})
        document["wiring"].append({"net": "3V3", "from": "U1.3V3", "to": "U22.VIN"})
        self.assertEqual(outcomes(validate.alternate_pin_map(document, FUNCTIONS)),
                         [("GND", "mapped", "GND")])

    def test_each_outcome_prints_a_line_that_names_the_pin(self):
        row = {"ref": "U2", "pin": "SDI", "alternate": SPARKFUN, "to": None,
               "candidates": ["SDA", "MOSI"], "unlisted": None}
        lines = {outcome: validate.alternate_line("p.json", dict(row, outcome=outcome))
                 for outcome in validate.ALTERNATE_OUTCOMES}
        for outcome, line in lines.items():
            self.assertTrue(line.startswith(f"p.json: U2.SDI on {SPARKFUN}: "), outcome)
        self.assertIn('"SDA", "MOSI"', lines["several"])
        self.assertIn("by hand", lines["none"])


class ShippedAlternateTests(unittest.TestCase):
    parts = validate.ROOT.parent / "OpenPartsCore"

    def setUp(self):
        if not (self.parts / "data").exists():
            self.skipTest("OpenPartsCore not checked out alongside this repo")

    def test_env_monitor_modules_maps_all_eight_pins(self):
        functions = validate.load_pin_functions(self.parts)
        self.assertEqual(set(functions), set(validate.load_pins(self.parts)))
        path = validate.ROOT / "data" / "projects" / "env-monitor-modules.json"
        rows = validate.alternate_pin_map(json.loads(path.read_text(encoding="utf-8")),
                                          functions)
        self.assertEqual([(row["ref"], row["pin"], row["outcome"], row["to"]) for row in rows], [
            ("U2", "VIN", "mapped", "3V3"), ("U2", "GND", "mapped", "GND"),
            ("U2", "SDI", "mapped", "SDA"), ("U2", "SCK", "mapped", "SCL"),
            ("U3", "VIN", "mapped", "3V3"), ("U3", "GND", "mapped", "GND"),
            ("U3", "Data", "mapped", "SDA"), ("U3", "Clk", "mapped", "SCL")])

    def run_main(self, *extra):
        out = io.StringIO()
        environ = {key: value for key, value in os.environ.items() if key != "OBC_STORE"}
        argv = ["validate.py", "--parts", str(self.parts), *extra]
        with mock.patch.dict(os.environ, environ, clear=True), \
                mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = validate.main()
        self.assertEqual(code, 0, out.getvalue())
        return out.getvalue()

    def test_the_command_prints_the_counts_and_only_the_pins_to_wire_by_hand(self):
        out = self.run_main()
        self.assertIn("alternates: 8 wired pin(s) map to one pin of the alternate by a shared "
                      "function; 0 share a function with none, 0 with several, 0 clash, "
                      "0 not compared", out)
        self.assertNotIn("env-monitor-modules.json: U2", out)

    def test_alternates_prints_every_mapping(self):
        out = self.run_main("--alternates")
        self.assertIn(f"  env-monitor-modules.json: U2.SDI on {SPARKFUN}: SDA\n", out)
        self.assertIn("  env-monitor-modules.json: U3.Clk on "
                      "electronic/sparkfun-23453-oled-128x64-qwiic: SCL\n", out)


if __name__ == "__main__":
    unittest.main()
