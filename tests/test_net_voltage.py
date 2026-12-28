"""Tests for the build preview's voltage block: each net the wiring makes, the
voltage range its pins' records allow it, and a flag where they allow none
(ADR-0037); and what a board's pad carries, one nominal figure or a range,
held against that range and against other pads (ADR-0043).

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
import validate  # noqa: E402
from test_plan_build import (  # noqa: E402
    AS_OF, MAX_AGE, SENSOR, SiblingsTestCase, WithSpec, declaring, fixture_registry, part,
    version_0)

DISPLAY = "electronic/placeholder-display"
BOARD = "boards/placeholder-development-board"


def powered(power: str, low: float, high: float, *, domain_on_power=True) -> dict:
    """A module record whose power pin, SDA and SCL are in one domain, low to
    high volts, and whose GND is in none, as the schema has it."""
    domain = {"name": "vin", "min_v": low, "max_v": high}
    pins = [{"name": power, "functions": ["power_in"]},
            {"name": "GND", "functions": ["ground"]},
            {"name": "SDA", "functions": ["i2c_sda"], "domain": "vin"},
            {"name": "SCL", "functions": ["i2c_scl"], "domain": "vin"}]
    if domain_on_power:
        pins[0]["domain"] = "vin"
    return {"domains": [domain], "pins": pins}


def registry_with(sensor, display) -> dict:
    """The fixture's records, the sensor and the display given these modules;
    None leaves a record as the fixture has it, with no pin list."""
    registry = fixture_registry()
    if sensor is not None:
        registry[SENSOR]["module"] = sensor
    if display is not None:
        registry[DISPLAY]["module"] = display
    return registry


def net(name, pins, shared, flag=None, not_stated=(), unread=("U1",), pads=()) -> dict:
    """One net of the block. A pad is (end, part, what it carries): a number
    for a nominal figure, a list for a range."""
    return {"net": name, "pins": [{"end": end, "part_id": part, "range": span}
                                  for end, part, span in pins],
            "pads": [{"end": end, "part_id": part,
                      "nominal_v": None if isinstance(carried, list) else carried,
                      "range": carried if isinstance(carried, list) else None}
                     for end, part, carried in pads],
            "shared": shared, "flag": flag, "not_stated": list(not_stated),
            "unread": list(unread)}


def sensor_and_display(sensor_range, display_range):
    """Each net of the fixture's wiring with its two modules' pins, the sensor's
    in sensor_range and the display's in display_range."""
    return [(name, [(f"U2.{a}", SENSOR, sensor_range), (f"U3.{b}", DISPLAY, display_range)])
            for name, a, b in (("3V3", "VIN", "VCC"), ("SDA", "SDA", "SDA"),
                               ("SCL", "SCL", "SCL"))]


GND = net("GND", [], None, not_stated=["U2.GND", "U3.GND"])


class VoltageBlockTests(unittest.TestCase):
    def voltage(self, registry, project=None):
        return plan_build.voltage_of(project or declaring(["none"]), registry)

    def nets(self, sensor_range, display_range, shared, flag=None):
        """The four nets of the fixture in its order, the shared range and flag
        on each of the three that carry a domain."""
        powered_nets = {name: net(name, pins, shared, flag)
                        for name, pins in sensor_and_display(sensor_range, display_range)}
        return [powered_nets["3V3"], GND, powered_nets["SDA"], powered_nets["SCL"]]

    def test_each_net_carries_its_pins_ranges_and_the_range_they_share(self):
        result = self.voltage(registry_with(powered("VIN", 3.0, 5.0),
                                            powered("VCC", 1.8, 3.6)))
        self.assertEqual(result, {"status": "recorded", "nets": self.nets(
            [3.0, 5.0], [1.8, 3.6], [3.0, 3.6])})

    def test_pins_that_share_no_voltage_are_flagged(self):
        result = self.voltage(registry_with(powered("VIN", 4.5, 5.5),
                                            powered("VCC", 1.8, 3.6)))
        self.assertEqual(result["nets"], self.nets(
            [4.5, 5.5], [1.8, 3.6], None, "no shared voltage"))

    def test_ranges_that_meet_at_one_voltage_are_not_flagged(self):
        # Benji's choice: only no overlap is flagged; one voltage is one the
        # build can meet.
        result = self.voltage(registry_with(powered("VIN", 3.3, 5.0),
                                            powered("VCC", 1.8, 3.3)))
        self.assertEqual(result["nets"][0]["shared"], [3.3, 3.3])
        self.assertIsNone(result["nets"][0]["flag"])

    def test_the_shared_range_is_the_highest_low_to_the_lowest_high(self):
        # Neither range holds the other, and the order of the pins does not
        # matter.
        for sensor, display in (((3.0, 3.6), (1.8, 3.3)), ((1.8, 3.3), (3.0, 3.6))):
            with self.subTest(sensor=sensor, display=display):
                result = self.voltage(registry_with(powered("VIN", *sensor),
                                                    powered("VCC", *display)))
                self.assertEqual(result["nets"][0]["shared"], [3.0, 3.3])

    def test_a_net_with_one_stated_pin_takes_its_range(self):
        # The display's record lists no pins, so it is not read, as the board.
        result = self.voltage(registry_with(powered("VIN", 4.5, 5.5), None))
        self.assertEqual(result["nets"][0], net(
            "3V3", [("U2.VIN", SENSOR, [4.5, 5.5])], [4.5, 5.5], unread=["U1", "U3"]))

    def test_a_pin_with_no_domain_is_named_and_not_judged(self):
        result = self.voltage(registry_with(
            powered("VIN", 4.5, 5.5), powered("VCC", 1.8, 3.6, domain_on_power=False)))
        self.assertEqual(result["nets"][0], net(
            "3V3", [("U2.VIN", SENSOR, [4.5, 5.5])], [4.5, 5.5], not_stated=["U3.VCC"]))

    def test_a_part_with_no_record_is_not_read(self):
        registry = registry_with(powered("VIN", 3.0, 5.0), None)
        del registry[DISPLAY]
        self.assertEqual(self.voltage(registry)["nets"][0]["unread"], ["U1", "U3"])

    def test_a_net_with_no_stated_pin_has_no_range_and_no_flag(self):
        result = self.voltage(fixture_registry())
        self.assertEqual([(n["net"], n["pins"], n["shared"], n["flag"], n["unread"])
                          for n in result["nets"]],
                         [(name, [], None, None, ["U1", "U2", "U3"])
                          for name in ("3V3", "GND", "SDA", "SCL")])

    def test_an_end_named_twice_is_counted_once(self):
        project = declaring(["none"])
        project["wiring"].append({"net": "3V3", "from": "U2.VIN", "to": "U3.VCC"})
        result = self.voltage(registry_with(powered("VIN", 3.0, 5.0),
                                            powered("VCC", 1.8, 3.6)), project)
        self.assertEqual([p["end"] for p in result["nets"][0]["pins"]], ["U2.VIN", "U3.VCC"])
        self.assertEqual(result["nets"][0]["unread"], ["U1"])

    def test_the_nets_are_in_the_order_the_wires_first_name_them(self):
        project = declaring(["none"])
        project["wiring"].reverse()
        result = self.voltage(registry_with(powered("VIN", 3.0, 5.0),
                                            powered("VCC", 1.8, 3.6)), project)
        self.assertEqual([n["net"] for n in result["nets"]], ["SCL", "SDA", "GND", "3V3"])
        self.assertEqual([p["end"] for p in result["nets"][3]["pins"]], ["U3.VCC", "U2.VIN"])

    def test_no_wiring_is_said_so(self):
        self.assertEqual(self.voltage(fixture_registry(), version_0())["status"],
                         "not_recorded")
        self.assertEqual(self.voltage(fixture_registry(), declaring(["none"], wiring=None)),
                         {"status": "none_named", "reason": "the manifest's wiring is null"})


USB_5V = {"name": "usb_5v", "nominal_v": 5}
OUTSIDE = "pad voltage outside range"
DIFFER = "pad voltages differ"


def board_pads(pads, complete=True, domains=(USB_5V,)) -> dict:
    """A board's `pinout` in the shape OpenPartsCore ADR-0012 gives one. pads
    is each pad's name with the domain it names, or None for a pad whose
    source states no voltage. It describes no real board."""
    pins = []
    for name, domain in pads:
        pin = {"name": name, "functions": ["ground" if name == "GND" else "digital_io"]}
        if domain:
            pin["domain"] = domain
        pins.append(pin)
    return {"source": "a test fixture", "complete": complete,
            "domains": list(domains), "pins": pins}


ALL_PADS = (("5V", "usb_5v"), ("3V3", None), ("GND", None), ("SDA", None), ("SCL", None))


def with_board(sensor, display, pads=ALL_PADS, **pinout) -> dict:
    """registry_with, and the board given this pad list."""
    registry = registry_with(sensor, display)
    registry[BOARD]["pinout"] = board_pads(pads, **pinout)
    return registry


def fed_from(pad: str, net_name: str = "VBUS") -> dict:
    """The fixture's project with its power net, now net_name, fed from this
    pad of the board in place of 3V3."""
    project = declaring(["none"])
    for wire in project["wiring"]:
        if wire["net"] == "3V3":
            wire["net"], wire["from"] = net_name, f"U1.{pad}"
    return project


class PinVoltagesOfTests(unittest.TestCase):
    def test_a_modules_pins_give_their_ranges(self):
        self.assertEqual(validate.pin_voltages_of({"module": powered("VIN", 3.0, 5.0)}), {
            "VIN": ("works at", (3.0, 5.0)), "GND": None,
            "SDA": ("works at", (3.0, 5.0)), "SCL": ("works at", (3.0, 5.0))})
        self.assertEqual(validate.WORKS_AT, "works at")

    def test_a_boards_pads_give_a_nominal_figure_a_range_or_nothing(self):
        record = {"pinout": board_pads(
            (("5V", "usb_5v"), ("VBAT", "battery"), ("3V3", None), ("GND", None)),
            domains=(USB_5V, {"name": "battery", "min_v": 3.0, "max_v": 4.2}))}
        self.assertEqual(validate.pin_voltages_of(record), {
            "5V": ("carries", 5), "VBAT": ("carries", (3.0, 4.2)), "3V3": None, "GND": None})
        self.assertEqual(validate.CARRIES, "carries")

    def test_a_record_that_lists_no_pins_gives_none(self):
        for record in ({}, {"module": {"domains": [], "pins": []}}, {"pinout": None},
                       {"pinout": {"complete": True, "pins": []}}):
            with self.subTest(record=record):
                self.assertIsNone(validate.pin_voltages_of(record))

    def test_a_domain_in_both_forms_or_in_neither_states_nothing(self):
        # OpenPartsCore refuses both (its ADR-0012). A registry that holds one
        # all the same is not read as a figure or as a range.
        for domain in ({"name": "d", "nominal_v": 5, "min_v": 4.5, "max_v": 5.5},
                       {"name": "d"}, {"name": "d", "min_v": 4.5}):
            with self.subTest(domain=domain):
                self.assertIsNone(validate.stated_voltage(domain))
        self.assertEqual(validate.stated_voltage({"name": "d", "nominal_v": 5}), 5)
        self.assertEqual(validate.stated_voltage({"name": "d", "min_v": 3.3, "max_v": 3.3}),
                         (3.3, 3.3))

    def test_a_pad_that_names_a_domain_nobody_declared_states_nothing(self):
        record = {"pinout": board_pads((("5V", "other"), ("GND", None)))}
        self.assertEqual(validate.pin_voltages_of(record), {"5V": None, "GND": None})


class BoardPadVoltageTests(unittest.TestCase):
    """A board pad on a net (ADR-0043). The boards are made here."""

    def nets(self, registry, project=None):
        return plan_build.voltage_of(project or fed_from("5V"), registry)["nets"]

    def test_a_nominal_figure_in_the_pins_range_is_listed_and_not_flagged(self):
        result = plan_build.voltage_of(
            fed_from("5V"), with_board(powered("VIN", 3.0, 5.5), powered("VCC", 4.5, 5.5)))
        both = {name: pins for name, pins in sensor_and_display([3.0, 5.5], [4.5, 5.5])}
        self.assertEqual(result, {"status": "recorded", "nets": [
            # The figure is beside the ranges and not among them: the shared
            # range stays 4.5 to 5.5 V and is not narrowed to 5 V.
            net("VBUS", both["3V3"], [4.5, 5.5], unread=[], pads=[("U1.5V", BOARD, 5)]),
            net("GND", [], None, unread=[], not_stated=["U1.GND", "U2.GND", "U3.GND"]),
            net("SDA", both["SDA"], [4.5, 5.5], unread=[], not_stated=["U1.SDA"]),
            net("SCL", both["SCL"], [4.5, 5.5], unread=[], not_stated=["U1.SCL"])]})

    def test_a_nominal_figure_outside_the_pins_range_is_flagged(self):
        # Benji's choice: 5 V on a pin of 1.8 to 3.6 V. The ranges still share
        # 3 to 3.6 V, and that stays the net's shared range.
        nets = self.nets(with_board(powered("VIN", 1.8, 3.6), powered("VCC", 3.0, 5.5)))
        self.assertEqual(nets[0], net(
            "VBUS", [("U2.VIN", SENSOR, [1.8, 3.6]), ("U3.VCC", DISPLAY, [3.0, 5.5])],
            [3.0, 3.6], OUTSIDE, unread=[], pads=[("U1.5V", BOARD, 5)]))
        self.assertEqual([n["flag"] for n in nets[1:]], [None, None, None])

    def test_the_ends_of_a_range_are_in_it_and_nothing_is_allowed_beyond_them(self):
        # A nominal figure has no tolerance (OpenPartsCore ADR-0012), so none
        # is added: 5 V is in 3 to 5 V and in 5 to 5.5 V, and outside 3 to
        # 4.9 V and 5.1 to 5.5 V.
        for low, high, flag in ((3.0, 5.0, None), (5.0, 5.5, None),
                                (3.0, 4.9, OUTSIDE), (5.1, 5.5, OUTSIDE)):
            with self.subTest(low=low, high=high):
                found = self.nets(with_board(powered("VIN", low, high), None))[0]
                self.assertEqual((found["shared"], found["flag"]), ([low, high], flag))

    def test_a_nominal_figure_with_no_range_on_its_net_is_listed_and_not_judged(self):
        self.assertEqual(self.nets(with_board(None, None))[0], net(
            "VBUS", [], None, unread=["U2", "U3"], pads=[("U1.5V", BOARD, 5)]))

    def test_a_pad_with_no_domain_is_not_stated_and_its_name_is_not_read(self):
        # The pad is named 3V3 and its record states no voltage. Nothing is
        # made of the name: a pin of 4.5 to 5.5 V on its net is not flagged.
        nets = plan_build.voltage_of(declaring(["none"]),
                                     with_board(powered("VIN", 4.5, 5.5), None))["nets"]
        self.assertEqual(nets[0], net("3V3", [("U2.VIN", SENSOR, [4.5, 5.5])], [4.5, 5.5],
                                      not_stated=["U1.3V3"], unread=["U3"]))

    def test_a_pad_a_partial_list_does_not_name_is_not_stated(self):
        # The list leaves pads out and names neither SDA nor SCL. Those ends
        # are not stated; the pad the list does name is judged as on any list.
        pads = (("5V", "usb_5v"), ("GND", None))
        nets = self.nets(with_board(powered("VIN", 1.8, 3.6), powered("VCC", 1.8, 3.6),
                                    pads, complete=False))
        self.assertEqual((nets[0]["pads"], nets[0]["flag"]), (
            [{"end": "U1.5V", "part_id": BOARD, "nominal_v": 5, "range": None}], OUTSIDE))
        self.assertEqual([(n["net"], n["not_stated"], n["flag"], n["unread"]) for n in nets[2:]],
                         [("SDA", ["U1.SDA"], None, []), ("SCL", ["U1.SCL"], None, [])])

    def test_whether_the_list_is_complete_does_not_change_a_listed_pads_voltage(self):
        modules = powered("VIN", 1.8, 3.6), powered("VCC", 3.0, 5.5)
        self.assertEqual(self.nets(with_board(*modules, complete=False)),
                         self.nets(with_board(*modules, complete=True)))

    def test_a_pads_range_is_never_part_of_the_range_the_pins_share(self):
        # What a pad carries is not a range a pin works at (OpenPartsCore
        # ADR-0012). The pad carries 4.75 to 5.25 V; the pins share 4.5 to
        # 5 V, and that is not narrowed to 4.75 to 5 V.
        vbus = {"name": "usb_5v", "min_v": 4.75, "max_v": 5.25}
        pad = ("U1.5V", BOARD, [4.75, 5.25])
        nets = self.nets(with_board(powered("VIN", 3.0, 5.0), powered("VCC", 4.5, 5.5),
                                    domains=(vbus,)))
        # Held in part: 5.25 V is above the sensor's 5 V and is not flagged,
        # because the record does not say which of its voltages the pad carries.
        self.assertEqual(nets[0], net(
            "VBUS", [("U2.VIN", SENSOR, [3.0, 5.0]), ("U3.VCC", DISPLAY, [4.5, 5.5])],
            [4.5, 5.0], unread=[], pads=[pad]))

    def test_a_pads_range_wholly_outside_the_shared_range_is_flagged(self):
        vbus = {"name": "usb_5v", "min_v": 4.75, "max_v": 5.25}
        pad = ("U1.5V", BOARD, [4.75, 5.25])
        for low, high, flag in ((1.8, 3.6, OUTSIDE), (5.5, 6.0, OUTSIDE),
                                (3.0, 4.75, None), (5.25, 6.0, None), (4.9, 5.0, None)):
            with self.subTest(low=low, high=high):
                found = self.nets(with_board(powered("VIN", low, high), None,
                                             domains=(vbus,)))[0]
                self.assertEqual(found, net(
                    "VBUS", [("U2.VIN", SENSOR, [low, high])], [low, high], flag,
                    unread=["U3"], pads=[pad]))

    def test_pins_that_are_apart_are_flagged_as_before_with_a_pad_on_the_net(self):
        found = self.nets(with_board(powered("VIN", 4.5, 5.5), powered("VCC", 1.8, 3.6)))[0]
        self.assertEqual(found, net(
            "VBUS", [("U2.VIN", SENSOR, [4.5, 5.5]), ("U3.VCC", DISPLAY, [1.8, 3.6])],
            None, "no shared voltage", unread=[], pads=[("U1.5V", BOARD, 5)]))

    def two_pads(self, second_figure, sensor=None):
        """The power net with two of the board's pads on it, the 5V pad and a
        pad AUX whose domain names second_figure, a range when it is a tuple."""
        project = fed_from("5V")
        project["wiring"].append({"net": "VBUS", "from": "U1.5V", "to": "U1.AUX"})
        aux = {"name": "aux"}
        if isinstance(second_figure, tuple):
            aux["min_v"], aux["max_v"] = second_figure
        else:
            aux["nominal_v"] = second_figure
        registry = with_board(sensor, None, ALL_PADS + (("AUX", "aux"),),
                              domains=(USB_5V, aux))
        return self.nets(registry, project)[0]

    def test_two_nominal_figures_that_differ_are_flagged(self):
        found = self.two_pads(3.3)
        self.assertEqual(found, net(
            "VBUS", [], None, DIFFER, unread=["U2", "U3"],
            pads=[("U1.5V", BOARD, 5), ("U1.AUX", BOARD, 3.3)]))

    def test_two_nominal_figures_that_are_equal_are_not_flagged(self):
        # 5 and 5.0 are one figure.
        self.assertIsNone(self.two_pads(5.0)["flag"])
        self.assertIsNone(self.two_pads(5.0, powered("VIN", 3.0, 5.0))["flag"])
        self.assertEqual(self.two_pads(5.0, powered("VIN", 1.8, 3.6))["flag"], OUTSIDE)

    def test_a_figure_and_a_range_differ_only_when_the_range_does_not_hold_the_figure(self):
        # The 5V pad's figure against a second pad's range. Its ends are in it.
        for span, flag in (((4.75, 5.25), None), ((5.0, 5.5), None), ((3.0, 5.0), None),
                           ((3.2, 3.4), DIFFER), ((5.1, 5.5), DIFFER)):
            with self.subTest(span=span):
                found = self.two_pads(span)
                self.assertEqual((found["flag"], found["pads"][1]["range"]), (flag, list(span)))

    def test_a_net_that_meets_two_flags_carries_the_first_in_net_flags_order(self):
        # ADR-0043's order: the pins apart, then the pads differing, then a
        # pad outside. apart and outside are never both true: pins that are
        # apart share no range for a pad to be outside of.
        for apart, differ, outside, flag in (
                (False, False, False, None), (True, False, False, "no shared voltage"),
                (False, True, False, DIFFER), (False, False, True, OUTSIDE),
                (True, True, False, "no shared voltage"), (False, True, True, DIFFER)):
            with self.subTest(apart=apart, differ=differ, outside=outside):
                self.assertEqual(plan_build.net_flag(apart, differ, outside), flag)

    def test_pads_that_differ_on_a_pin_that_one_of_them_is_outside_of(self):
        # 5 V and 3.3 V on a pin that works at 1.8 to 3.6 V: the pads differ,
        # and the 5 V pad is outside too. The net carries one flag.
        found = self.two_pads(3.3, powered("VIN", 1.8, 3.6))
        self.assertEqual((found["flag"], found["shared"]), (DIFFER, [1.8, 3.6]))

    def test_every_flag_is_one_of_the_named_three(self):
        self.assertEqual(plan_build.VOLTAGE_FLAGS, ("no shared voltage", DIFFER, OUTSIDE))


class VoltageTextTests(WithSpec):
    def preview(self, registry, project=None):
        return plan_build.preview(project or declaring(["none"]), {}, registry, None,
                                  self.spec, as_of=AS_OF, max_age_days=MAX_AGE)

    def test_a_nominal_figure_outside_the_range_gets_a_line(self):
        text = plan_build.render(self.preview(
            with_board(powered("VIN", 1.8, 3.6), powered("VCC", 3.0, 5.5)), fed_from("5V")))
        self.assertIn(
            "\n  voltage: VBUS: a pad's voltage is outside the range the pins share, "
            "3 to 3.6 V: U1.5V 5 V; pins: U2.VIN 1.8 to 3.6 V, U3.VCC 3 to 5.5 V\n"
            "  wiring: 8 wires", text)
        self.assertEqual(text.count("\n  voltage: "), 1)

    def test_a_nominal_figure_inside_the_range_gets_no_line(self):
        self.assertNotIn("voltage:", plan_build.render(self.preview(
            with_board(powered("VIN", 3.0, 5.5), powered("VCC", 4.5, 5.5)), fed_from("5V"))))

    def test_the_lines_of_the_three_flags(self):
        pins = [("U2.V", SENSOR, [1.8, 3.6]), ("U3.V", DISPLAY, [3.0, 5.5])]
        five, low = ("U1.5V", BOARD, 5), ("U1.AUX", BOARD, 3.3)
        ranged = ("U1.VBAT", BOARD, [3.7, 4.2])
        voltage = {"status": "recorded", "nets": [
            net("A", pins, [3.0, 3.6], OUTSIDE, unread=["U4"], pads=[five, low]),
            net("B", pins, [3.0, 3.6], DIFFER, unread=[], pads=[five, low]),
            net("C", [], None, DIFFER, unread=["U4"], pads=[five, low]),
            net("D", [("U2.V", SENSOR, [1.8, 3.6]), ("U3.V", DISPLAY, [4.5, 5.5])], None,
                "no shared voltage", unread=[], pads=[five]),
            net("E", pins, [3.0, 3.6], OUTSIDE, unread=[], pads=[ranged])]}
        self.assertEqual(plan_build.voltage_lines(voltage), [
            # Only the figure outside the range is named: 3.3 V is in it.
            "  voltage: A: a pad's voltage is outside the range the pins share, 3 to 3.6 V: "
            "U1.5V 5 V; pins: U2.V 1.8 to 3.6 V, U3.V 3 to 5.5 V; not read, no pin list: U4",
            "  voltage: B: the pads carry no voltage in common: U1.5V 5 V, U1.AUX 3.3 V; "
            "pins: U2.V 1.8 to 3.6 V, U3.V 3 to 5.5 V",
            "  voltage: C: the pads carry no voltage in common: U1.5V 5 V, U1.AUX 3.3 V; "
            "not read, no pin list: U4",
            "  voltage: D: no voltage is in every pin's range: U2.V 1.8 to 3.6 V, "
            "U3.V 4.5 to 5.5 V; pads: U1.5V 5 V",
            "  voltage: E: a pad's voltage is outside the range the pins share, 3 to 3.6 V: "
            "U1.VBAT 3.7 to 4.2 V; pins: U2.V 1.8 to 3.6 V, U3.V 3 to 5.5 V"])

    def test_a_flagged_net_gets_a_line_after_the_i2c_block_and_before_the_wiring(self):
        text = plan_build.render(self.preview(registry_with(powered("VIN", 4.5, 5.5),
                                                            powered("VCC", 1.8, 3.6))))
        self.assertIn(
            "\n  voltage: 3V3: no voltage is in every pin's range: U2.VIN 4.5 to 5.5 V, "
            "U3.VCC 1.8 to 3.6 V; not read, no pin list: U1\n"
            "  voltage: SDA: no voltage is in every pin's range: U2.SDA 4.5 to 5.5 V, "
            "U3.SDA 1.8 to 3.6 V; not read, no pin list: U1\n"
            "  voltage: SCL: no voltage is in every pin's range: U2.SCL 4.5 to 5.5 V, "
            "U3.SCL 1.8 to 3.6 V; not read, no pin list: U1\n"
            "  wiring: 8 wires", text)
        self.assertLess(text.index("\n  i2c: "), text.index("\n  voltage: "))

    def test_no_flag_gives_no_line(self):
        for registry in (registry_with(powered("VIN", 3.0, 5.0), powered("VCC", 1.8, 3.6)),
                         fixture_registry()):
            with self.subTest():
                self.assertNotIn("voltage:", plan_build.render(self.preview(registry)))

    def test_the_lines_name_the_unread_refs_only_where_there_are_some(self):
        voltage = {"status": "recorded", "nets": [
            net("A", [("U2.V", SENSOR, [5.0, 5.0]), ("U3.V", DISPLAY, [3.3, 3.3])], None,
                "no shared voltage", unread=[]),
            net("B", [("U2.W", SENSOR, [1.0, 2.0])], [1.0, 2.0], unread=["U1"])]}
        self.assertEqual(plan_build.voltage_lines(voltage), [
            "  voltage: A: no voltage is in every pin's range: U2.V 5 V, U3.V 3.3 V"])

    def test_no_wiring_gives_no_line(self):
        for status in ("not_recorded", "none_named"):
            with self.subTest(status=status):
                self.assertEqual(plan_build.voltage_lines({"status": status, "reason": "r"}), [])


class ShippedVoltageTests(SiblingsTestCase):
    """env-monitor-modules on OpenPartsCore's records."""

    def shipped(self, swap=None):
        if swap is None:
            return plan_build.preview_file(
                plan_build.catalogue_manifest("env-monitor-modules"), {}, self.registry,
                None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE, from_catalogue=True)
        ref, alternate = swap
        return plan_build.preview_swapped(
            "env-monitor-modules", ref, alternate, advisor.DEFAULT_PARTS, {}, self.registry,
            None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE)

    def test_every_net_shares_a_range_and_the_text_has_no_voltage_line(self):
        result = self.shipped()
        self.assertEqual(result["status"], "preview", result.get("declined"))
        adafruit = "electronic/adafruit-2652-bme280-stemma-qt"
        oled = "electronic/adafruit-326-oled-128x64-stemma-qt"
        self.assertEqual(result["voltage"], {"status": "recorded", "nets": [
            net("3V3", [("U2.VIN", adafruit, [3.0, 5.0]), ("U3.VIN", oled, [3.0, 5.0])],
                [3.0, 5.0]),
            net("GND", [], None, not_stated=["U2.GND", "U3.GND"]),
            net("SDA1", [("U2.SDI", adafruit, [3.0, 5.0]), ("U3.Data", oled, [3.0, 5.0])],
                [3.0, 5.0]),
            net("SCL1", [("U2.SCK", adafruit, [3.0, 5.0]), ("U3.Clk", oled, [3.0, 5.0])],
                [3.0, 5.0])]})
        self.assertNotIn("voltage:", plan_build.render(result))

    def test_a_swap_narrows_the_shared_range_and_flags_nothing(self):
        for swap, shared in ((("U2", "electronic/sparkfun-15440-bme280-qwiic"), [3.0, 3.6]),
                             (("U3", "electronic/sparkfun-23453-oled-128x64-qwiic"),
                              [3.3, 3.3])):
            with self.subTest(swap=swap):
                result = self.shipped(swap)
                self.assertEqual(result["status"], "preview", result.get("declined"))
                nets = result["voltage"]["nets"]
                self.assertEqual([(n["net"], n["shared"], n["flag"]) for n in nets], [
                    ("3V3", shared, None), ("GND", None, None),
                    ("SDA1", shared, None), ("SCL1", shared, None)])
                self.assertIn(swap[1], {p["part_id"] for p in nets[0]["pins"]})


XIAO = "boards/xiao-esp32s3-plus"


class RealBoardPadTests(SiblingsTestCase):
    """OpenPartsCore's one board record with a pad list, on a net with a real
    module's pins (ADR-0043). Every figure is read from the records: the
    board's 5V pad names 5 V, and its 3V3 pad states no voltage."""

    def nets(self, module, power_pin):
        project = {"schema_version": 1,
                   "bom": [{"ref": "U1", "part_id": XIAO}, {"ref": "U2", "part_id": module}],
                   "wiring": [{"net": "VBUS", "from": "U1.5V", "to": f"U2.{power_pin}"},
                              {"net": "GND", "from": "U1.GND", "to": "U2.GND"}]}
        return plan_build.voltage_of(project, self.registry)["nets"]

    def test_the_records_pads(self):
        record = self.registry[XIAO]
        self.assertFalse(validate.pins_of(record).complete)
        voltages = validate.pin_voltages_of(record)
        self.assertEqual(voltages["5V"], (validate.CARRIES, 5))
        self.assertEqual({name for name, stated in voltages.items() if stated}, {"5V"})
        self.assertIn("3V3", voltages)

    def test_its_5v_pad_on_a_pin_of_3_to_5_v_is_not_flagged(self):
        adafruit = "electronic/adafruit-2652-bme280-stemma-qt"
        self.assertEqual(self.nets(adafruit, "VIN"), [
            net("VBUS", [("U2.VIN", adafruit, [3.0, 5.0])], [3.0, 5.0], unread=[],
                pads=[("U1.5V", XIAO, 5)]),
            net("GND", [], None, unread=[], not_stated=["U1.GND", "U2.GND"])])

    def test_its_5v_pad_on_a_pin_of_at_most_3_6_v_is_flagged(self):
        sparkfun = "electronic/sparkfun-15440-bme280-qwiic"
        found = self.nets(sparkfun, "3V3")[0]
        self.assertEqual(found, net(
            "VBUS", [("U2.3V3", sparkfun, [1.8, 3.6])], [1.8, 3.6], OUTSIDE, unread=[],
            pads=[("U1.5V", XIAO, 5)]))
        self.assertEqual(plan_build.voltage_lines({"status": "recorded", "nets": [found]}), [
            "  voltage: VBUS: a pad's voltage is outside the range the pins share, "
            "1.8 to 3.6 V: U1.5V 5 V; pins: U2.3V3 1.8 to 3.6 V"])

    def test_its_3v3_pad_states_no_voltage_so_a_5_v_only_pin_on_it_is_not_flagged(self):
        # No record here has a pin that needs more than the pad's name
        # suggests, so the module is made for the test; the board is real.
        registry = dict(self.registry)
        registry[SENSOR] = part(SENSOR)
        registry[SENSOR]["module"] = powered("VIN", 4.5, 5.5)
        project = {"schema_version": 1,
                   "bom": [{"ref": "U1", "part_id": XIAO}, {"ref": "U2", "part_id": SENSOR}],
                   "wiring": [{"net": "3V3", "from": "U1.3V3", "to": "U2.VIN"}]}
        self.assertEqual(plan_build.voltage_of(project, registry)["nets"], [
            net("3V3", [("U2.VIN", SENSOR, [4.5, 5.5])], [4.5, 5.5], unread=[],
                not_stated=["U1.3V3"])])


if __name__ == "__main__":
    unittest.main()
