"""Tests for the build preview's voltage block: each net the wiring makes, the
voltage range its pins' records allow it, and a flag where they allow none
(ADR-0037).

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


def net(name, pins, shared, flag=None, not_stated=(), unread=("U1",)) -> dict:
    return {"net": name, "pins": [{"end": end, "part_id": part, "range": span}
                                  for end, part, span in pins],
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


class VoltageTextTests(WithSpec):
    def preview(self, registry):
        return plan_build.preview(declaring(["none"]), {}, registry, None, self.spec,
                                  as_of=AS_OF, max_age_days=MAX_AGE)

    def test_a_flagged_net_gets_a_line_after_the_i2c_block_and_before_the_wiring(self):
        text = plan_build.render(self.preview(registry_with(powered("VIN", 4.5, 5.5),
                                                            powered("VCC", 1.8, 3.6))))
        self.assertIn(
            "\n  voltage: 3V3: no voltage is in every pin's range: U2.VIN 4.5 to 5.5 V, "
            "U3.VCC 1.8 to 3.6 V; not read, no module pin list: U1\n"
            "  voltage: SDA: no voltage is in every pin's range: U2.SDA 4.5 to 5.5 V, "
            "U3.SDA 1.8 to 3.6 V; not read, no module pin list: U1\n"
            "  voltage: SCL: no voltage is in every pin's range: U2.SCL 4.5 to 5.5 V, "
            "U3.SCL 1.8 to 3.6 V; not read, no module pin list: U1\n"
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


if __name__ == "__main__":
    unittest.main()
