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
        # The words hold for a board too, whose record may list its pins and
        # is still not read for their functions (ADR-0042).
        self.assertTrue(validate.alternate_line("p.json", rows[0]).endswith(
            ": not compared; the record of electronic/other lists no module pin "
            "of that name"), validate.alternate_line("p.json", rows[0]))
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


ROW = {"ref": "U2", "part": ADAFRUIT, "alternate": SPARKFUN, "pin": "VIN", "to": "3V3"}


class SwapVoltageTests(unittest.TestCase):
    """swap_voltage and its text (ADR-0032): a mapped pin's range on each part."""

    def verdict(self, old, new):
        domains = {ADAFRUIT: {"VIN": old}, SPARKFUN: {"3V3": new}}
        return validate.swap_voltage(ROW, domains)

    def test_a_range_that_does_not_hold_the_old_one_is_narrower(self):
        self.assertEqual(self.verdict((3.0, 5.0), (1.8, 3.6)),
                         {"from_v": [3.0, 5.0], "to_v": [1.8, 3.6], "voltage": "narrower"})
        # Shifted, not narrower in width, but it does not hold 3.0 V: narrower
        # is "does not hold all of it" (Benji's choice).
        self.assertEqual(self.verdict((3.0, 5.0), (3.3, 5.5))["voltage"], "narrower")
        self.assertEqual(self.verdict((3.0, 5.0), (2.7, 4.9))["voltage"], "narrower")

    def test_the_same_range_or_a_wider_one_is_same_or_wider(self):
        self.assertEqual(self.verdict((3.3, 3.3), (3.3, 3.3))["voltage"], "same or wider")
        self.assertEqual(self.verdict((3.3, 3.3), (3.0, 5.0))["voltage"], "same or wider")
        self.assertEqual(self.verdict((1.8, 3.6), (1.8, 3.6))["voltage"], "same or wider")

    def test_a_pin_with_no_range_on_either_side_is_not_stated(self):
        for old, new in (((3.0, 5.0), None), (None, (1.8, 3.6)), (None, None)):
            self.assertEqual(self.verdict(old, new)["voltage"], "not stated")
        self.assertEqual(validate.swap_voltage(ROW, {}),
                         {"from_v": None, "to_v": None, "voltage": "not stated"})

    def test_a_record_gives_each_pin_its_domains_range(self):
        entry = {"module": {
            "domains": [{"name": "vin", "min_v": 3.0, "max_v": 5.0},
                        {"name": "v3", "min_v": 3.3, "max_v": 3.3}],
            "pins": [{"name": "VIN", "functions": ["power_in"], "domain": "vin"},
                     {"name": "3Vo", "functions": ["power_out"], "domain": "v3"},
                     {"name": "GND", "functions": ["ground"]}]}}
        self.assertEqual(validate.pin_domains_of(entry),
                         {"VIN": (3.0, 5.0), "3Vo": (3.3, 3.3), "GND": None})
        self.assertIsNone(validate.pin_domains_of({"module": {"domains": [], "pins": []}}))
        self.assertIsNone(validate.pin_domains_of({"part_kind": "board"}))

    def test_the_text_flags_a_narrower_pin_with_the_range_to_check(self):
        row = dict(ROW, **self.verdict((3.0, 5.0), (1.8, 3.6)))
        self.assertEqual(validate.voltage_line(row),
                         "VIN -> 3V3: 3 to 5 V -> 1.8 to 3.6 V, "
                         "narrower: check the supply fits 1.8 to 3.6 V")
        row = dict(ROW, **self.verdict((3.3, 3.3), (3.0, 5.0)))
        self.assertEqual(validate.voltage_line(row),
                         "VIN -> 3V3: 3.3 V -> 3 to 5 V, same or wider")
        row = dict(ROW, **self.verdict(None, (3.0, 5.0)))
        self.assertEqual(validate.voltage_line(row),
                         "VIN -> 3V3: no voltage stated for one pin or both")


class ShippedAlternateTests(unittest.TestCase):
    parts = validate.ROOT.parent / "OpenPartsCore"

    def setUp(self):
        if not (self.parts / "data").exists():
            self.skipTest("OpenPartsCore not checked out alongside this repo")

    def test_env_monitor_modules_maps_all_eight_pins(self):
        functions = validate.load_pin_functions(self.parts)
        # A board's pads are read for their names only (ADR-0042), so the
        # function loader lists every module record load_pins does and no board.
        listed = set(validate.load_pins(self.parts))
        self.assertLessEqual(set(functions), listed)
        self.assertEqual({part for part in listed - set(functions)
                          if not part.startswith("boards/")}, set())
        self.assertFalse([part for part in functions if part.startswith("boards/")])
        path = validate.ROOT / "data" / "projects" / "env-monitor-modules.json"
        rows = validate.alternate_pin_map(json.loads(path.read_text(encoding="utf-8")),
                                          functions)
        self.assertEqual([(row["ref"], row["pin"], row["outcome"], row["to"]) for row in rows], [
            ("U2", "VIN", "mapped", "3V3"), ("U2", "GND", "mapped", "GND"),
            ("U2", "SDI", "mapped", "SDA"), ("U2", "SCK", "mapped", "SCL"),
            ("U3", "VIN", "mapped", "3V3"), ("U3", "GND", "mapped", "GND"),
            ("U3", "Data", "mapped", "SDA"), ("U3", "Clk", "mapped", "SCL")])

    def test_every_moved_pin_but_ground_is_narrower_on_the_alternate(self):
        # Read from the records (ADR-0032): each Adafruit pin is in its 3 to 5 V
        # vin domain, and each SparkFun pin in a 3.3 V one, 1.8 to 3.6 V on the
        # BME280; ground pins carry no domain.
        domains = validate.load_pin_domains(self.parts)
        self.assertEqual(set(domains), set(validate.load_pin_functions(self.parts)))
        path = validate.ROOT / "data" / "projects" / "env-monitor-modules.json"
        rows = validate.alternate_pin_map(json.loads(path.read_text(encoding="utf-8")),
                                          validate.load_pin_functions(self.parts))
        found = [(row["ref"], row["pin"], *validate.swap_voltage(row, domains).values())
                 for row in rows]
        bme, oled = ([3.0, 5.0], [1.8, 3.6]), ([3.0, 5.0], [3.3, 3.3])
        self.assertEqual(found, [
            ("U2", "VIN", *bme, "narrower"), ("U2", "GND", None, None, "not stated"),
            ("U2", "SDI", *bme, "narrower"), ("U2", "SCK", *bme, "narrower"),
            ("U3", "VIN", *oled, "narrower"), ("U3", "GND", None, None, "not stated"),
            ("U3", "Data", *oled, "narrower"), ("U3", "Clk", *oled, "narrower")])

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
