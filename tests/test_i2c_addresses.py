"""Tests for the build preview's i2c block: each I2C bus the wiring makes, the
address each module on it should answer on, and each pair that can clash
(ADR-0034); each clock pin wired wrong (ADR-0036); and each address pin on a
wire, which withdraws the module's default (ADR-0038).

The synthetic tests run anywhere. The shipped-data tests read OpenPartsCore and
ProjectBINGO's list, so they run as test_plan_build's sibling tests do: skipped
on a person's machine without the siblings, failed on CI.
"""
from __future__ import annotations

import json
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


def clock(pin, *nets):
    return {"pin": pin, "nets": list(nets)}


SCL_ON_SCL = [clock("SCL", "SCL")]


def with_address_pin(registry, part=SENSOR, name="SDO", functions=("spi_miso", "address_select")):
    """The registry with one more pin on `part`'s record, as the BME280's SDO."""
    registry[part]["module"]["pins"].append({"name": name, "functions": list(functions)})
    return registry


def wired(project, *ends, net="ADDR"):
    """The project with a wire from the board to each of `ends` on `net`."""
    for end in ends:
        project["wiring"].append({"net": net, "from": "U1.D5", "to": end})
    return project


def rewired(change):
    """The fixture project with `change(wire)` applied to each of its wires."""
    project = declaring(["none"])
    for wire in project["wiring"]:
        change(wire)
    return project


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
                 "addresses": [0x76, 0x77], "default": 0x77, "clock": SCL_ON_SCL,
                 "address_pins": None},
                {"ref": "U3", "pin": "SDA", "part_id": DISPLAY,
                 "addresses": [0x3C, 0x3D], "default": 0x3D, "clock": SCL_ON_SCL,
                 "address_pins": None}],
            "flags": [],
            "clock_flags": [],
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


class ClockTests(unittest.TestCase):
    def bus(self, project, registry=None):
        registry = registry or registry_with(addresses([0x77], 0x77), addresses([0x3D], 0x3D))
        return plan_build.i2c_of(project, registry)["buses"]

    def test_modules_with_their_clocks_on_one_net_are_not_flagged(self):
        bus, = self.bus(declaring(["none"]))
        self.assertEqual([m["clock"] for m in bus["modules"]], [SCL_ON_SCL, SCL_ON_SCL])
        self.assertEqual(bus["clock_flags"], [])

    def test_clocks_on_different_nets_are_a_split(self):
        def move(wire):
            if wire["to"] == "U3.SCL":
                wire["net"] = "SCL2"
        bus, = self.bus(rewired(move))
        self.assertEqual(bus["modules"][1]["clock"], [clock("SCL", "SCL2")])
        self.assertEqual(bus["clock_flags"],
                         [{"flag": "split", "refs": ["U2", "U3"], "nets": ["SCL", "SCL2"]}])
        self.assertEqual(bus["flags"], [])

    def test_a_clock_pin_on_no_wire_is_not_wired_and_no_split(self):
        project = declaring(["none"])
        project["wiring"] = [w for w in project["wiring"] if w["to"] != "U3.SCL"]
        bus, = self.bus(project)
        self.assertEqual(bus["modules"][1]["clock"], [clock("SCL")])
        self.assertEqual(bus["clock_flags"],
                         [{"flag": "not wired", "refs": ["U3"], "pins": ["SCL"]}])

    def test_swapped_data_and_clock_put_each_clock_on_a_data_net(self):
        # U3's SDA and SCL wires swapped: U3 is a bus of its own on the net
        # named SCL, so no pair and no split shows it; the clocks do.
        def swap(wire):
            if wire["to"] in ("U3.SDA", "U3.SCL"):
                wire["to"] = "U3.SCL" if wire["to"] == "U3.SDA" else "U3.SDA"
        first, second = self.bus(rewired(swap))
        self.assertEqual([(bus["net"], [m["ref"] for m in bus["modules"]])
                          for bus in (first, second)], [("SDA", ["U2"]), ("SCL", ["U3"])])
        # U2 is wired as it was, but the net its clock is on now carries U3's data.
        self.assertEqual(first["clock_flags"], [
            {"flag": "on a data net", "refs": ["U2"], "pins": ["SCL"], "nets": ["SCL"],
             "data": ["U3"]}])
        self.assertEqual(second["clock_flags"], [
            {"flag": "on a data net", "refs": ["U3"], "pins": ["SCL"], "nets": ["SDA"],
             "data": ["U2"]}])
        lines = plan_build.i2c_lines({"status": "recorded", "buses": [first, second]})
        self.assertEqual([line for line in lines if "clock" in line], [
            "      clock on a data net: U2's clock pin SCL is on SCL, where U3 has its data",
            "      clock on a data net: U3's clock pin SCL is on SDA, where U2 has its data"])

    def test_a_record_with_no_clock_pin_gives_no_clock_and_no_flag(self):
        # U2's record lists no clock pin; U3, after it, is still checked.
        registry = registry_with(addresses([0x77], 0x77), addresses([0x3D], 0x3D))
        registry[SENSOR]["module"]["pins"] = [
            pin for pin in registry[SENSOR]["module"]["pins"] if pin["name"] != "SCL"]
        project = declaring(["none"])
        project["wiring"] = [w for w in project["wiring"] if w["to"] != "U2.SCL"]
        bus, = self.bus(project, registry)
        self.assertIsNone(bus["modules"][0]["clock"])
        self.assertEqual(bus["clock_flags"], [])
        project["wiring"] = [w for w in project["wiring"] if w["to"] != "U3.SCL"]
        bus, = self.bus(project, registry)
        self.assertEqual(bus["clock_flags"],
                         [{"flag": "not wired", "refs": ["U3"], "pins": ["SCL"]}])

    def test_a_clock_on_two_nets_that_shares_one_is_no_split(self):
        project = declaring(["none"])
        project["wiring"].append({"net": "SCL2", "from": "U1.SCL", "to": "U3.SCL"})
        bus, = self.bus(project)
        self.assertEqual(bus["modules"][1]["clock"], [clock("SCL", "SCL", "SCL2")])
        self.assertEqual(bus["clock_flags"], [])

    def two_bus_registry(self):
        # The sensor has two I2C ports; the record does not pair the pins.
        registry = registry_with(addresses([0x77], 0x77), addresses([0x3D], 0x3D))
        registry[SENSOR]["module"] = module(
            [("VIN", ["power_in"]), ("GND", ["ground"]), ("SDA_A", ["i2c_sda"]),
             ("SCL_A", ["i2c_scl"]), ("SDA_B", ["i2c_sda"]), ("SCL_B", ["i2c_scl"])],
            addresses([0x77], 0x77))
        return registry

    def two_bus_project(self):
        project = declaring(["none"])
        project["wiring"] = [
            {"net": "SDA1", "from": "U1.SDA", "to": "U2.SDA_A"},
            {"net": "SCL1", "from": "U1.SCL", "to": "U2.SCL_A"},
            {"net": "SDA2", "from": "U2.SDA_B", "to": "U3.SDA"},
            {"net": "SCL2", "from": "U2.SCL_B", "to": "U3.SCL"}]
        return project

    def test_a_module_on_two_buses_is_no_split_on_either(self):
        first, second = self.bus(self.two_bus_project(), self.two_bus_registry())
        self.assertEqual([[m["ref"] for m in bus["modules"]] for bus in (first, second)],
                         [["U2"], ["U2", "U3"]])
        self.assertEqual(first["modules"][0]["clock"],
                         [clock("SCL_A", "SCL1"), clock("SCL_B", "SCL2")])
        self.assertEqual((first["clock_flags"], second["clock_flags"]), ([], []))

    def test_of_two_clock_pins_only_the_one_on_a_data_net_is_named(self):
        project = self.two_bus_project()
        project["wiring"][3] = {"net": "SDA2", "from": "U2.SCL_B", "to": "U3.SDA"}
        project["wiring"].append({"net": "SCL2", "from": "U1.SCL", "to": "U3.SCL"})
        first, second = self.bus(project, self.two_bus_registry())
        # U3's clock, now on SCL2 alone, shares no net with U2's: a split too.
        self.assertEqual(second["clock_flags"], [
            {"flag": "split", "refs": ["U2", "U3"], "nets": ["SCL1", "SDA2", "SCL2"]},
            {"flag": "on a data net", "refs": ["U2"], "pins": ["SCL_B"], "nets": ["SDA2"],
             "data": ["U2", "U3"]}])
        self.assertEqual(plan_build.clock_line(second["clock_flags"][0], second["modules"]),
                         "      clock split: U2 on SCL1 and SDA2, U3 on SCL2")

    def test_a_module_with_one_of_two_clock_pins_wired_is_not_flagged_unwired(self):
        project = self.two_bus_project()
        project["wiring"] = [w for w in project["wiring"] if w["net"] != "SCL1"]
        first, second = self.bus(project, self.two_bus_registry())
        self.assertEqual(first["modules"][0]["clock"],
                         [clock("SCL_A"), clock("SCL_B", "SCL2")])
        self.assertEqual((first["clock_flags"], second["clock_flags"]), ([], []))

    def test_a_module_with_no_clock_wired_names_each_clock_pin(self):
        project = self.two_bus_project()
        project["wiring"] = [w for w in project["wiring"] if "SCL" not in w["net"]]
        first, second = self.bus(project, self.two_bus_registry())
        flag = {"flag": "not wired", "refs": ["U2"], "pins": ["SCL_A", "SCL_B"]}
        self.assertEqual(first["clock_flags"], [flag])
        self.assertIn(flag, second["clock_flags"])
        self.assertEqual(plan_build.clock_line(flag, first["modules"]),
                         "      clock not wired: U2's clock pins SCL_A and SCL_B are on no wire")

    def test_a_swap_on_every_module_is_not_seen(self):
        # Every module's data on the net called SCL and its clock on SDA: the
        # board's end is not read and net names are not judged (ADR-0036).
        def swap(wire):
            if wire["to"].endswith((".SDA", ".SCL")):
                wire["to"] = wire["to"][:-3] + ("SCL" if wire["to"].endswith("SDA") else "SDA")
        bus, = self.bus(rewired(swap))
        self.assertEqual(bus["net"], "SCL")
        self.assertEqual(bus["clock_flags"], [])

    def test_each_clock_flag_is_a_line_under_the_bus(self):
        modules = [{"ref": "U2", "addresses": [0x77], "default": 0x77,
                    "clock": [clock("SCK", "SCL1")]},
                   {"ref": "U3", "addresses": [0x3D], "default": 0x3D,
                    "clock": [clock("Clk", "SCL2", "SDA1")]},
                   {"ref": "U4", "addresses": [0x40], "default": 0x40,
                    "clock": [clock("SCL")]}]
        result = {"status": "recorded", "buses": [{
            "net": "SDA1", "modules": modules, "flags": [], "unread": [],
            "clock_flags": plan_build.clock_flags(modules, {"SDA1": ["U2", "U3", "U4"]})}]}
        self.assertEqual(plan_build.i2c_lines(result)[2:], [
            "      clock split: U2 on SCL1, U3 on SCL2 and SDA1",
            "      clock on a data net: U3's clock pin Clk is on SDA1, "
            "where U2, U3 and U4 have their data",
            "      clock not wired: U4's clock pin SCL is on no wire"])


class AddressPinTests(unittest.TestCase):
    """A module's address pins, and the default a wired one withdraws (ADR-0038)."""

    def bus(self, registry, project=None):
        bus, = plan_build.i2c_of(project or declaring(["none"]), registry)["buses"]
        return bus

    def same_defaults(self):
        return with_address_pin(registry_with(addresses([0x76, 0x77], 0x77),
                                              addresses([0x76, 0x77], 0x77)))

    def test_each_address_pin_is_listed_with_its_nets_in_wire_order(self):
        registry = with_address_pin(registry_with(addresses([0x76, 0x77], 0x77),
                                                  addresses([0x3C, 0x3D], 0x3D)))
        with_address_pin(registry, name="A1", functions=["address_select"])
        project = wired(declaring(["none"]), "U2.A1")
        wired(project, "U2.A1", net="GND")
        wired(project, "U2.A1")
        bus = self.bus(registry, project)
        self.assertEqual(bus["modules"][0]["address_pins"],
                         [clock("SDO"), clock("A1", "ADDR", "GND")])
        self.assertIsNone(bus["modules"][1]["address_pins"])
        self.assertEqual([plan_build.strapped(m) for m in bus["modules"]], [True, False])
        # Only the wired pin is on the line.
        self.assertEqual(plan_build.address_pin_line(bus["modules"][0]),
                         "      address pin wired: U2's A1 is on ADDR and GND")

    def test_an_address_pin_on_no_wire_leaves_the_default_and_the_clash(self):
        bus = self.bus(self.same_defaults())
        self.assertEqual(bus["modules"][0]["address_pins"], [clock("SDO")])
        self.assertFalse(plan_build.strapped(bus["modules"][0]))
        self.assertEqual(bus["flags"], [
            {"refs": ["U2", "U3"], "flag": "clash", "addresses": [0x77]}])
        lines = plan_build.i2c_lines(plan_build.i2c_of(declaring(["none"]), self.same_defaults()))
        self.assertEqual(lines[1:], [
            "    SDA: U2 0x77 (can be 0x76, 0x77), U3 0x77 (can be 0x76, 0x77); "
            "not read, no module pin list: U1",
            "      clash: U2 and U3 both answer on 0x77 with nothing strapped"])

    def test_a_wired_address_pin_turns_a_clash_into_could_clash(self):
        # Either module's pin is enough: where it is held is in no record.
        for end in ("U2.SDO", "U3.SDO"):
            with self.subTest(end=end):
                registry = with_address_pin(self.same_defaults(), part=DISPLAY)
                bus = self.bus(registry, wired(declaring(["none"]), end))
                self.assertEqual([m["default"] for m in bus["modules"]], [0x77, 0x77])
                self.assertEqual(bus["flags"], [{"refs": ["U2", "U3"], "flag": "could clash",
                                                 "addresses": [0x76, 0x77]}])

    def test_a_wired_address_pin_counts_whatever_its_other_functions(self):
        # The OLED's DC is also a digital input, the BME280's SDO an SPI pin.
        for functions in (["address_select"], ["address_select", "digital_in"],
                          ["spi_miso", "address_select"]):
            with self.subTest(functions=functions):
                registry = with_address_pin(registry_with(addresses([0x77], 0x77),
                                                          addresses([0x3D], 0x3D)),
                                            name="DC", functions=functions)
                bus = self.bus(registry, wired(declaring(["none"]), "U2.DC"))
                self.assertTrue(plan_build.strapped(bus["modules"][0]))

    def test_a_pin_with_no_address_function_withdraws_nothing(self):
        registry = with_address_pin(self.same_defaults(), functions=["spi_miso"])
        bus = self.bus(registry, wired(declaring(["none"]), "U2.SDO"))
        self.assertIsNone(bus["modules"][0]["address_pins"])
        self.assertEqual(bus["flags"][0]["flag"], "clash")

    def test_the_net_name_is_not_judged(self):
        # A net called GND is not read as a level (ADR-0036), and which address
        # a level selects is in no record, so the default is withdrawn all the same.
        bus = self.bus(self.same_defaults(),
                       wired(declaring(["none"]), "U2.SDO", net="GND"))
        self.assertEqual(bus["modules"][0]["address_pins"], [clock("SDO", "GND")])
        self.assertEqual(bus["flags"][0]["flag"], "could clash")

    def test_without_a_shared_address_a_wired_pin_flags_nothing(self):
        registry = with_address_pin(registry_with(addresses([0x76, 0x77], 0x77),
                                                  addresses([0x3C, 0x3D], 0x3D)))
        bus = self.bus(registry, wired(declaring(["none"]), "U2.SDO"))
        self.assertEqual(bus["flags"], [])

    def test_a_default_not_stated_is_not_withdrawn_but_the_pin_is_named(self):
        registry = with_address_pin(registry_with(addresses([0x76, 0x77]),
                                                  addresses([0x3C, 0x3D], 0x3D)))
        lines = plan_build.i2c_lines(plan_build.i2c_of(
            wired(declaring(["none"]), "U2.SDO"), registry))
        self.assertEqual(lines[1:], [
            "    SDA: U2 default not stated (can be 0x76, 0x77), U3 0x3D (can be 0x3C, 0x3D); "
            "no clash; not read, no module pin list: U1",
            "      address pin wired: U2's SDO is on ADDR"])

    def test_the_text_says_the_default_may_not_hold_and_names_pin_and_net(self):
        registry = with_address_pin(self.same_defaults(), part=DISPLAY, name="A0",
                                    functions=["address_select"])
        with_address_pin(registry, part=DISPLAY, name="A1", functions=["address_select"])
        project = wired(declaring(["none"]), "U2.SDO", "U3.A0")
        wired(project, "U3.A1", net="GND")
        wired(project, "U3.A1", net="3V3")
        self.assertEqual(plan_build.i2c_lines(plan_build.i2c_of(project, registry)), [
            "  i2c: 1 bus; with nothing strapped, a scan should find each default",
            "    SDA: U2 0x77 may not hold (can be 0x76, 0x77), "
            "U3 0x77 may not hold (can be 0x76, 0x77); not read, no module pin list: U1",
            "      address pin wired: U2's SDO is on ADDR",
            "      address pins wired: U3's A0 is on ADDR, A1 is on GND and 3V3",
            "      could clash: U2 and U3 can both answer on 0x76, 0x77, by strapping"])

    def test_a_module_dict_without_address_pins_reads_as_before(self):
        # As the text tests below build them, and as a stored preview would hold them.
        self.assertFalse(plan_build.strapped({"ref": "U2", "addresses": [0x77], "default": 0x77}))


class I2cTextTests(WithSpec):
    def test_each_bus_and_flag_is_a_line_with_addresses_in_hex(self):
        result = {"status": "recorded", "buses": [
            {"net": "SDA1", "modules": [
                {"ref": "U2", "addresses": [0x76, 0x77], "default": 0x77},
                {"ref": "U3", "addresses": [0x08, 0x3D], "default": 0x08}], "flags": [],
             "clock_flags": [], "unread": ["U1"]},
            {"net": "SDA2", "modules": [
                {"ref": "U4", "addresses": [0x77], "default": 0x77},
                {"ref": "U5", "addresses": [0x76, 0x77], "default": 0x77},
                {"ref": "U6", "addresses": [0x76, 0x78], "default": None},
                {"ref": "U7", "addresses": None, "default": None}],
             "flags": [{"refs": ["U4", "U5"], "flag": "clash", "addresses": [0x77]},
                       {"refs": ["U5", "U6"], "flag": "could clash", "addresses": [0x76]}],
             "clock_flags": [], "unread": []}]}
        self.assertEqual(plan_build.i2c_lines(result), [
            "  i2c: 2 buses; with nothing strapped, a scan should find each default",
            "    SDA1: U2 0x77 (can be 0x76, 0x77), U3 0x08 (can be 0x08, 0x3D); no clash; "
            "not read, no module pin list: U1",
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
        self.assertEqual([m["clock"] for m in bus["modules"]],
                         [[clock("SCK", "SCL1")], [clock("Clk", "SCL1")]])
        self.assertEqual(bus["clock_flags"], [])
        self.assertEqual([m["address_pins"] for m in bus["modules"]],
                         [[clock("SDO")], [clock("DC")]])
        self.assertEqual(bus["unread"], ["U1"])
        self.assertIn("    SDA1: U2 0x77 (can be 0x76, 0x77), U3 0x3D (can be 0x3C, 0x3D); "
                      "no clash; not read, no module pin list: U1\n  wiring: ",
                      plan_build.render(result))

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
                self.assertEqual(moved["clock"], [clock("SCL", "SCL1")])
                self.assertEqual(result["i2c"]["buses"][0]["clock_flags"], [])
                # The SparkFun BME280's ADR is an address pin; the SparkFun OLED has none.
                self.assertEqual(moved["address_pins"],
                                 [clock("ADR")] if ref == "U2" else None)
                self.assertNotIn("may not hold", plan_build.render(result))

    def test_the_bme280_with_sdo_wired_to_ground_may_not_answer_on_0x77(self):
        project = json.loads(plan_build.catalogue_manifest("env-monitor-modules")
                             .read_text(encoding="utf-8"))
        project["wiring"].append({"net": "GND", "from": "U1.GND", "to": "U2.SDO"})
        result = plan_build.preview(project, {}, self.registry, None, self.spec,
                                    as_of=AS_OF, max_age_days=MAX_AGE, from_catalogue=True)
        self.assertEqual(result["status"], "preview", result.get("declined"))
        bus, = result["i2c"]["buses"]
        self.assertEqual([m["address_pins"] for m in bus["modules"]],
                         [[clock("SDO", "GND")], [clock("DC")]])
        self.assertIn("    SDA1: U2 0x77 may not hold (can be 0x76, 0x77), "
                      "U3 0x3D (can be 0x3C, 0x3D); no clash; not read, no module pin list: U1\n"
                      "      address pin wired: U2's SDO is on GND\n",
                      plan_build.render(result))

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
