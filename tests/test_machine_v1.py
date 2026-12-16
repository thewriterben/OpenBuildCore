"""Tests for version 1 of the machine record (ADR-0011): skew, and the fit block.

Every number in a fixture here is invented for the test and describes no
machine. The shipped example carries no fit entry at all, because no fit has
been measured, and a test below holds it to that.

The shape of most of these is a record that must be refused, and the reason it
is refused. A fit number is a physical claim about a printer: one with no
method, no date or no end date is a number somebody recalled.
"""
import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import machines  # noqa: E402
import validate  # noqa: E402

EXAMPLE = ROOT / "example" / "machines.json"


def measurement(value_mm=0.1, **overrides) -> dict:
    entry = {"value_mm": value_mm,
             "how_measured": "Invented for a test: a graded gauge read with a caliper.",
             "measured_on": "2026-12-01", "valid_until": "2027-06-01"}
    entry.update(overrides)
    return entry


def fit_entry(**overrides) -> dict:
    entry = {"material": "pla", "nozzle_diameter_mm": 0.4, "layer_height_mm": 0.2,
             "orientation": "xy",
             "outer_offset": measurement(0.05), "inner_offset": measurement(-0.12),
             "clearance": {"press": measurement(-0.02), "snug": measurement(0.0),
                           "sliding": measurement(0.15), "loose": None}}
    entry.update(overrides)
    return entry


def machine_v1(**overrides) -> dict:
    doc = {
        "schema_version": 1, "machine_id": "bench", "make": "M", "model": "Bench",
        "process": "fdm", "driver": "manual", "tier": 0,
        "envelope_mm": {"x": 220, "y": 220, "z": 250},
        "materials": ["pla", "petg"],
        "constraints": {"nozzle_diameter_mm": 0.4, "min_feature_mm": None,
                        "max_nozzle_temp_c": None, "max_bed_temp_c": None,
                        "chamber_heated": None, "chamber_max_usable_c": None,
                        "min_layer_height_mm": 0.08, "max_layer_height_mm": 0.32,
                        "nozzle_type": None},
        "axis_calibration": {
            "skew": {"xy": {"measured_on": "2026-12-01", "angle_deg": 0.2,
                            "how_measured": "Invented for a test: two diagonals of a square.",
                            "correction": {"firmware_profile": "bench_skew",
                                           "how_applied": "Invented for a test."}}}},
        "measured_throughput": None,
        "fit": [fit_entry()],
        "source": {"citation": "Invented for a test.", "url": None, "retrieved": None,
                   "note": None},
        "note": None,
    }
    doc.update(overrides)
    return doc


def machine_v0(**overrides) -> dict:
    doc = {"schema_version": 0, "machine_id": "old-bench", "make": "M", "model": "Bench",
           "process": "fdm", "envelope_mm": {"x": 220, "y": 220, "z": 250},
           "materials": ["pla"],
           "source": {"citation": "measured with calipers", "retrieved": "2026-08-15"}}
    doc.update(overrides)
    return doc


class _FileCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "machines.json"

    def write(self, *records) -> Path:
        self.path.write_text(json.dumps({"schema_version": 0, "machines": list(records)}),
                             encoding="utf-8")
        return self.path

    def check(self, *records) -> list:
        return validate.check_machines(self.write(*records))

    def refused(self, record, *fragments) -> None:
        """`record` is refused, and one message carries every fragment."""
        errors = self.check(record)
        self.assertTrue(any(all(fragment in error for fragment in fragments)
                            for error in errors),
                        f"no message with {fragments} in {errors}")


class VersionSwitchTests(_FileCase):
    """A machine's own schema_version picks the rules."""

    def test_a_version_1_record_is_accepted(self):
        self.assertEqual([], self.check(machine_v1()))

    def test_a_version_0_record_still_validates_as_version_0(self):
        self.assertEqual([], self.check(machine_v0()))

    def test_one_file_may_hold_both_versions(self):
        self.assertEqual([], self.check(machine_v0(), machine_v1()))

    def test_a_version_0_record_is_held_to_version_0_rules_not_version_1s(self):
        """Version 0 does not write every field out; version 1 does. The same
        short record is fine as version 0 and refused as version 1."""
        short = machine_v0()
        self.assertEqual([], self.check(short))
        self.refused(dict(short, schema_version=1), "missing field \"fit\"")

    def test_a_version_0_record_cannot_carry_the_fit_block(self):
        self.refused(machine_v0(fit=None), "unknown field \"fit\"", "version 0 record")

    def test_a_version_0_record_cannot_carry_a_skew(self):
        """Version 0's rule, unchanged: axis_calibration holds x, y and z."""
        skew = machine_v1()["axis_calibration"]["skew"]
        self.refused(machine_v0(axis_calibration={"skew": skew}), "unknown axis 'skew'")

    def test_a_version_0_field_the_schema_forbids_is_now_refused(self):
        """The shipped K2 record carried three fields under `constraints` that
        machine.schema.json forbids, and nothing noticed: the validator never
        read that schema. A check that cannot fail is not a check."""
        for field, value in (("nozzle_type", "hardened_steel"),
                             ("max_layer_height_mm", 0.32), ("min_layer_height_mm", 0.08)):
            with self.subTest(field=field):
                record = machine_v0(constraints={"nozzle_diameter_mm": 0.4, field: value})
                self.refused(record, "constraints", f"unknown field \"{field}\"")
        self.assertEqual([], self.check(machine_v0(constraints={"nozzle_diameter_mm": 0.4})))

    def test_a_version_0_axis_entry_and_top_level_are_closed_too(self):
        axis = {"verified_on": "2026-08-15", "residual_pct": 0, "how_measured": "caliper",
                "angle_deg": 0.3}
        self.refused(machine_v0(axis_calibration={"x": axis}), "axis_calibration.x",
                     "unknown field \"angle_deg\"")
        self.refused(machine_v0(nozzle="0.4"), "unknown field \"nozzle\"")

    def test_an_unknown_version_is_refused_by_name(self):
        self.refused(machine_v1(schema_version=2), "schema_version 2",
                     "refusing rather than guessing")
        self.refused(machine_v0(schema_version=-1), "refusing rather than guessing")

    def test_a_version_that_is_not_an_integer_is_refused(self):
        for version in ("1", 1.0, True, None):
            with self.subTest(version=version):
                self.refused(machine_v1(schema_version=version), "not an integer")

    def test_a_record_with_no_version_is_refused(self):
        record = machine_v1()
        del record["schema_version"]
        self.refused(record, "has no schema_version")

    def test_a_machine_id_is_used_once_across_versions(self):
        errors = self.check(machine_v0(machine_id="bench"), machine_v1(machine_id="bench"))
        self.assertTrue(any("duplicate machine_id 'bench'" in error for error in errors), errors)

    def test_a_key_written_twice_is_refused(self):
        text = json.dumps({"schema_version": 0, "machines": [machine_v1()]})
        self.path.write_text(text.replace('"fit": [', '"fit": null, "fit": [', 1),
                             encoding="utf-8")
        errors = validate.check_machines(self.path)
        self.assertTrue(any("\"fit\" appears twice" in error for error in errors), errors)

    def test_an_unknown_field_is_refused_in_version_1(self):
        self.refused(machine_v1(colour="grey"), "unknown field \"colour\"",
                     "new schema version")

    def test_every_field_is_written_out(self):
        for field in validate.MACHINE_V1_OBJECTS["machine"]:
            with self.subTest(field=field):
                record = machine_v1()
                del record[field]
                errors = self.check(record)
                self.assertTrue(errors, f"a record with no {field} was accepted")

    def test_an_empty_fit_list_is_refused_in_favour_of_null(self):
        self.refused(machine_v1(fit=[]), "fit", "write null when there is nothing to list")
        self.assertEqual([], self.check(machine_v1(fit=None)))

    def test_layer_heights_are_in_order(self):
        constraints = dict(machine_v1()["constraints"],
                           min_layer_height_mm=0.4, max_layer_height_mm=0.1)
        self.refused(machine_v1(constraints=constraints, fit=None),
                     "min_layer_height_mm 0.4 is above max_layer_height_mm 0.1")


class SkewTests(_FileCase):
    """Skew is a field of axis_calibration, with its date and its method."""

    def skewed(self, **plane) -> dict:
        record = machine_v1()
        record["axis_calibration"]["skew"]["xy"].update(plane)
        return record

    def without(self, field) -> dict:
        record = machine_v1()
        del record["axis_calibration"]["skew"]["xy"][field]
        return record

    def test_a_skew_needs_its_date_its_method_and_its_angle(self):
        for field in ("measured_on", "how_measured", "angle_deg", "correction"):
            with self.subTest(field=field):
                self.refused(self.without(field), "skew.xy", f"missing field \"{field}\"")

    def test_an_uncorrected_skew_says_so_with_null(self):
        self.assertEqual([], self.check(self.skewed(correction=None)))

    def test_measured_as_square_is_zero_and_is_not_the_same_as_unmeasured(self):
        square = self.skewed(angle_deg=0, correction=None)
        self.assertEqual([], self.check(square))
        self.assertEqual("measured", machines.skew_state(square)["state"])
        self.assertEqual(0, machines.skew_state(square)["planes"]["xy"]["angle_deg"])
        self.assertEqual({"state": "unmeasured", "planes": {}},
                         machines.skew_state(machine_v1(axis_calibration=None)))
        self.assertEqual("unmeasured", machines.skew_state(machine_v0())["state"])

    def test_the_angle_is_a_size_not_a_signed_number(self):
        self.refused(self.skewed(angle_deg=-0.2), "angle_deg")
        self.refused(self.skewed(angle_deg="0.2"), "angle_deg")
        self.refused(self.skewed(angle_deg=None), "angle_deg", "must not be null")

    def test_the_date_is_a_day_on_the_calendar(self):
        self.refused(self.skewed(measured_on="2026-02-30"), "measured_on")
        self.refused(self.skewed(measured_on="25/08/2026"), "measured_on")

    def test_only_a_plane_of_the_machine_can_be_skewed(self):
        record = machine_v1()
        record["axis_calibration"]["skew"]["xw"] = record["axis_calibration"]["skew"]["xy"]
        self.refused(record, "skew", "unknown field \"xw\"")

    def test_an_empty_skew_and_an_empty_calibration_are_refused(self):
        self.refused(machine_v1(axis_calibration={"skew": {}}), "names no plane")
        self.refused(machine_v1(axis_calibration={}), "names no axis and no skew")

    def test_the_firmware_profile_is_a_token_because_it_reaches_g_code(self):
        for name in ("k2 skew", "k2_skew\nM104 S300", "k2;M112", "", "-k2"):
            with self.subTest(name=name):
                record = self.skewed(correction={"firmware_profile": name,
                                                 "how_applied": "Invented."})
                self.assertTrue(self.check(record), f"{name!r} was accepted")

    def test_a_skew_is_not_an_axis_to_the_calibration_reader(self):
        """Fails without the change: calibration_state walked every key of
        axis_calibration and read residual_pct from each."""
        axis = {"verified_on": "2026-12-01", "residual_pct": -0.05,
                "how_measured": "Invented.", "rotation_distance": None}
        record = machine_v1()
        record["axis_calibration"].update(x=axis, y=axis, z=axis)
        self.assertEqual([], self.check(record))
        state = machines.calibration_state(record)
        self.assertEqual("verified", state["state"])
        self.assertEqual(["x", "y", "z"], state["axes"])
        self.assertAlmostEqual(0.05, state["worst_residual_pct"])

    def test_a_skew_alone_does_not_verify_any_axis(self):
        self.assertEqual("unknown", machines.calibration_state(machine_v1())["state"])


class FitBlockTests(_FileCase):
    """What the validator refuses in a fit entry (studio plan, contract C4)."""

    def with_entry(self, **overrides) -> dict:
        return machine_v1(fit=[fit_entry(**overrides)])

    def with_number(self, **overrides) -> dict:
        return self.with_entry(outer_offset=measurement(0.05, **overrides))

    def without(self, field) -> dict:
        number = measurement(0.05)
        del number[field]
        return self.with_entry(outer_offset=number)

    def test_a_measurement_with_no_method_is_refused(self):
        self.refused(self.without("how_measured"), "fit[0].outer_offset",
                     "missing field \"how_measured\"")
        self.refused(self.with_number(how_measured="  "), "how_measured", "blank")
        self.refused(self.with_number(how_measured=None), "how_measured", "must not be null")

    def test_a_measurement_with_no_date_is_refused(self):
        self.refused(self.without("measured_on"), "fit[0].outer_offset",
                     "missing field \"measured_on\"")
        self.refused(self.with_number(measured_on=None), "measured_on", "must not be null")
        self.refused(self.with_number(measured_on="2026-13-01"), "measured_on")

    def test_a_measurement_with_no_end_date_is_refused(self):
        self.refused(self.without("valid_until"), "fit[0].outer_offset",
                     "missing field \"valid_until\"")
        self.refused(self.with_number(valid_until=None), "valid_until", "must not be null")

    def test_a_clearance_is_held_to_the_same_rules(self):
        for grade in validate.MACHINE_FIT_GRADES:
            for field in ("how_measured", "measured_on", "valid_until", "value_mm"):
                with self.subTest(grade=grade, field=field):
                    number = measurement()
                    del number[field]
                    clearance = dict(fit_entry()["clearance"], **{grade: number})
                    self.refused(self.with_entry(clearance=clearance),
                                 f"clearance.{grade}", f"missing field \"{field}\"")

    def test_a_measurement_cannot_expire_before_it_was_made(self):
        self.refused(self.with_number(measured_on="2026-12-01", valid_until="2026-11-30"),
                     "valid_until 2026-11-30 is before measured_on 2026-12-01")
        same_day = self.with_number(measured_on="2026-12-01", valid_until="2026-12-01")
        self.assertEqual([], self.check(same_day))

    def test_a_skew_in_the_fit_block_is_refused_and_told_where_it_lives(self):
        for where, key in (("entry", "skew_deg"), ("entry", "xy_skew"),
                           ("number", "skew"), ("clearance", "skew_deg")):
            with self.subTest(where=where, key=key):
                entry = fit_entry()
                target = {"entry": entry, "number": entry["outer_offset"],
                          "clearance": entry["clearance"]}[where]
                target[key] = 0.34
                self.refused(machine_v1(fit=[entry]), f"unknown field \"{key}\"",
                             "axis_calibration owns those")

    def test_a_machine_scale_or_a_shrinkage_in_the_fit_block_is_refused(self):
        for key in ("scale_pct", "x_scale", "shrinkage_pct", "material_shrink"):
            with self.subTest(key=key):
                self.refused(self.with_entry(**{key: 0.4}), f"unknown field \"{key}\"",
                             "each number has one owner")

    def test_zero_and_an_interference_are_measurements(self):
        clearance = {"press": measurement(-0.03), "snug": measurement(0),
                     "sliding": measurement(0.0), "loose": None}
        self.assertEqual([], self.check(self.with_entry(clearance=clearance)))

    def test_a_measurement_holds_a_number_and_unmeasured_is_one_level_up(self):
        """Not measured is `"snug": null`, never a measurement whose value is null."""
        for value in (None, "0.1", True, [0.1]):
            with self.subTest(value=value):
                self.refused(self.with_entry(outer_offset=measurement(value)), "value_mm")
        not_a_number = self.with_entry(outer_offset=measurement(float("nan")))
        self.assertTrue(self.check(not_a_number), "NaN was accepted as a measurement")

    def test_every_grade_is_written_out(self):
        clearance = fit_entry()["clearance"]
        del clearance["loose"]
        self.refused(self.with_entry(clearance=clearance), "clearance",
                     "missing field \"loose\"")

    def test_an_entry_that_measures_nothing_is_refused(self):
        nothing = {grade: None for grade in validate.MACHINE_FIT_GRADES}
        self.refused(self.with_entry(outer_offset=None, inner_offset=None, clearance=nothing),
                     "fit[0]", "measures nothing")

    def test_one_key_holds_one_entry(self):
        record = machine_v1(fit=[fit_entry(), fit_entry()])
        self.refused(record, "fit[1]", "one key holds one entry")
        other = machine_v1(fit=[fit_entry(), fit_entry(orientation="xz")])
        self.assertEqual([], self.check(other))

    def test_the_key_is_checked(self):
        self.refused(self.with_entry(material="nylon-x"), "is not one of this machine's materials")
        self.refused(self.with_entry(layer_height_mm=0.6), "outside this machine's layer heights")
        self.refused(self.with_entry(orientation="flat"), "orientation", "is not one of")
        self.refused(self.with_entry(nozzle_diameter_mm=0), "nozzle_diameter_mm")
        for field in validate.MACHINE_FIT_KEY:
            with self.subTest(field=field):
                entry = fit_entry()
                del entry[field]
                self.refused(machine_v1(fit=[entry]), f"missing field \"{field}\"")

    def test_an_expired_measurement_is_still_a_valid_record(self):
        """The validator does not know what day it is, and an old measurement is
        still a true record. Whether it may be used is the reader's question
        (FitLookupTests)."""
        old = self.with_number(measured_on="2020-01-01", valid_until="2020-06-01")
        self.assertEqual([], self.check(old))


class FitLookupTests(unittest.TestCase):
    """The reader: unmeasured, valid and expired are three different answers."""

    KEY = ("pla", 0.4, 0.2, "xy")

    def lookup(self, record, today, key=None) -> dict:
        return machines.fit_lookup(record, *(key or self.KEY), today=today)

    def test_no_fit_block_is_unmeasured_not_zero(self):
        for record in (machine_v1(fit=None), machine_v0()):
            with self.subTest(version=record["schema_version"]):
                answer = self.lookup(record, date(2026, 12, 14))
                self.assertEqual("unmeasured", answer["state"])
                self.assertEqual(set(machines.FIT_NUMBERS), set(answer["numbers"]))
                for number in answer["numbers"].values():
                    self.assertEqual({"state": "unmeasured", "value_mm": None}, number)

    def test_measured_as_zero_is_a_valid_number_and_not_unmeasured(self):
        answer = self.lookup(machine_v1(), date(2026, 12, 14))
        snug = answer["numbers"]["clearance.snug"]
        self.assertEqual("valid", snug["state"])
        self.assertIsNotNone(snug["value_mm"])
        self.assertEqual(0.0, snug["value_mm"])
        loose = answer["numbers"]["clearance.loose"]
        self.assertEqual("unmeasured", loose["state"])
        self.assertIsNone(loose["value_mm"])

    def test_a_valid_measurement_comes_back_with_its_method_and_dates(self):
        answer = self.lookup(machine_v1(), date(2026, 12, 14))
        self.assertEqual("measured", answer["state"])
        self.assertEqual("2026-12-14", answer["as_of"])
        outer = answer["numbers"]["outer_offset"]
        self.assertEqual(("valid", 0.05, "2026-12-01", "2027-06-01"),
                         (outer["state"], outer["value_mm"], outer["measured_on"],
                          outer["valid_until"]))
        self.assertTrue(outer["how_measured"])
        self.assertEqual(-0.12, answer["numbers"]["inner_offset"]["value_mm"])
        self.assertEqual(-0.02, answer["numbers"]["clearance.press"]["value_mm"])

    def test_the_last_valid_day_is_valid_and_the_next_day_is_not(self):
        on_the_day = self.lookup(machine_v1(), date(2027, 6, 1))
        self.assertEqual("valid", on_the_day["numbers"]["clearance.sliding"]["state"])
        day_after = self.lookup(machine_v1(), date(2027, 6, 2))
        self.assertEqual("expired", day_after["numbers"]["clearance.sliding"]["state"])

    def test_an_expired_measurement_is_never_handed_back_as_a_value(self):
        """A reader that takes value_mm without reading the state gets None,
        not last year's number."""
        answer = self.lookup(machine_v1(), date(2030, 1, 1))
        for name in ("outer_offset", "inner_offset", "clearance.press", "clearance.snug",
                     "clearance.sliding"):
            with self.subTest(name=name):
                number = answer["numbers"][name]
                self.assertEqual("expired", number["state"])
                self.assertIsNone(number["value_mm"])
                self.assertIn("expired_value_mm", number)
                self.assertEqual("2027-06-01", number["valid_until"])
        self.assertEqual("unmeasured", answer["numbers"]["clearance.loose"]["state"])

    def test_each_number_expires_on_its_own_date(self):
        entry = fit_entry(outer_offset=measurement(0.05, valid_until="2026-12-10"))
        answer = self.lookup(machine_v1(fit=[entry]), date(2026, 12, 14))
        self.assertEqual("expired", answer["numbers"]["outer_offset"]["state"])
        self.assertEqual("valid", answer["numbers"]["inner_offset"]["state"])

    def test_another_key_is_unmeasured(self):
        for key in (("petg", 0.4, 0.2, "xy"), ("pla", 0.6, 0.2, "xy"),
                    ("pla", 0.4, 0.28, "xy"), ("pla", 0.4, 0.2, "xz")):
            with self.subTest(key=key):
                answer = self.lookup(machine_v1(), date(2026, 12, 14), key)
                self.assertEqual("unmeasured", answer["state"])
                self.assertTrue(all(number["value_mm"] is None
                                    for number in answer["numbers"].values()))

    def test_the_day_is_an_argument_and_is_never_read_from_the_clock(self):
        with self.assertRaises(TypeError):
            machines.fit_lookup(machine_v1(), *self.KEY)
        first = self.lookup(machine_v1(), date(2027, 1, 1))
        self.assertEqual(first, self.lookup(machine_v1(), date(2027, 1, 1)))

    def test_the_summary_counts_valid_and_expired_apart(self):
        self.assertEqual("not measured",
                         machines.fit_summary(machine_v1(fit=None), date(2026, 12, 14)))
        self.assertIn("5 number(s) valid, 0 expired",
                      machines.fit_summary(machine_v1(), date(2026, 12, 14)))
        self.assertIn("0 number(s) valid, 5 expired",
                      machines.fit_summary(machine_v1(), date(2030, 1, 1)))


class FitCommandTests(_FileCase):
    def run_fit(self, *extra) -> tuple:
        argv = ["machines.py", "fit", "--machines", str(self.path), "--machine", "bench",
                "--material", "pla", "--nozzle-mm", "0.4", "--layer-mm", "0.2",
                "--orientation", "xy", *extra]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", argv), redirect_stdout(out), redirect_stderr(err):
            code = machines.main()
        return code, out.getvalue(), err.getvalue()

    def test_a_valid_fit_exits_0_and_an_expired_one_exits_1(self):
        self.write(machine_v1())
        code, out, _ = self.run_fit("--today", "2026-12-14")
        self.assertEqual(0, code)
        self.assertIn("clearance.snug", out)
        self.assertNotIn("EXPIRED", out)
        code, out, _ = self.run_fit("--today", "2030-01-01")
        self.assertEqual(1, code)
        self.assertIn("EXPIRED on 2027-06-01", out)

    def test_an_unmeasured_fit_exits_1_and_says_it_is_not_zero(self):
        self.write(machine_v1(fit=None))
        code, out, _ = self.run_fit("--today", "2026-12-14")
        self.assertEqual(1, code)
        self.assertIn("no fit has been measured", out)

    def test_the_key_is_never_guessed(self):
        self.write(machine_v1())
        argv = ["machines.py", "fit", "--machines", str(self.path), "--machine", "bench"]
        err = io.StringIO()
        with mock.patch.object(sys, "argv", argv), redirect_stderr(err):
            self.assertEqual(2, machines.main())
        self.assertIn("--material", err.getvalue())
        self.assertIn("--orientation", err.getvalue())


class ShippedExampleTests(unittest.TestCase):
    def setUp(self):
        self.machines = machines.load_machines(EXAMPLE)
        self.by_id = {m["machine_id"]: m for m in self.machines}
        self.k2 = self.by_id["k2-plus"]
        self.small = self.by_id["example-small-fdm"]

    def test_the_example_file_is_valid(self):
        self.assertEqual([], validate.check_machines(EXAMPLE))

    def test_the_example_holds_both_versions(self):
        self.assertEqual({"k2-plus": 1, "example-bench-fdm": 0, "example-small-fdm": 1},
                         {m["machine_id"]: m["schema_version"] for m in self.machines})

    def test_no_shipped_machine_carries_a_fit_entry(self):
        """No fit has been measured on any machine, so the example holds no
        clearance at all. A fit entry here would be a made-up number."""
        for machine in self.machines:
            self.assertIsNone(machine.get("fit"), machine["machine_id"])
            answer = machines.fit_lookup(machine, "pla", 0.4, 0.2, "xy", today=date(2026, 12, 14))
            self.assertEqual("unmeasured", answer["state"])

    def test_the_k2_skew_is_a_field_and_no_longer_only_a_note(self):
        xy = self.k2["axis_calibration"]["skew"]["xy"]
        self.assertEqual(("2026-08-25", 0.34), (xy["measured_on"], xy["angle_deg"]))
        self.assertIn("AC 142.16, BD 141.33, AD 100.03", xy["how_measured"])
        self.assertIn("0.005856 rad = 0.34 degrees", xy["how_measured"])
        self.assertEqual("k2_skew", xy["correction"]["firmware_profile"])
        self.assertIn("SKEW_PROFILE LOAD=k2_skew", xy["correction"]["how_applied"])
        self.assertIn("OPT-IN PER PRINT", xy["correction"]["how_applied"])
        self.assertNotIn("XY SKEW, MEASURED", self.k2["note"])
        self.assertNotIn("142.16", self.k2["note"])
        self.assertIn("axis_calibration.skew.xy", self.k2["note"])
        self.assertEqual(["xy"], list(self.k2["axis_calibration"]["skew"]))

    def test_the_k2_is_still_verified_on_three_axes(self):
        state = machines.calibration_state(self.k2)
        self.assertEqual(("verified", ["x", "y", "z"]), (state["state"], state["axes"]))

    def test_the_k2_writes_what_it_does_not_know_as_null(self):
        constraints = self.k2["constraints"]
        self.assertEqual(set(validate.MACHINE_V1_OBJECTS["constraints"]), set(constraints))
        self.assertIsNone(constraints["max_bed_temp_c"])
        self.assertIsNone(constraints["min_feature_mm"])
        self.assertEqual((0.08, 0.32, "hardened_steel"),
                         (constraints["min_layer_height_mm"], constraints["max_layer_height_mm"],
                          constraints["nozzle_type"]))

    def test_the_second_machine_is_synthetic_and_says_so(self):
        self.assertIn("synthetic", self.small["model"].lower())
        self.assertIn("SYNTHETIC", self.small["source"]["citation"])
        self.assertIsNone(self.small["axis_calibration"])
        self.assertIsNone(self.small["measured_throughput"])

    def test_the_second_machine_has_a_smaller_bed_and_another_nozzle(self):
        for axis in ("x", "y", "z"):
            self.assertLess(self.small["envelope_mm"][axis], self.k2["envelope_mm"][axis])
        self.assertNotEqual(self.small["constraints"]["nozzle_diameter_mm"],
                            self.k2["constraints"]["nozzle_diameter_mm"])

    def test_the_two_machines_answer_differently(self):
        """More than one machine is covered: a part the K2's bed takes and the
        small bed does not, and a feature the 0.4 nozzle makes and the 0.6
        does not."""
        wide = (200, 200, 50)
        self.assertTrue(machines.evaluate(self.k2, wide, "pla", None, None)["can_print"])
        small = machines.evaluate(self.small, wide, "pla", None, None)
        self.assertFalse(small["can_print"])
        self.assertIn("does not fit", small["blockers"][0])

        fine = (40, 30, 12)
        self.assertTrue(machines.evaluate(self.k2, fine, "pla", 0.5, None)["can_print"])
        self.assertFalse(machines.evaluate(self.small, fine, "pla", 0.5, None)["can_print"])
        self.assertTrue(machines.evaluate(self.small, fine, "pla", 0.6, None)["can_print"])

    def test_the_fields_the_g_code_check_reads_keep_their_names_and_places(self):
        """OBCSlicer's G-code check reads these four by name from a machine
        record. Version 1 moves none of them; it writes an unknown limit as
        null where version 0 left it out."""
        for machine in self.machines:
            with self.subTest(machine=machine["machine_id"]):
                self.assertIsInstance(machine["machine_id"], str)
                for axis in ("x", "y", "z"):
                    self.assertGreater(machine["envelope_mm"][axis], 0)
                constraints = machine.get("constraints") or {}
                for limit in ("max_nozzle_temp_c", "max_bed_temp_c"):
                    self.assertIsInstance(constraints.get(limit), (int, float, type(None)))

    def test_the_list_command_shows_skew_and_fit(self):
        out = io.StringIO()
        with redirect_stdout(out):
            machines.render_list(self.machines, date(2026, 12, 14))
        text = out.getvalue()
        self.assertIn("skew: xy 0.34 deg, measured 2026-08-25", text)
        self.assertIn("k2_skew", text)
        self.assertEqual(3, text.count("fit: not measured"))
        text.encode("cp1252")


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.v1 = validate.machine_schema_v1_document()
        self.v0 = json.loads((ROOT / "schema" / "machine.schema.json").read_text(encoding="utf-8"))

    def test_the_version_1_schema_file_is_generated_from_the_validator(self):
        on_disk = (ROOT / "schema" / "machine.v1.schema.json").read_bytes().decode("utf-8")
        self.assertTrue(on_disk == validate.machine_schema_v1_text(),
                        "schema/machine.v1.schema.json differs from the tables in "
                        "scripts/validate.py; run python scripts/validate.py "
                        "--write-machine-v1-schema")

    def test_the_version_0_schema_is_unchanged_in_what_it_names(self):
        self.assertEqual({"const": 0}, self.v0["properties"]["schema_version"])
        self.assertNotIn("fit", self.v0["properties"])
        self.assertNotIn("skew", self.v0["properties"]["axis_calibration"]["properties"])

    def test_the_two_schemas_have_their_own_identifiers(self):
        self.assertEqual("openbuildcore/machine.v1.schema.json", self.v1["$id"])
        self.assertNotEqual(self.v0.get("$id"), self.v1["$id"])
        project = json.loads(
            (ROOT / "schema" / "project.v1.schema.json").read_text(encoding="utf-8"))
        self.assertNotEqual(project["$id"], self.v1["$id"])

    def test_the_schema_says_version_1_and_closes_every_object(self):
        defs = self.v1["$defs"]
        self.assertEqual({"const": 1}, defs["version_one"])
        for name in validate.MACHINE_V1_OBJECTS:
            self.assertIs(False, defs[name]["additionalProperties"], name)

    def test_a_fit_measurement_requires_its_method_and_both_dates(self):
        self.assertEqual(["value_mm", "how_measured", "measured_on", "valid_until"],
                         self.v1["$defs"]["fit_measurement"]["required"])

    def test_no_fit_object_has_a_field_another_record_owns(self):
        for name in ("fit_entry", "fit_clearance", "fit_measurement"):
            for field in validate.MACHINE_V1_OBJECTS[name]:
                self.assertIsNone(validate.FIT_FOREIGN_RE.search(field), f"{name}.{field}")

    def test_a_measured_key_is_optional_only_in_calibration_and_skew(self):
        defs = self.v1["$defs"]
        self.assertNotIn("required", defs["axis_calibration"])
        self.assertNotIn("required", defs["skew"])
        self.assertIn("fit", defs["machine"]["required"])

    def test_the_generated_schema_is_stable(self):
        self.assertEqual(validate.machine_schema_v1_text(), validate.machine_schema_v1_text())
        self.assertEqual(copy.deepcopy(self.v1), validate.machine_schema_v1_document())


if __name__ == "__main__":
    unittest.main()
