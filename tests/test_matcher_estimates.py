"""The matcher reads the whole of a version 1 inventory (ADR-0020).

Four things are held to account here. An estimated unit still satisfies a
requirement, and each allocation says how many of its units rest on an estimate,
counted units going first. The result says whether a need rests on one. A gap
names the inferred parts that would meet it, which are never allocated. And a
version 0 inventory, or a caller that passes only `owned`, gets what it always got.

Every part, count and project here is invented for the test.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import advisor  # noqa: E402
import plan_build  # noqa: E402
from test_inventory_v1 import evidence  # noqa: E402
from test_plan_build import (  # noqa: E402
    AS_OF, MAX_AGE, WithSpec, call_tool, declaring, fixture_registry, part)
from test_store import environment, load_server  # noqa: E402

A, B, C = "electronic/test-part-a", "electronic/test-part-b", "electronic/test-part-c"
X, Y = "electronic/test-radio-x", "electronic/test-radio-y"
GUESS, SPARE = "electronic/test-guessed-part", "electronic/test-guessed-radio"
REGISTRY = {entry["id"]: entry for entry in (
    part(A), part(B), part(C),
    part(X, ["radio"]), part(Y, ["radio"]),
    part(GUESS), part(SPARE, ["radio"]),
)}
COUNTED, WEIGHED = "counted-by-user", "weighed"


def line(part_id, count, method=COUNTED, number=[0]):
    number[0] += 1
    return {"item_id": f"line-{number[0]}", "part_id": part_id, "candidates": None,
            "confidence": "confirmed_by_user", "bin": method != COUNTED,
            "quantity": {"count": count, "method": method}, "location": None,
            "evidence": None, "history": None, "note": None}


def guessed(part_id, count):
    return dict(line(part_id, count), confidence="inferred",
                evidence=[evidence("marking-ocr", raw_value="INVENTED")])


def write_inventory(folder: Path, *items, name="inventory.json") -> Path:
    path = folder / name
    path.write_text(json.dumps({"schema_version": 1, "owner": None, "note": None,
                                "items": list(items) or None}), encoding="utf-8")
    return path


def project(requires, bom=None, project_id="cut-down"):
    return {"schema_version": 1, "id": project_id, "name": "Cut down",
            "requires": requires, "bom": bom or [], "printed_parts": None}


def bom_line(ref, part_id, alternates=None, optional=False, qty=1):
    return {"ref": ref, "part_id": part_id, "qty": qty, "role": None,
            "alternates": alternates, "distributor_hints": None, "optional": optional}


class _Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def held(self, *items) -> dict:
        return advisor.read_inventory(write_inventory(self.folder, *items), REGISTRY)

    def evaluate(self, proj, *items, **changes) -> dict:
        held = self.held(*items)
        kwargs = dict(advisor.matcher_inputs(held), **changes)
        return advisor.evaluate(proj, held["owned"], REGISTRY, None, **kwargs)


def shares(result, key="satisfied"):
    """requirement -> [(part_id, qty, qty_estimated)] over the entries of one list."""
    return {record["requirement"]: [(a["part_id"], a["qty"], a["qty_estimated"])
                                    for a in record["allocated"]] for record in result[key]}


class EstimateShareTests(_Case):

    def test_the_worked_example_ten_held_six_counted_four_weighed(self):
        proj = project([{"part_id": A, "qty": 3, "note": "first"},
                        {"part_id": A, "qty": 5, "note": "second"}])
        result = self.evaluate(proj, line(A, 6), line(A, 4, WEIGHED))
        first, second = result["satisfied"]
        self.assertEqual(first["allocated"], [{"part_id": A, "qty": 3, "qty_estimated": 0}])
        self.assertEqual(second["allocated"], [{"part_id": A, "qty": 5, "qty_estimated": 2}])
        self.assertTrue(result["buildable"])
        self.assertTrue(result["rests_on_estimate"])

    def test_an_estimated_unit_still_satisfies_so_buildable_is_what_it_was(self):
        proj = project([{"part_id": A, "qty": 4}])
        with_estimates = self.evaluate(proj, line(A, 4, WEIGHED))
        without = self.evaluate(proj, line(A, 4, WEIGHED), estimated=None, probably_have=None)
        self.assertTrue(with_estimates["buildable"])
        self.assertEqual(with_estimates["buildable"], without["buildable"])
        self.assertEqual(with_estimates["makeable"], without["makeable"])
        self.assertEqual(shares(with_estimates), {A: [(A, 4, 4)]})

    def test_counted_units_go_first_across_a_part_and_its_alternate_and_other_needs(self):
        # B has one counted unit and three weighed. The need for B alone is
        # settled first (it has no stand-in) and takes the counted one; the need
        # for A, which B may replace, then takes both of A and three of B.
        proj = project(
            [{"part_id": A, "qty": 5}, {"part_id": B, "qty": 1}],
            [bom_line("U1", A, alternates=[B]), bom_line("U2", B)])
        result = self.evaluate(proj, line(A, 2), line(B, 1), line(B, 3, WEIGHED))
        self.assertEqual(shares(result), {B: [(B, 1, 0)], A: [(A, 2, 0), (B, 3, 3)]})
        self.assertTrue(result["rests_on_estimate"])

    def test_taken_units_add_up_across_three_allocations(self):
        # 10 held, 6 counted: needs of 3 and 2 fit the counted units; the third,
        # of 4, takes the last counted unit and 3 weighed ones.
        proj = project([{"part_id": A, "qty": 3, "note": "first"},
                        {"part_id": A, "qty": 2, "note": "second"},
                        {"part_id": A, "qty": 4, "note": "third"}])
        result = self.evaluate(proj, line(A, 6), line(A, 4, WEIGHED))
        got = [a["qty_estimated"] for r in result["satisfied"] for a in r["allocated"]]
        self.assertEqual(got, [0, 0, 3])
        self.assertTrue(result["rests_on_estimate"])

    def test_an_estimate_in_a_part_the_need_does_not_reach_is_not_its_estimate(self):
        proj = project([{"part_id": A, "qty": 2}], [bom_line("U1", A, alternates=[B])])
        result = self.evaluate(proj, line(A, 2), line(B, 9, WEIGHED))
        self.assertEqual(shares(result), {A: [(A, 2, 0)]})
        self.assertFalse(result["rests_on_estimate"])

    def test_a_capability_need(self):
        # X: one counted, two weighed. Y: two counted. The need takes X first
        # (sorted by id), then Y.
        proj = project([{"capability": "radio", "qty": 4}])
        result = self.evaluate(proj, line(X, 1), line(X, 2, WEIGHED), line(Y, 2))
        self.assertEqual(shares(result), {"capability:radio": [(X, 3, 2), (Y, 1, 0)]})
        self.assertTrue(result["rests_on_estimate"])

    def test_a_gap_records_the_estimate_of_what_it_did_get(self):
        proj = project([{"part_id": A, "qty": 5}])
        result = self.evaluate(proj, line(A, 1), line(A, 2, WEIGHED))
        self.assertFalse(result["buildable"])
        self.assertEqual(result["gaps"][0]["qty_short"], 2)
        self.assertEqual(shares(result, "gaps"), {A: [(A, 3, 2)]})
        self.assertTrue(result["rests_on_estimate"])

    def test_an_optional_line_takes_estimated_units_and_decides_nothing(self):
        proj = project([{"part_id": A, "qty": 1}],
                       [bom_line("U1", A), bom_line("U2", C, optional=True, qty=2)])
        result = self.evaluate(proj, line(A, 1), line(C, 2, WEIGHED))
        [extra] = result["optional"]
        self.assertEqual(extra["allocated"], [{"part_id": C, "qty": 2, "qty_estimated": 2}])
        self.assertFalse(result["rests_on_estimate"])
        self.assertTrue(result["buildable"])

    def test_an_optional_line_is_counted_after_the_needs_in_the_order_of_units(self):
        # The need takes two of A's three units, the counted ones. The optional
        # line, which names B and allows A, finds B absent and takes the third
        # unit of A, the weighed one.
        proj = project([{"part_id": A, "qty": 2}],
                       [bom_line("U1", A), bom_line("U2", B, alternates=[A], optional=True)])
        result = self.evaluate(proj, line(A, 2), line(A, 1, WEIGHED))
        self.assertEqual(shares(result), {A: [(A, 2, 0)]})
        self.assertEqual(result["optional"][0]["allocated"],
                         [{"part_id": A, "qty": 1, "qty_estimated": 1}])
        self.assertFalse(result["rests_on_estimate"])

    def test_a_version_1_inventory_with_no_estimate_says_so_everywhere(self):
        proj = project([{"part_id": A, "qty": 2}, {"capability": "radio", "qty": 1}],
                       [bom_line("U1", A), bom_line("U2", C, optional=True)])
        result = self.evaluate(proj, line(A, 2), line(X, 1), line(C, 1))
        entries = [a for key in ("satisfied", "gaps", "optional")
                   for record in result[key] for a in record["allocated"]]
        self.assertEqual(len(entries), 3)
        self.assertTrue(all(a["qty_estimated"] == 0 for a in entries))
        self.assertIs(result["rests_on_estimate"], False)

    def test_a_part_the_inventory_does_not_hold_has_no_estimate_to_look_up(self):
        proj = project([{"part_id": A, "qty": 1}])
        result = self.evaluate(proj)
        self.assertEqual(result["gaps"][0]["allocated"], [])
        self.assertIs(result["rests_on_estimate"], False)

    def test_filament_takes_no_spool_by_count_and_carries_no_estimate(self):
        spool = "material/test-spool"
        registry = dict(REGISTRY, **{spool: {
            "id": spool, "name": "Spool", "attributes": {"identity": {
                "vendor": "V", "product": "P", "polymer": "PETG", "form": "filament"}}}})
        proj = project([], [])
        proj["printed_parts"] = [{"ref": "CASE", "material": "petg"}]
        result = advisor.evaluate(proj, {spool: 1}, registry, None, estimated={spool: 1},
                                  probably_have={})
        [fil] = result["filament"]
        self.assertEqual(fil["spools"], [{"part_id": spool, "qty": 1}])
        self.assertIs(result["rests_on_estimate"], False)


class VersionZeroTests(_Case):

    def test_without_the_new_arguments_the_answer_has_no_new_key(self):
        proj = project([{"part_id": A, "qty": 2}, {"part_id": B, "qty": 1}])
        result = advisor.evaluate(proj, {A: 2}, REGISTRY, None)
        self.assertNotIn("rests_on_estimate", result)
        for record in result["satisfied"] + result["gaps"] + result["optional"]:
            for entry in record["allocated"]:
                self.assertEqual(set(entry), {"part_id", "qty"})
        for gap in result["gaps"]:
            self.assertNotIn("probably_have", gap)

    def test_a_version_0_inventory_passes_nothing_to_the_matcher(self):
        path = self.folder / "v0.json"
        path.write_text(json.dumps({"items": [{"part_id": A, "qty": 2}]}), encoding="utf-8")
        held = advisor.read_inventory(path, REGISTRY)
        self.assertEqual(advisor.matcher_inputs(held), {})
        self.assertEqual(advisor.matcher_inputs(self.held(line(A, 1))),
                         {"estimated": {A: 0}, "probably_have": {}})

    def test_the_example_inventory_prints_what_it_always_printed(self):
        # The shipped example is version 0: no estimate line, no probably-have line.
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["advisor.py", "what-can-i-build"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                environment():
            if not (advisor.DEFAULT_PARTS / "data").is_dir():
                self.skipTest("OpenPartsCore is not beside this repository")
            self.assertEqual(advisor.main(), 0)
        for words in ("estimate", "probably have"):
            self.assertNotIn(words, out.getvalue())


class ProbablyHaveTests(_Case):

    def test_an_inferred_part_is_never_allocated_and_is_named_by_the_gap(self):
        proj = project([{"part_id": GUESS, "qty": 2}])
        result = self.evaluate(proj, guessed(GUESS, 4))
        [gap] = result["gaps"]
        self.assertEqual(gap["allocated"], [])
        self.assertEqual(gap["qty_short"], 2)
        self.assertEqual(gap["probably_have"], [{"part_id": GUESS, "qty": 4}])
        self.assertFalse(result["buildable"])
        self.assertIs(result["rests_on_estimate"], False)

    def test_through_an_alternate(self):
        proj = project([{"part_id": A, "qty": 1}], [bom_line("U1", A, alternates=[GUESS, C])])
        result = self.evaluate(proj, guessed(GUESS, 1))
        self.assertEqual(result["gaps"][0]["probably_have"], [{"part_id": GUESS, "qty": 1}])
        self.assertEqual(result["gaps"][0]["allocated"], [])

    def test_the_list_is_sorted_by_part_id_whatever_order_the_alternates_come_in(self):
        proj = project([{"part_id": A, "qty": 1}], [bom_line("U1", A, alternates=[C, GUESS])])
        result = self.evaluate(proj, guessed(GUESS, 1), guessed(C, 2))
        self.assertEqual([h["part_id"] for h in result["gaps"][0]["probably_have"]], [GUESS, C])

    def test_through_a_capability_sorted_by_part_id(self):
        proj = project([{"capability": "radio", "qty": 1}])
        result = self.evaluate(proj, guessed(SPARE, 2), guessed(GUESS, 5))
        # GUESS has no capability, so only SPARE would meet it.
        self.assertEqual(result["gaps"][0]["probably_have"], [{"part_id": SPARE, "qty": 2}])
        again = self.evaluate(proj, guessed(SPARE, 2), guessed(X, 1))
        self.assertEqual([h["part_id"] for h in again["gaps"][0]["probably_have"]], [SPARE, X])

    def test_an_empty_list_when_nothing_inferred_would_meet_it(self):
        proj = project([{"part_id": A, "qty": 1}])
        result = self.evaluate(proj, guessed(GUESS, 3))
        self.assertEqual(result["gaps"][0]["probably_have"], [])

    def test_a_satisfied_need_has_no_probably_have(self):
        proj = project([{"part_id": A, "qty": 1}])
        result = self.evaluate(proj, line(A, 1), guessed(A, 2))
        self.assertNotIn("probably_have", result["satisfied"][0])
        self.assertTrue(result["buildable"])

    def test_inferred_units_do_not_change_what_is_owned_or_the_shopping_list(self):
        proj = project([{"part_id": A, "qty": 3}, {"part_id": B, "qty": 1}])
        held = self.held(line(A, 1), line(B, 1, WEIGHED), guessed(A, 5))
        with_extras = advisor.evaluate(proj, held["owned"], REGISTRY, None,
                                       **advisor.matcher_inputs(held))
        plain = advisor.evaluate(proj, held["owned"], REGISTRY, None)
        self.assertEqual(held["owned"], {A: 1, B: 1})
        self.assertEqual(advisor.shopping_list([with_extras], False),
                         advisor.shopping_list([plain], False))
        self.assertEqual(advisor.shopping_list([with_extras], True),
                         advisor.shopping_list([plain], True))
        self.assertEqual(advisor.shopping_list([with_extras], False)[0]["qty"], 2)


class PrintedTests(_Case):

    def render(self, result) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            advisor.render(result)
        return out.getvalue()

    def test_a_line_resting_on_an_estimate_says_how_many_and_the_project_says_if_it_holds(self):
        proj = project([{"part_id": A, "qty": 4}])
        text = self.render(self.evaluate(proj, line(A, 1), line(A, 3, WEIGHED)))
        self.assertIn("[BUILDABLE]", text)
        self.assertIn("buildable if the estimates hold", text)
        self.assertIn(f"3 of 4x {A}", text)
        self.assertIn("an estimate, not a count", text)

    def test_a_project_that_is_short_does_not_claim_to_be_buildable_if_estimates_hold(self):
        proj = project([{"part_id": A, "qty": 4}, {"part_id": B, "qty": 1}])
        text = self.render(self.evaluate(proj, line(A, 4, WEIGHED)))
        self.assertIn("[MISSING PARTS]", text)
        self.assertNotIn("buildable if the estimates hold", text)
        self.assertIn(f"4 of 4x {A}", text)

    def test_a_gap_names_the_parts_probably_held_as_inferred(self):
        text = self.render(self.evaluate(project([{"part_id": GUESS, "qty": 1}]),
                                         guessed(GUESS, 2)))
        self.assertIn(f"probably have 2x {GUESS} (inferred, not counted)", text)

    def test_a_counted_inventory_prints_neither(self):
        text = self.render(self.evaluate(project([{"part_id": A, "qty": 1}]), line(A, 2)))
        self.assertNotIn("estimate", text)
        self.assertNotIn("probably have", text)

    def test_the_plan_build_text_says_the_same(self):
        proj = project([{"part_id": A, "qty": 4}, {"part_id": GUESS, "qty": 1}])
        text = plan_build.render(self.preview_of(proj, line(A, 1), line(A, 3, WEIGHED),
                                                 guessed(GUESS, 1)))
        self.assertIn(f"3 of 4x {A}", text)
        self.assertIn(f"probably have 1x {GUESS} (inferred, not counted)", text)
        buildable = plan_build.render(self.preview_of(
            project([{"part_id": A, "qty": 4}]), line(A, 1), line(A, 3, WEIGHED)))
        self.assertIn("buildable if the estimates hold", buildable)

    def preview_of(self, proj, *items):
        spec = self.folder / "REFUSAL-CATEGORIES.md"
        from test_plan_build import spec_text
        spec.write_text(spec_text(), encoding="utf-8")
        proj = dict(proj, policy_categories=["none"], description="d")
        held = self.held(*items)
        return plan_build.preview(proj, held["owned"], REGISTRY, None, spec, as_of=AS_OF,
                                  max_age_days=MAX_AGE, **advisor.matcher_inputs(held))


class CommandLineTests(_Case):
    """The commands over the real catalogue's env-monitor-modules, with a registry
    holding the parts it names and an inventory of a few lines."""
    BOARD = "boards/adafruit-qtpy-esp32s3"
    SENSOR = "electronic/adafruit-2652-bme280-stemma-qt"
    ALTERNATE = "electronic/sparkfun-15440-bme280-qwiic"
    LEAD = "electronic/lead-jst-sh-1.0-4pin"

    def setUp(self):
        super().setUp()
        data = self.folder / "parts" / "data"
        data.mkdir(parents=True)
        for number, pid in enumerate((
                self.BOARD, self.SENSOR, self.ALTERNATE, self.LEAD,
                "electronic/adafruit-326-oled-128x64-stemma-qt",
                "electronic/sparkfun-23453-oled-128x64-qwiic")):
            (data / f"{number}.json").write_text(json.dumps(part(pid)), encoding="utf-8")
        # The board is weighed (an estimate), the sensor is only inferred.
        self.inventory = write_inventory(
            self.folder, line(self.BOARD, 1, WEIGHED), line(self.LEAD, 1),
            guessed(self.ALTERNATE, 1))
        self.spec = self.folder / "REFUSAL-CATEGORIES.md"
        from test_plan_build import spec_text
        self.spec.write_text(spec_text(), encoding="utf-8")

    def run_script(self, module, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", [module.__name__ + ".py", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                environment():
            code = module.main()
        return code, out.getvalue()

    def advisor_args(self, *argv):
        return (*argv, "--inventory", str(self.inventory), "--parts", str(self.folder / "parts"))

    def test_gaps_in_text_and_data(self):
        code, text = self.run_script(advisor, *self.advisor_args("gaps", "env-monitor-modules"))
        self.assertEqual(code, 1)
        self.assertIn(f"probably have 1x {self.ALTERNATE} (inferred, not counted)", text)
        self.assertIn(f"1 of 1x {self.BOARD}", text)
        code, data = self.run_script(advisor, *self.advisor_args(
            "gaps", "env-monitor-modules", "--json"))
        result = json.loads(data)
        self.assertTrue(result["rests_on_estimate"])
        board = next(r for r in result["satisfied"] if r["requirement"] == self.BOARD)
        self.assertEqual(board["allocated"], [{"part_id": self.BOARD, "qty": 1,
                                               "qty_estimated": 1}])
        sensor = next(g for g in result["gaps"] if g["requirement"] == self.SENSOR)
        self.assertEqual(sensor["probably_have"], [{"part_id": self.ALTERNATE, "qty": 1}])

    def test_what_can_i_build_shows_them_for_every_project(self):
        code, data = self.run_script(advisor, *self.advisor_args("what-can-i-build", "--json"))
        self.assertEqual(code, 0)
        results = json.loads(data)
        self.assertTrue(results)
        self.assertTrue(all("rests_on_estimate" in r for r in results))
        code, text = self.run_script(advisor, *self.advisor_args("what-can-i-build"))
        self.assertIn("an estimate, not a count", text)

    def test_shopping_list_and_sourcing_are_the_same_with_or_without_estimates(self):
        counted = write_inventory(
            self.folder, line(self.BOARD, 1), line(self.LEAD, 1), name="counted.json")
        for argv in (("shopping-list", "--json"), ("shopping-list", "--simultaneous"),
                     ("sourcing", "--as-of", "2026-12-18", "--max-age-days", "90", "--json")):
            with self.subTest(argv=argv):
                with_estimate = self.run_script(advisor, *self.advisor_args(*argv))
                args = list(self.advisor_args(*argv))
                args[args.index("--inventory") + 1] = str(counted)
                self.assertEqual(self.run_script(advisor, *args), with_estimate)

    def test_the_build_preview_shows_them(self):
        code, text = self.run_script(
            plan_build, "env-monitor-modules", "--as-of", AS_OF, "--max-age-days", "90",
            "--inventory", str(self.inventory), "--parts", str(self.folder / "parts"),
            "--spec", str(self.spec), "--json")
        result = json.loads(text)
        self.assertEqual(result["status"], "preview")
        need = result["have_and_need"]
        self.assertTrue(need["rests_on_estimate"])
        sensor = next(g for g in need["gaps"] if g["requirement"] == self.SENSOR)
        self.assertEqual(sensor["probably_have"], [{"part_id": self.ALTERNATE, "qty": 1}])
        code, text = self.run_script(
            plan_build, "env-monitor-modules", "--as-of", AS_OF, "--max-age-days", "90",
            "--inventory", str(self.inventory), "--parts", str(self.folder / "parts"),
            "--spec", str(self.spec))
        self.assertIn("probably have", text)
        self.assertIn(f"1 of 1x {self.BOARD}", text)


class McpToolTests(WithSpec):
    """obc_mcp's tools, called as the plain functions they are."""

    @classmethod
    def setUpClass(cls):
        cls.server = load_server()

    def setUp(self):
        super().setUp()
        # A catalogue of one version 1 project: the fixture, which asks for a
        # development board, a sensor (or its pin-compatible alternate) and a lead.
        self.registry = fixture_registry()
        data = self.folder / "parts" / "data"
        data.mkdir(parents=True)
        for number, entry in enumerate(self.registry.values()):
            (data / f"{number}.json").write_text(json.dumps(entry), encoding="utf-8")
        self.project = declaring(["none"])
        catalogue = self.folder / "projects"
        catalogue.mkdir()
        (catalogue / "env-monitor-modules.json").write_text(
            json.dumps(self.project), encoding="utf-8")
        board = "boards/placeholder-development-board"
        sensor = "electronic/placeholder-climate-sensor-breakout"
        alternate = "electronic/placeholder-pin-compatible-breakout"
        self.inventory = write_inventory(
            self.folder, line(board, 1, WEIGHED), guessed(sensor, 2),
            line(alternate, 1))
        self.board, self.sensor = board, sensor
        self.env = {"OPC_DIR": self.folder / "parts", "OBC_INVENTORY": self.inventory,
                    "OBC_MACHINES": self.folder / "no-machines.json"}
        for target, name, value in (
                (plan_build, "CATALOGUE", catalogue),
                (self.server.advisor, "load_projects", lambda _: [self.project])):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def check(self, result):
        self.assertTrue(result["rests_on_estimate"])
        board = next(r for r in result["satisfied"] if r["requirement"] == self.board)
        self.assertEqual(board["allocated"][0]["qty_estimated"], 1)

    def test_what_can_i_build_gaps_and_the_preview_carry_the_keys(self):
        with environment(**self.env):
            self.check(self.server.what_can_i_build()["results"][0])
            self.check(self.server.gaps("env-monitor-modules"))
        self.check(call_tool(self.server, "env-monitor-modules", **self.env,
                             spec_env=self.spec)["have_and_need"])

    def test_a_gap_names_what_is_probably_held(self):
        # The sensor is held only as inferred, and its alternate is held and counted:
        # nothing short. Take the alternate away and the gap names both.
        write_inventory(self.folder, line(self.board, 1), guessed(self.sensor, 2))
        with environment(**self.env):
            result = self.server.gaps("env-monitor-modules")
        sensor = next(g for g in result["gaps"] if g["requirement"] == self.sensor)
        self.assertEqual(sensor["probably_have"], [{"part_id": self.sensor, "qty": 2}])
        self.assertEqual(sensor["allocated"], [])

    def test_the_shopping_list_is_the_same_with_estimates(self):
        with environment(**self.env):
            estimated = self.server.shopping_list()
            write_inventory(self.folder, line(self.board, 1),
                            line("electronic/placeholder-pin-compatible-breakout", 1))
            counted = self.server.shopping_list()
        # The lead is short in both, and nothing else is.
        self.assertEqual([i["requirement"] for i in estimated["items"]],
                         ["electronic/placeholder-four-way-lead"])
        self.assertEqual(estimated["items"], counted["items"])

    def test_a_version_0_inventory_answers_without_the_new_keys(self):
        v0 = self.folder / "v0.json"
        v0.write_text(json.dumps({"items": [{"part_id": self.board, "qty": 1}]}),
                      encoding="utf-8")
        with environment(**dict(self.env, OBC_INVENTORY=v0)):
            result = self.server.gaps("env-monitor-modules")
        self.assertNotIn("rests_on_estimate", result)
        self.assertTrue(all("probably_have" not in g for g in result["gaps"]))

    def test_the_tool_descriptions_name_the_new_keys(self):
        for tool in (self.server.what_can_i_build, self.server.gaps, self.server.plan_build):
            with self.subTest(tool=tool.__name__):
                for key in ("qty_estimated", "rests_on_estimate", "probably_have"):
                    self.assertIn(key, tool.__doc__)


if __name__ == "__main__":
    unittest.main()
