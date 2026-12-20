"""Tests for the build preview's i2c block: each I2C bus the wiring makes, the
address each module on it should answer on, and each pair that can clash
(ADR-0034).

The synthetic tests run anywhere. The shipped-data tests read OpenPartsCore and
ProjectBINGO's list, so they run as test_plan_build's sibling tests do: skipped
on a person's machine without the siblings, failed on CI.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]

import advisor  # noqa: E402
import plan_build  # noqa: E402
from test_plan_build import (  # noqa: E402
    AS_OF, MAX_AGE, SENSOR, SiblingsTestCase, WithSpec, declaring, fixture_registry,
    version_0)

DISPLAY = "electronic/placeholder-display"
BOARD = "boards/placeholder-development-board"


def module(names_and_functions, i2c=None) -> dict:
    record = {"pins": [{"name": name, "functions": list(functions)}
                       for name, functions in names_and_functions]}
    if i2c is not None:
        record["i2c"] = i2c
    return record


def i2c_pins(sda="SDA", scl="SCL"):
    return [("VIN", ["power_in"]), ("GND", ["ground"]),
            (sda, ["i2c_sda"]), (scl, ["i2c_scl"])]


def registry_with(sensor_i2c, display_i2c, *, display_pins=True) -> dict:
    """The fixture's records, the sensor and the display given pins and the
    addresses given here ({"addresses_7bit": [...], "default_7bit": n})."""
    registry = fixture_registry()
    registry[SENSOR]["module"] = module(i2c_pins(), sensor_i2c)
    registry[DISPLAY]["module"] = (module([("VCC", ["power_in"]), ("GND", ["ground"])]
                                          + i2c_pins()[2:], display_i2c)
                                   if display_pins else {})
    return registry


def addresses(found, default=None) -> dict:
    i2c = {"addresses_7bit": found}
    if default is not None:
        i2c["default_7bit"] = default
    return i2c


class I2cBlockTests(unittest.TestCase):
    def i2c(self, registry, project=None):
        return plan_build.i2c_of(project or declaring(["none"]), registry)

    def test_each_module_on_the_bus_is_listed_with_its_addresses_and_default(self):
        result = self.i2c(registry_with(addresses([0x77, 0x76], 0x77),
                                        addresses([0x3C, 0x3D], 0x3D)))
        self.assertEqual(result, {"status": "recorded", "buses": [{
            "net": "SDA",
            "modules": [
                {"ref": "U2", "pin": "SDA", "part_id": SENSOR,
                 "addresses": [0x76, 0x77], "default": 0x77},
                {"ref": "U3", "pin": "SDA", "part_id": DISPLAY,
                 "addresses": [0x3C, 0x3D], "default": 0x3D}],
            "flags": [],
            "unread": ["U1"]}]})

    def test_the_same_default_is_a_clash(self):
        result = self.i2c(registry_with(addresses([0x76, 0x77], 0x77),
                                        addresses([0x77], 0x77)))
        self.assertEqual(result["buses"][0]["flags"],
                         [{"refs": ["U2", "U3"], "flag": "clash", "addresses": [0x77]}])

    def test_different_defaults_with_a_shared_address_could_clash(self):
        result = self.i2c(registry_with(addresses([0x76, 0x77], 0x77),
                                        addresses([0x75, 0x76], 0x75)))
        self.assertEqual(result["buses"][0]["flags"], [
            {"refs": ["U2", "U3"], "flag": "could clash", "addresses": [0x76]}])

    def test_a_default_not_stated_falls_back_to_the_shared_addresses(self):
        # One default unknown: the pair cannot be called a clash, but the
        # address sets still say whether they could be one.
        result = self.i2c(registry_with(addresses([0x76, 0x77], 0x77),
                                        addresses([0x77, 0x78])))
        bus = result["buses"][0]
        self.assertIsNone(bus["modules"][1]["default"])
        self.assertEqual(bus["flags"], [
            {"refs": ["U2", "U3"], "flag": "could clash", "addresses": [0x77]}])
        apart = self.i2c(registry_with(addresses([0x76, 0x77]), addresses([0x3C, 0x3D])))
        self.assertEqual(apart["buses"][0]["flags"], [])

    def test_a_module_whose_record_states_no_addresses_is_listed_and_never_flagged(self):
        result = self.i2c(registry_with(addresses([0x77], 0x77), None))
        bus = result["buses"][0]
        self.assertEqual(bus["modules"][1]["addresses"], None)
        self.assertEqual(bus["modules"][1]["default"], None)
        self.assertEqual(bus["flags"], [])

    def test_a_part_without_a_pin_list_is_named_as_not_read(self):
        # The board's record lists no pins (OpenPartsCore ADR-0010), nor here does the display's.
        result = self.i2c(registry_with(addresses([0x77], 0x77), None, display_pins=False))
        bus = result["buses"][0]
        self.assertEqual([m["ref"] for m in bus["modules"]], ["U2"])
        self.assertEqual(bus["unread"], ["U1", "U3"])

    def test_a_part_with_no_record_is_named_as_not_read(self):
        registry = registry_with(addresses([0x77], 0x77), addresses([0x3D], 0x3D))
        del registry[DISPLAY]
        self.assertEqual(self.i2c(registry)["buses"][0]["unread"], ["U1", "U3"])

    def test_a_module_is_found_on_either_end_of_a_wire(self):
        project = declaring(["none"])
        for wire in project["wiring"]:
            wire["from"], wire["to"] = wire["to"], wire["from"]
        result = self.i2c(registry_with(addresses([0x77], 0x77), addresses([0x3D], 0x3D)),
                          project)
        self.assertEqual([m["ref"] for m in result["buses"][0]["modules"]], ["U2", "U3"])

    def test_a_module_on_one_bus_by_two_data_pins_is_listed_once_on_the_first(self):
        registry = registry_with(addresses([0x77], 0x77), addresses([0x3D], 0x3D))
        registry[SENSOR]["module"]["pins"].append({"name": "SDA2", "functions": ["i2c_sda"]})
        project = declaring(["none"])
        project["wiring"].append({"net": "SDA", "from": "U1.SDA", "to": "U2.SDA2"})
        modules = self.i2c(registry, project)["buses"][0]["modules"]
        self.assertEqual([(m["ref"], m["pin"]) for m in modules], [("U2", "SDA"), ("U3", "SDA")])

    def test_no_i2c_data_pin_means_no_bus(self):
        self.assertEqual(self.i2c(fixture_registry()), {"status": "recorded", "buses": []})

    def test_each_data_net_is_its_own_bus_in_the_order_the_wires_name_it(self):
        project = declaring(["none"])
        for wire in project["wiring"]:
            if wire["to"] == "U3.SDA":
                wire["net"] = "SDA2"
        result = self.i2c(registry_with(addresses([0x77], 0x77), addresses([0x77], 0x77)),
                          project)
        self.assertEqual([(bus["net"], [m["ref"] for m in bus["modules"]], bus["flags"])
                          for bus in result["buses"]],
                         [("SDA", ["U2"], []), ("SDA2", ["U3"], [])])

    def test_three_modules_are_flagged_pair_by_pair(self):
        modules = [{"ref": ref, "addresses": found, "default": default}
                   for ref, found, default in (("A", [1, 2], 1), ("B", [1, 3], 1),
                                                ("C", [2, 3], 3))]
        self.assertEqual(plan_build.address_flags(modules), [
            {"refs": ["A", "B"], "flag": "clash", "addresses": [1]},
            {"refs": ["A", "C"], "flag": "could clash", "addresses": [2]},
            {"refs": ["B", "C"], "flag": "could clash", "addresses": [3]}])

    def test_a_null_wiring_names_none_and_a_version_0_manifest_records_none(self):
        registry = registry_with(addresses([0x77], 0x77), None)
        self.assertEqual(self.i2c(registry, declaring(["none"], wiring=None)),
                         {"status": "none_named", "reason": "the manifest's wiring is null"})
        self.assertEqual(self.i2c(registry, version_0())["status"], "not_recorded")


class I2cTextTests(WithSpec):
    def test_each_bus_and_flag_is_a_line_with_addresses_in_hex(self):
        result = {"status": "recorded", "buses": [
            {"net": "SDA1", "modules": [
                {"ref": "U2", "addresses": [0x76, 0x77], "default": 0x77},
                {"ref": "U3", "addresses": [0x08, 0x3D], "default": 0x08}], "flags": [],
             "unread": ["U1"]},
            {"net": "SDA2", "modules": [
                {"ref": "U4", "addresses": [0x77], "default": 0x77},
                {"ref": "U5", "addresses": [0x76, 0x77], "default": 0x77},
                {"ref": "U6", "addresses": [0x76, 0x78], "default": None},
                {"ref": "U7", "addresses": None, "default": None}],
             "flags": [{"refs": ["U4", "U5"], "flag": "clash", "addresses": [0x77]},
                       {"refs": ["U5", "U6"], "flag": "could clash", "addresses": [0x76]}],
             "unread": []}]}
        self.assertEqual(plan_build.i2c_lines(result), [
            "  i2c: 2 buses; with nothing strapped, a scan should find each default",
            "    SDA1: U2 0x77 (can be 0x76, 0x77), U3 0x08 (can be 0x08, 0x3D); no clash; "
            "not read, no pin list: U1",
            "    SDA2: U4 0x77 (can be 0x77), U5 0x77 (can be 0x76, 0x77), "
            "U6 default not stated (can be 0x76, 0x78), U7 address not stated",
            "      clash: U4 and U5 both answer on 0x77 with nothing strapped",
            "      could clash: U5 and U6 can both answer on 0x76, by strapping"])

    def test_no_bus_and_no_wiring_are_said_so(self):
        self.assertEqual(plan_build.i2c_lines({"status": "recorded", "buses": []}),
                         ["  i2c: no wired pin is an I2C data pin in its part record"])
        self.assertEqual(plan_build.i2c_lines({"status": "none_named", "reason": "r"}),
                         ["  i2c: none_named: r"])

    def test_the_text_gives_the_block_before_the_wiring(self):
        text = plan_build.render(self.preview(declaring(["none"])))
        self.assertIn("  i2c: no wired pin is an I2C data pin in its part record\n"
                      "  wiring: 8 wires", text)


class ShippedI2cTests(SiblingsTestCase):
    """env-monitor-modules on OpenPartsCore's records: the addresses the bench scan expects."""

    def shipped(self, swap=None):
        if swap is None:
            return plan_build.preview_file(
                plan_build.catalogue_manifest("env-monitor-modules"), {}, self.registry,
                None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE, from_catalogue=True)
        ref, alternate = swap
        return plan_build.preview_swapped(
            "env-monitor-modules", ref, alternate, advisor.DEFAULT_PARTS, {}, self.registry,
            None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE)

    def test_the_bme280_and_the_oled_are_on_one_bus_and_do_not_clash(self):
        result = self.shipped()
        self.assertEqual(result["status"], "preview", result.get("declined"))
        bus, = result["i2c"]["buses"]
        self.assertEqual(bus["net"], "SDA1")
        self.assertEqual([(m["ref"], m["pin"], m["addresses"], m["default"])
                          for m in bus["modules"]],
                         [("U2", "SDI", [0x76, 0x77], 0x77), ("U3", "Data", [0x3C, 0x3D], 0x3D)])
        self.assertEqual(bus["flags"], [])
        self.assertEqual(bus["unread"], ["U1"])
        self.assertIn("    SDA1: U2 0x77 (can be 0x76, 0x77), U3 0x3D (can be 0x3C, 0x3D); "
                      "no clash; not read, no pin list: U1", plan_build.render(result))

    def test_a_swapped_part_is_read_on_its_new_pin(self):
        for swap, ref, pin in ((("U2", "electronic/sparkfun-15440-bme280-qwiic"), "U2", "SDA"),
                               (("U3", "electronic/sparkfun-23453-oled-128x64-qwiic"),
                                "U3", "SDA")):
            with self.subTest(swap=swap):
                result = self.shipped(swap)
                self.assertEqual(result["status"], "preview", result.get("declined"))
                modules = result["i2c"]["buses"][0]["modules"]
                moved = next(m for m in modules if m["ref"] == ref)
                self.assertEqual((moved["part_id"], moved["pin"]), (swap[1], pin))
                self.assertEqual([(m["addresses"], m["default"]) for m in modules],
                                 [([0x76, 0x77], 0x77), ([0x3C, 0x3D], 0x3D)])

    def test_the_other_shipped_projects_name_or_record_no_bus(self):
        for path in sorted(plan_build.CATALOGUE.glob("*.json")):
            if path.stem == "env-monitor-modules":
                continue
            with self.subTest(path.stem):
                result = plan_build.preview_file(path, {}, self.registry, None, self.spec,
                                                 as_of=AS_OF, max_age_days=MAX_AGE,
                                                 from_catalogue=True)
                self.assertEqual(result["status"], "preview", result.get("declined"))
                self.assertIn(result["i2c"]["status"], ("none_named", "not_recorded"))


if __name__ == "__main__":
    unittest.main()
