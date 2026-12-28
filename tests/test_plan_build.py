#!/usr/bin/env python3
"""Tests for plan-build (ADR-0014): the build preview and its refusal check.

What is pinned here is what the preview may never do: go ahead without reading
the refusal list, read an id the list does not hold as permitted, read a
missing declaration as `none` for a project that is not the catalogue's, state
a print time or a filament mass nobody measured, or write a file. obc_mcp's
`plan_build` tool is held to the same: it is called here as a function, against
a stand-in for the MCP SDK, so these run where no SDK is installed.

No copy of ProjectBINGO's list is kept in these tests. The tables they read
are written here with made-up ids under `example.`, which is not a namespace
of the list. The tests that read the real list read it from the ProjectBINGO
checkout beside this repository and take every id from the file.
"""
from __future__ import annotations

import builtins
import contextlib
import copy
import hashlib
import inspect
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import advisor  # noqa: E402
import machines as machines_lib  # noqa: E402
import plan_build  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402
from test_store import environment, load_server  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "env-monitor-modules.json"
HAVE_REAL_REGISTRY = (advisor.DEFAULT_PARTS / "data").is_dir()
HAVE_REAL_SPEC = plan_build.DEFAULT_SPEC.is_file()

AS_OF, MAX_AGE = "2026-12-16", 90

# Made-up categories, for tables written in these tests.
REFUSED = "example.refused"
OPT_IN = "example.opt-in"
UNLESS = "example.unless"
ROWS = (
    (f"`{REFUSED}`", "a made-up category the list refuses", "**refuse network-wide**"),
    (f"`{UNLESS}`", "a made-up category a node may accept",
     "refuse unless node opts in with stated competence"),
    (f"`{OPT_IN}`", "a made-up category that varies by place",
     "node opt-in (jurisdiction-varying; TODO(source))"),
)
HEADER = "| category id | covers | default network stance |"
SEPARATOR = "|---|---|---|"


def table(rows=ROWS, header=HEADER, separator=SEPARATOR) -> str:
    lines = [header] + ([separator] if separator else [])
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def spec_text(body: str | None = None) -> str:
    return ("# A list written for a test\n\nSome words before the table.\n\n"
            + (table() if body is None else body)
            + "\n\nSome words after it, `none` among them.\n")


def part(pid, capabilities=()):
    return {"id": pid, "namespace": pid.split("/")[0], "name": pid.split("/")[1],
            "attributes": {"capabilities": list(capabilities)}}


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def fixture_registry() -> dict:
    """A record for every part the fixture names. They are placeholders there,
    and stay placeholders here."""
    project = fixture()
    ids = {req["part_id"] for req in project["requires"] if "part_id" in req}
    for line in project["bom"]:
        ids.add(line["part_id"])
        ids.update(line["alternates"] or [])
    return {pid: part(pid) for pid in sorted(ids)}


def declaring(categories, **changes) -> dict:
    project = fixture()
    project["policy_categories"] = categories
    project.update(changes)
    return project


def version_0() -> dict:
    return {"schema_version": 0, "id": "cut-down", "name": "Cut down",
            "description": "A thing.",
            "requires": [{"part_id": "boards/placeholder-development-board", "qty": 1}]}


def codes(result: dict) -> list:
    return [decline["code"] for decline in result["declined"]]


BUILD_KEYS = ("have_and_need", "to_buy", "tools", "skills", "print", "hazards", "wiring",
              "i2c", "voltage")


@contextlib.contextmanager
def writes_and_connections_refused():
    """Inside this, opening a file for writing, making, replacing or removing
    one, and opening a socket each fail the test."""
    real_open, real_os_open = io.open, os.open
    refuse = AssertionError("the preview wrote a file or made a connection")

    def read_only(file, mode="r", *args, **kwargs):
        if set(mode) & set("wax+"):
            raise refuse
        return real_open(file, mode, *args, **kwargs)

    def read_only_os(path, flags, *args, **kwargs):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC):
            raise refuse
        return real_os_open(path, flags, *args, **kwargs)

    with mock.patch.object(builtins, "open", read_only), \
            mock.patch.object(io, "open", read_only), \
            mock.patch.object(os, "open", read_only_os), \
            mock.patch("os.mkdir", side_effect=refuse), \
            mock.patch("os.replace", side_effect=refuse), \
            mock.patch("os.remove", side_effect=refuse), \
            mock.patch("socket.socket", side_effect=refuse):
        yield


class WithSpec(unittest.TestCase):
    """A folder with a list written for the test in it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.spec = self.write(spec_text())

    def write(self, text: str, name: str = "REFUSAL-CATEGORIES.md", newline: str = "\n") -> Path:
        path = self.folder / name
        path.write_bytes(text.replace("\n", newline).encode("utf-8"))
        return path

    def preview(self, project, spec=None, from_catalogue=False, owned=None):
        return plan_build.preview(project, owned or {}, fixture_registry(), None,
                                  self.spec if spec is None else spec,
                                  as_of=AS_OF, max_age_days=MAX_AGE,
                                  from_catalogue=from_catalogue)

    def assert_declined(self, result, *expected_codes):
        self.assertEqual(result["status"], "declined", result)
        self.assertEqual(codes(result), list(expected_codes))
        for key in BUILD_KEYS:
            self.assertNotIn(key, result, "a declined preview shows nothing of the build")
        for decline in result["declined"]:
            self.assertTrue(decline["reason"].strip())


class ReadingTheListTests(WithSpec):
    def test_the_table_is_read_row_by_row(self):
        listed = plan_build.read_refusal_list(self.spec)["categories"]
        self.assertEqual(list(listed), [REFUSED, UNLESS, OPT_IN])
        self.assertEqual({cid: row["refused_network_wide"] for cid, row in listed.items()},
                         {REFUSED: True, UNLESS: False, OPT_IN: False})
        self.assertEqual(listed[REFUSED]["stance"], "refuse network-wide")
        self.assertEqual(listed[OPT_IN]["stance"],
                         "node opt-in (jurisdiction-varying; TODO(source))")
        self.assertEqual(listed[UNLESS]["covers"], "a made-up category a node may accept")

    def test_the_hash_is_of_the_file_as_committed(self):
        lf = plan_build.read_refusal_list(self.spec)
        crlf = plan_build.read_refusal_list(
            self.write(spec_text(), name="crlf.md", newline="\r\n"))
        self.assertIn(b"\r\n", (self.folder / "crlf.md").read_bytes())
        self.assertEqual(lf["sha256"], hashlib.sha256(spec_text().encode("utf-8")).hexdigest())
        self.assertEqual(crlf["sha256"], lf["sha256"])
        self.assertEqual(crlf["categories"], lf["categories"])

    def test_a_changed_file_has_a_changed_hash(self):
        before = plan_build.read_refusal_list(self.spec)["sha256"]
        after = plan_build.read_refusal_list(self.write(spec_text() + "One more line.\n"))
        self.assertNotEqual(after["sha256"], before)

    def test_a_missing_file_is_named(self):
        missing = self.folder / "nowhere" / "REFUSAL-CATEGORIES.md"
        with self.assertRaises(plan_build.RefusalListError) as raised:
            plan_build.read_refusal_list(missing)
        self.assertIn(str(missing), str(raised.exception))

    def test_a_folder_is_not_a_list(self):
        with self.assertRaises(plan_build.RefusalListError):
            plan_build.read_refusal_list(self.folder)

    def test_a_table_in_another_form_is_not_read(self):
        one = ROWS[0]
        cases = {
            "no table": "No table here.",
            "two tables": table() + "\n\nAgain:\n\n" + table(),
            "another header": table(header="| id | covers | stance |"),
            "no separator row": table(separator=None),
            "no rows": table(rows=()),
            "a row of four cells": table(rows=(one + ("more",),)),
            "a row of two cells": table(rows=(one[:2],)),
            "an id not in backticks": table(rows=((REFUSED, one[1], one[2]),)),
            "an id that is not one": table(rows=(("`Example Refused`", one[1], one[2]),)),
            "two ids in a cell": table(rows=((f"`{REFUSED}` `{OPT_IN}`", one[1], one[2]),)),
            "none as a row": table(rows=(("`none`", one[1], one[2]),)),
            "an id twice": table(rows=(one, one)),
            "nothing covered": table(rows=((one[0], "", one[2]),)),
            "no stance": table(rows=((one[0], one[1], ""),)),
            "a stance in other words": table(rows=((one[0], one[1], "allowed everywhere"),)),
            "a stance that only starts alike": table(
                rows=((one[0], one[1], "refuse network-wide, mostly"),)),
            "a stance run together": table(rows=((one[0], one[1], "node opt-in-ish"),)),
        }
        for name, body in cases.items():
            with self.subTest(name):
                path = self.write(spec_text(body), name="case.md")
                with self.assertRaises(plan_build.RefusalListError) as raised:
                    plan_build.read_refusal_list(path)
                self.assertIn(str(path), str(raised.exception))

    def test_a_file_that_is_not_text_is_not_read(self):
        path = self.folder / "bytes.md"
        path.write_bytes(b"\xff\xfe" + table().encode("utf-8"))
        with self.assertRaises(plan_build.RefusalListError):
            plan_build.read_refusal_list(path)


class RefusalCheckTests(WithSpec):
    """Threat T17's two tests are the first and the fourth here."""

    def test_a_well_formed_but_misspelt_category_is_declined(self):
        # T17: `weapons.firearm` is the plan's own example of an id that looks
        # right and is on no list. One letter off a listed id is the same case.
        for misspelt in ("weapons.firearm", REFUSED[:-1], OPT_IN + "s"):
            with self.subTest(misspelt):
                result = self.preview(declaring([misspelt]))
                self.assert_declined(result, "category-not-on-list")
                [decline] = result["declined"]
                self.assertEqual(decline["category"], misspelt)
                self.assertIn(repr(misspelt), decline["reason"])
                self.assertEqual(result["refusal"]["categories"],
                                 [{"id": misspelt, "on_list": False, "verdict": "not-on-list"}])

    def test_a_category_refused_network_wide_is_declined(self):
        result = self.preview(declaring([REFUSED]))
        self.assert_declined(result, "category-refused-network-wide")
        self.assertIn(REFUSED, result["declined"][0]["reason"])
        self.assertEqual(result["refusal"]["categories"][0]["stance"], "refuse network-wide")

    def test_none_is_accepted(self):
        result = self.preview(declaring(["none"]))
        self.assertEqual(result["status"], "preview")
        self.assertEqual(result["declined"], [])
        self.assertEqual(result["refusal"]["declared"], ["none"])
        self.assertEqual(result["refusal"]["declared_by"], "manifest")
        self.assertEqual(result["refusal"]["categories"],
                         [{"id": "none", "on_list": None, "verdict": "none-declared"}])

    def test_with_the_list_missing_every_project_is_declined(self):
        # T17: the list itself is absent. Nothing is previewed, `none` included.
        missing = self.folder / "nowhere" / "REFUSAL-CATEGORIES.md"
        projects = {
            "declares none": (declaring(["none"]), False),
            "declares a refused category": (declaring([REFUSED]), False),
            "the catalogue's": (declaring(None), True),
            "version 0, the catalogue's": (version_0(), True),
        }
        for name, (project, from_catalogue) in projects.items():
            with self.subTest(name):
                result = self.preview(project, spec=missing, from_catalogue=from_catalogue)
                self.assert_declined(result, "refusal-list-unreadable")
                self.assertIn(str(missing), result["declined"][0]["reason"])
                self.assertIsNone(result["refusal"]["list"])
                self.assertIsNone(result["refusal"]["categories"])

    def test_with_the_table_in_another_form_every_project_is_declined(self):
        other = self.write(spec_text(table(header="| id | covers | stance |")), name="other.md")
        for name, project in {"none": declaring(["none"]), "refused": declaring([REFUSED])}.items():
            with self.subTest(name):
                result = self.preview(project, spec=other)
                self.assert_declined(result, "refusal-list-unreadable")
                self.assertIn(str(other), result["declined"][0]["reason"])

    def test_the_preview_shows_which_list_it_read(self):
        shown = self.preview(declaring(["none"]))["refusal"]["list"]
        self.assertEqual(shown["path"], str(self.spec))
        self.assertEqual(shown["sha256"],
                         hashlib.sha256(spec_text().encode("utf-8")).hexdigest())
        self.assertEqual(shown["categories_listed"], len(ROWS))
        declined = self.preview(declaring([REFUSED]))["refusal"]["list"]
        self.assertEqual(declined, shown)

    def test_every_reason_is_given_not_only_the_first(self):
        result = self.preview(declaring([REFUSED, "example.unknown"]))
        self.assert_declined(result, "category-refused-network-wide", "category-not-on-list")

    def test_a_listed_category_that_is_not_refused_is_shown_with_its_stance(self):
        # The plan names two declines and is silent on this case. ADR-0014
        # records Benji's choice of 2026-12-16: the preview goes ahead and
        # the list's own words are shown.
        for category, stance in ((UNLESS, ROWS[1][2]), (OPT_IN, ROWS[2][2])):
            with self.subTest(category):
                result = self.preview(declaring([category]))
                self.assertEqual(result["status"], "preview")
                self.assertEqual(result["refusal"]["categories"], [{
                    "id": category, "on_list": True,
                    "covers": plan_build.read_refusal_list(self.spec)["categories"][category][
                        "covers"],
                    "stance": stance, "verdict": "listed-not-refused-network-wide"}])
                self.assertIn(stance, plan_build.render(result))


class DeclarationTests(WithSpec):
    def test_the_catalogue_declares_none_for_its_own_projects(self):
        for name, project in {"version 1": declaring(None), "version 0": version_0()}.items():
            with self.subTest(name):
                result = self.preview(project, from_catalogue=True)
                self.assertEqual(result["status"], "preview")
                self.assertEqual(result["refusal"]["declared"], ["none"])
                self.assertEqual(result["refusal"]["declared_by"], "catalogue")

    def test_no_declaration_is_not_none_outside_the_catalogue(self):
        absent = declaring(None)
        del absent["policy_categories"]
        projects = {
            "null, imported": declaring(None, trust="imported"),
            "null, user-defined": declaring(None, trust="user-defined"),
            "absent, imported": dict(absent, trust="imported"),
            "version 0": version_0(),
        }
        for name, project in projects.items():
            with self.subTest(name):
                result = self.preview(project, from_catalogue=False)
                self.assert_declined(result, "no-declaration")
                self.assertIsNone(result["refusal"]["declared"])

    def test_a_file_that_calls_itself_the_catalogues_is_not_believed(self):
        result = self.preview(declaring(None, trust="catalogue"), from_catalogue=False)
        self.assert_declined(result, "no-declaration")

    def test_a_file_in_the_catalogue_that_is_not_the_catalogues_is_not_given_none(self):
        result = self.preview(declaring(None, trust="imported"), from_catalogue=True)
        self.assert_declined(result, "no-declaration")

    def test_a_declared_list_is_checked_wherever_the_file_came_from(self):
        for from_catalogue in (True, False):
            with self.subTest(from_catalogue=from_catalogue):
                self.assert_declined(
                    self.preview(declaring([REFUSED]), from_catalogue=from_catalogue),
                    "category-refused-network-wide")
                self.assertEqual(
                    self.preview(declaring(["none"], trust="imported"),
                                 from_catalogue=from_catalogue)["status"], "preview")

    def test_a_missing_list_and_a_missing_declaration_are_both_said(self):
        result = self.preview(declaring(None, trust="imported"),
                              spec=self.folder / "nowhere.md")
        self.assert_declined(result, "refusal-list-unreadable", "no-declaration")


class PreviewContentTests(WithSpec):
    def test_have_and_need_is_the_advisors_answer(self):
        project, owned = declaring(["none"]), {"boards/placeholder-development-board": 1}
        result = self.preview(project, owned=owned)
        self.assertEqual(result["have_and_need"],
                         advisor.evaluate(project, owned, fixture_registry(), None))
        self.assertEqual(result["project"], "env-monitor-modules")
        self.assertEqual(result["schema_version"], 1)

    def test_to_buy_is_the_sourcing_exports_lines(self):
        project = declaring(["none"])
        registry = fixture_registry()
        export = advisor.sourcing_export([advisor.evaluate(project, {}, registry, None)],
                                         [project], registry, False, AS_OF, MAX_AGE)
        to_buy = self.preview(project)["to_buy"]
        self.assertEqual(to_buy["lines"], export["lines"])
        self.assertTrue(to_buy["lines"])
        self.assertEqual(to_buy["sourcing_level"], 0)
        self.assertEqual((to_buy["as_of"], to_buy["max_age_days"]), (AS_OF, MAX_AGE))
        self.assertNotIn("files", to_buy)
        hinted = [hint for line in to_buy["lines"] for hint in line["hints"]]
        self.assertTrue(hinted, "the fixture records one distributor hint")
        self.assertTrue(all(hint["checked_on"] and hint["freshness"] for hint in hinted))

    def test_the_dates_are_the_callers(self):
        project = declaring(["none"])
        with self.assertRaises(ValueError):
            plan_build.preview(project, {}, fixture_registry(), None, self.spec,
                               as_of="yesterday", max_age_days=MAX_AGE)
        with self.assertRaises(TypeError):
            plan_build.preview(project, {}, fixture_registry(), None, self.spec)

    def test_every_step_that_carries_a_hazard_is_shown_and_no_other(self):
        project = declaring(["none"])
        hazards = self.preview(project)["hazards"]
        self.assertEqual(hazards["status"], "recorded")
        self.assertEqual(hazards["level"], project["safety"]["level"])
        self.assertEqual(hazards["project"], project["safety"]["hazards"])
        carrying = [step for step in project["steps"] if step["hazards"]]
        self.assertTrue(carrying and len(carrying) < len(project["steps"]))
        self.assertEqual(hazards["steps"], [
            {"n": step["n"], "text": step["text"], "hazards": step["hazards"]}
            for step in carrying])

    def test_no_record_of_hazards_is_not_a_record_of_none(self):
        bare = declaring(["none"], safety=None, steps=None)
        for name, project, from_catalogue in (("no safety block, no steps", bare, False),
                                              ("version 0", version_0(), True)):
            with self.subTest(name):
                hazards = self.preview(project, from_catalogue=from_catalogue)["hazards"]
                self.assertEqual(hazards["status"], "not_recorded")
                self.assertIn("not a statement that the build has none", hazards["reason"])
                self.assertNotIn("steps", hazards)

    def test_a_recorded_level_of_none_is_shown_as_recorded(self):
        project = declaring(["none"], safety={"level": "none", "hazards": []})
        for step in project["steps"]:
            step["hazards"] = []
        self.assertEqual(self.preview(project)["hazards"],
                         {"status": "recorded", "level": "none", "project": [], "steps": []})

    def test_tools_and_skills_are_the_manifests(self):
        project = declaring(["none"])
        result = self.preview(project)
        self.assertEqual(result["tools"], {"status": "recorded", "items": project["tools"]})
        self.assertEqual(result["skills"], {"status": "recorded", "items": project["skills"]})
        unnamed = self.preview(declaring(["none"], tools=None, skills=None))
        self.assertEqual(unnamed["tools"]["status"], "none_named")
        self.assertEqual(unnamed["skills"]["status"], "none_named")
        old = self.preview(version_0(), from_catalogue=True)
        self.assertEqual(old["tools"]["status"], "not_recorded")
        self.assertEqual(old["skills"]["status"], "not_recorded")

    def test_print_time_and_filament_mass_are_not_recorded_and_not_guessed(self):
        printing = self.preview(declaring(["none"]))["print"]
        self.assertEqual([p["ref"] for p in printing["printed_parts"]], ["CASE"])
        self.assertEqual(printing["time"]["status"], "not_recorded")
        self.assertIn("ADR-0005", printing["time"]["reason"])
        self.assertEqual(printing["filament_mass_g"],
                         {"status": "not_recorded", "reason": advisor.MASS_BASIS})

        def numbers(value):
            if isinstance(value, dict):
                for inner in value.values():
                    yield from numbers(inner)
            elif isinstance(value, list):
                for inner in value:
                    yield from numbers(inner)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                yield value
        self.assertEqual(list(numbers(printing)), [], "no amount is stated for a print")

    def test_a_build_with_nothing_to_make_says_so(self):
        project = declaring(["none"], printed_parts=None)
        project["requires"] = [req for req in project["requires"] if "make" not in req]
        printing = self.preview(project)["print"]
        self.assertEqual(printing["printed_parts"], [])
        self.assertEqual(printing["time"]["status"], "nothing_to_make")
        self.assertEqual(printing["filament_mass_g"]["status"], "nothing_to_make")

    def test_nothing_is_written_and_no_connection_made(self):
        before = sorted(path.name for path in self.folder.iterdir())
        with writes_and_connections_refused():
            shown = self.preview(declaring(["none"]))
            declined = self.preview(declaring([REFUSED]))
            plan_build.render(shown), plan_build.render(declined)
        self.assertEqual((shown["status"], declined["status"]), ("preview", "declined"))
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), before)

    def test_the_manifest_is_not_changed(self):
        project = declaring(["none"])
        before = copy.deepcopy(project)
        self.preview(project)
        self.assertEqual(project, before)

    def test_the_same_inputs_give_the_same_preview(self):
        first = json.dumps(self.preview(declaring(["none"])), sort_keys=True)
        self.assertEqual(first, json.dumps(self.preview(declaring(["none"])), sort_keys=True))

    def test_the_text_says_what_the_data_says(self):
        text = plan_build.render(self.preview(declaring(["none"])))
        for expected in ("declares: none (by the manifest)", "sha256 ", "to buy:",
                         "print time: not_recorded", "filament mass: not_recorded",
                         "step 4: electrical (low)"):
            self.assertIn(expected, text)
        declined = plan_build.render(self.preview(declaring(["weapons.firearm"])))
        self.assertIn("DECLINED", declined)
        self.assertIn("'weapons.firearm'", declined)
        self.assertNotIn("to buy", declined)


SENSOR = "electronic/placeholder-climate-sensor-breakout"
BOARD = "boards/placeholder-development-board"


class WiringTests(WithSpec):
    """The preview's wiring block (ADR-0028)."""

    def with_pins(self, part_id, names):
        registry = fixture_registry()
        registry[part_id]["module"] = {"pins": [{"name": name} for name in names]}
        return registry

    def test_each_wire_is_shown_with_its_net_and_both_ends(self):
        wiring = self.preview(declaring(["none"]))["wiring"]
        self.assertEqual(wiring["status"], "recorded")
        shipped = fixture()["wiring"]
        self.assertEqual([(w["net"], w["from"]["end"], w["to"]["end"]) for w in wiring["wires"]],
                         [(w["net"], w["from"], w["to"]) for w in shipped])
        first = wiring["wires"][0]
        self.assertEqual(first["from"], {"end": "U1.3V3", "ref": "U1", "pin": "3V3",
                                         "part_id": "boards/placeholder-development-board",
                                         "checked": False, "counted": "unchecked"})
        self.assertEqual(first["to"]["part_id"], SENSOR)

    def test_an_end_is_checked_only_when_its_parts_record_lists_pins(self):
        result = plan_build.preview(declaring(["none"]), {},
                                    self.with_pins(SENSOR, ["VIN", "GND", "SDA", "SCL"]),
                                    None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE)
        wiring = result["wiring"]
        self.assertEqual(wiring["counts"], {"checked": 4, "unchecked": 12, "unlisted": 0})
        for wire in wiring["wires"]:
            for end in (wire["from"], wire["to"]):
                self.assertEqual(end["checked"], end["ref"] == "U2", end)
        self.assertEqual(self.preview(declaring(["none"]))["wiring"]["counts"],
                         {"checked": 0, "unchecked": 16, "unlisted": 0})

    def test_the_counts_are_the_validators(self):
        registry = self.with_pins(SENSOR, ["VIN", "GND", "SDA", "SCL"])
        path = self.write(json.dumps(declaring(["none"])), "env-monitor-modules.json")
        counts = {}
        pins = {pid: validate.pins_of(entry) for pid, entry in registry.items()}
        provides = {pid: frozenset(advisor.capabilities_of(entry))
                    for pid, entry in registry.items()}
        self.assertEqual(validate.check_project(path, set(registry),
                                                set().union(*provides.values()), provides,
                                                pins, counts), [])
        result = plan_build.preview(declaring(["none"]), {}, registry, None, self.spec,
                                    as_of=AS_OF, max_age_days=MAX_AGE)
        self.assertEqual(result["wiring"]["counts"], counts)

    def with_pads(self, names, complete):
        """The fixture's registry with the sensor's pins listed and a pad list on
        the board, in the shape OpenPartsCore ADR-0012 gives one."""
        registry = self.with_pins(SENSOR, ["VIN", "GND", "SDA", "SCL"])
        registry[BOARD]["pinout"] = {
            "source": "a test fixture", "complete": complete, "domains": [],
            "pins": [{"name": name, "functions": ["gpio"]} for name in names]}
        return registry

    def board_preview(self, names, complete):
        return plan_build.preview(declaring(["none"]), {}, self.with_pads(names, complete),
                                  None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE)

    def test_a_boards_complete_pad_list_checks_its_ends(self):
        wiring = self.board_preview(["3V3", "GND", "SDA", "SCL"], True)["wiring"]
        self.assertEqual(wiring["counts"], {"checked": 12, "unchecked": 4, "unlisted": 0})
        self.assertEqual(wiring["wires"][0]["from"],
                         {"end": "U1.3V3", "ref": "U1", "pin": "3V3", "part_id": BOARD,
                          "checked": True, "counted": "checked"})

    def test_an_end_a_partial_list_does_not_name_is_unlisted_and_not_checked(self):
        # The board's list names 3V3 and GND and says it leaves pads out
        # (ADR-0042): its SDA and SCL ends are the manifest's word alone.
        result = self.board_preview(["3V3", "GND"], False)
        wiring = result["wiring"]
        self.assertEqual(wiring["counts"], {"checked": 8, "unchecked": 4, "unlisted": 4})
        for wire in wiring["wires"]:
            for end in (wire["from"], wire["to"]):
                expected = ("unchecked" if end["ref"] == "U3" else
                            "unlisted" if end["end"] in ("U1.SDA", "U1.SCL") else "checked")
                self.assertEqual(end["counted"], expected, end)
                self.assertEqual(end["checked"], expected == "checked", end)
        # A wire is solid only when both its ends are checked (ADR-0030).
        solid = [line for line in wiring["diagram"].split("\n") if " ---|" in line]
        self.assertEqual(solid, ['  ref_U1 ---|"3V3: 3V3 to VIN"| ref_U2',
                                 '  ref_U1 ---|"GND: GND to GND"| ref_U2'])
        text = plan_build.render(result)
        self.assertIn("wiring: 8 wires; 8 ends checked against a pin list, 4 unchecked, "
                      "4 not named by a list that leaves pins out", text)
        self.assertIn("    no pin list for: U3 (electronic/placeholder-display)\n", text)
        self.assertIn(f"    not named by a list that leaves pins out: U1.SCL ({BOARD}), "
                      f"U1.SDA ({BOARD})\n", text)

    def test_a_board_with_pads_is_read_for_voltage_and_states_none_here(self):
        # The board's list is read (ADR-0043), so the board is no longer among
        # a net's unread refs. These pads name no domain, so each of the
        # board's ends is not stated and none carries a range or a figure.
        voltage = self.board_preview(["3V3", "GND", "SDA", "SCL"], True)["voltage"]
        for net in voltage["nets"]:
            self.assertEqual(net["unread"], ["U3"], net)
            self.assertIn(f"U1.{net['net']}", net["not_stated"], net)
            self.assertEqual((net["pins"], net["pads"], net["flag"]), ([], [], None), net)

    def test_a_name_a_partial_list_refuses_is_counted_as_the_validator_counts_it(self):
        # "sda" against a list that names "SDA" and leaves pads out is refused
        # by the validator (ADR-0042) and counted as checked, as a refused
        # module pin is; wiring_of counts with the same function.
        registry = self.with_pads(["3V3", "GND", "SDA"], False)
        names = validate.pins_of(registry[BOARD])
        self.assertEqual([validate.wire_end_count(pin, names) for pin in ("SDA", "sda", "SCL")],
                         ["checked", "checked", "unlisted"])
        project = declaring(["none"])
        ends = [(index, side) for index, wire in enumerate(project["wiring"])
                for side in ("from", "to") if wire[side] == "U1.SDA"]
        self.assertTrue(ends)
        index, side = ends[0]
        project["wiring"][index][side] = "U1.sda"
        wiring = plan_build.wiring_of(project, registry)
        self.assertEqual(wiring["wires"][index][side]["counted"], "checked")

    def test_the_counts_are_the_validators_with_a_partial_pad_list(self):
        registry = self.with_pads(["3V3", "SDA"], False)
        path = self.write(json.dumps(declaring(["none"])), "env-monitor-modules.json")
        counts = {}
        pins = {pid: names for pid, entry in registry.items()
                if (names := validate.pins_of(entry)) is not None}
        provides = {pid: frozenset(advisor.capabilities_of(entry))
                    for pid, entry in registry.items()}
        self.assertEqual(validate.check_project(path, set(registry),
                                                set().union(*provides.values()), provides,
                                                pins, counts), [])
        result = plan_build.preview(declaring(["none"]), {}, registry, None, self.spec,
                                    as_of=AS_OF, max_age_days=MAX_AGE)
        self.assertEqual(result["wiring"]["counts"], counts)
        self.assertEqual(counts, {"checked": 8, "unchecked": 4, "unlisted": 4})

    def test_a_null_wiring_names_none_and_a_version_0_manifest_records_none(self):
        self.assertEqual(self.preview(declaring(["none"], wiring=None))["wiring"],
                         {"status": "none_named", "reason": "the manifest's wiring is null"})
        not_recorded = self.preview(version_0(), from_catalogue=True)["wiring"]
        self.assertEqual(not_recorded["status"], "not_recorded")
        self.assertNotIn("diagram", not_recorded)

    def test_the_text_gives_the_counts_the_unlisted_parts_and_every_wire(self):
        text = plan_build.render(self.preview(declaring(["none"])))
        self.assertIn("wiring: 8 wires; 0 ends checked against a pin list, 16 unchecked", text)
        self.assertIn("no pin list for: U1 (boards/placeholder-development-board), "
                      f"U2 ({SENSOR}), U3 (electronic/placeholder-display)", text)
        self.assertIn("    SDA: U1.SDA -> U2.SDA", text)
        self.assertIn("wiring: none_named: the manifest's wiring is null",
                      plan_build.render(self.preview(declaring(["none"], wiring=None))))

    def test_the_diagram_draws_each_part_once_and_each_wire_with_its_net_and_pins(self):
        # ADR-0030: Mermaid text, one box per ref in first-named order, one line per wire.
        wiring = self.preview(declaring(["none"]))["wiring"]
        lines = wiring["diagram"].split("\n")
        self.assertEqual(lines[0], "flowchart LR")
        self.assertEqual([line for line in lines if line.endswith('"]')],
                         ['  ref_U1["U1: boards/placeholder-development-board"]',
                          f'  ref_U2["U2: {SENSOR}"]',
                          '  ref_U3["U3: electronic/placeholder-display"]'])
        drawn = [line for line in lines if "|" in line]
        self.assertEqual(len(drawn), len(wiring["wires"]))
        self.assertIn('  ref_U1 -.-|"SDA: SDA to SDA"| ref_U2', drawn)

    def test_a_wire_is_drawn_solid_only_when_both_its_ends_are_checked(self):
        registry = self.with_pins(SENSOR, ["VIN", "GND", "SDA", "SCL"])
        registry["boards/placeholder-development-board"]["module"] = {
            "pins": [{"name": name} for name in ("3V3", "GND", "SDA", "SCL")]}
        result = plan_build.preview(declaring(["none"]), {}, registry, None, self.spec,
                                    as_of=AS_OF, max_age_days=MAX_AGE)
        for line in result["wiring"]["diagram"].split("\n"):
            if "|" in line:
                self.assertIn(" ---|" if line.endswith("ref_U2") else " -.-|", line)

        def end(ref, pin, checked):
            return {"end": f"{ref}.{pin}", "ref": ref, "pin": pin,
                    "part_id": "electronic/x", "checked": checked}

        for first, second, link in ((True, True, "---"), (True, False, "-.-"),
                                    (False, True, "-.-"), (False, False, "-.-")):
            with self.subTest(first=first, second=second):
                diagram = plan_build.diagram_of(
                    [{"net": "N", "from": end("A", "1", first), "to": end("end", "2", second)}])
                self.assertEqual(diagram.split("\n")[-1], f'  ref_A {link}|"N: 1 to 2"| ref_end')

    def test_boxes_come_in_the_order_the_wires_first_name_them(self):
        def end(ref):
            return {"end": f"{ref}.P", "ref": ref, "pin": "P",
                    "part_id": f"electronic/{ref.lower()}", "checked": False}

        diagram = plan_build.diagram_of([{"net": "N1", "from": end("Z"), "to": end("M")},
                                         {"net": "N2", "from": end("A"), "to": end("Z")}])
        self.assertEqual([line for line in diagram.split("\n") if line.endswith('"]')],
                         ['  ref_Z["Z: electronic/z"]', '  ref_M["M: electronic/m"]',
                          '  ref_A["A: electronic/a"]'])

    def test_any_ref_pin_and_net_the_patterns_allow_is_quoted_or_prefixed(self):
        patterns = validate.V1_PATTERNS
        for kind, value in (("ref", "graph"), ("ref", "A_b"), ("net", "A.B+-1"),
                            ("endpoint", "graph.+5V"), ("endpoint", "A_b.SDA-1"),
                            ("part_id", "electronic/x-1.2_b")):
            self.assertTrue(re.fullmatch(patterns[kind], value), (kind, value))
        wire = {"net": "A.B+-1",
                "from": {"end": "graph.+5V", "ref": "graph", "pin": "+5V",
                         "part_id": "electronic/x-1.2_b", "checked": True},
                "to": {"end": "A_b.SDA-1", "ref": "A_b", "pin": "SDA-1",
                       "part_id": "electronic/x-1.2_b", "checked": True}}
        self.assertEqual(plan_build.diagram_of([wire]).split("\n")[2:], [
            '  ref_graph["graph: electronic/x-1.2_b"]',
            '  ref_A_b["A_b: electronic/x-1.2_b"]',
            '  ref_graph ---|"A.B+-1: +5V to SDA-1"| ref_A_b'])

    def test_no_wires_draw_no_parts(self):
        wiring = self.preview(declaring(["none"], wiring=[]))["wiring"]
        self.assertEqual(wiring["diagram"].split("\n"), [
            "flowchart LR",
            "  %% solid: both ends checked against a pin list; dotted: one or both not"])

    def test_the_text_ends_with_the_diagram(self):
        text = plan_build.render(self.preview(declaring(["none"])))
        self.assertIn("    SCL: U1.SCL -> U3.SCL\n    diagram (Mermaid):\n      flowchart LR\n",
                      text)
        self.assertTrue(text.endswith("\n        ref_U1 -.-|\"SCL: SCL to SCL\"| ref_U3"), text)


class PreviewFileTests(WithSpec):
    """The file path: the validator runs first."""

    def run_file(self, path, **kwargs):
        registry = fixture_registry()
        registry["boards/placeholder-development-board"] = part(
            "boards/placeholder-development-board", ["gpio"])
        return plan_build.preview_file(path, {}, registry, None, self.spec,
                                       as_of=AS_OF, max_age_days=MAX_AGE, **kwargs)

    def manifest(self, project: dict) -> Path:
        path = self.folder / f"{project['id']}.json"
        path.write_text(json.dumps(project), encoding="utf-8")
        return path

    def simple(self, **changes) -> dict:
        return dict(version_0(), **changes)

    def test_a_valid_file_with_a_declaration_is_previewed(self):
        result = self.run_file(self.manifest(self.simple(policy_categories=["none"])))
        self.assertEqual(result["status"], "preview", result)
        self.assertEqual(result["schema_version"], 0)

    def test_a_file_from_elsewhere_with_no_declaration_is_declined(self):
        result = self.run_file(self.manifest(self.simple()))
        self.assert_declined(result, "no-declaration")

    def test_a_manifest_the_validator_refuses_is_declined_with_its_errors(self):
        cases = {
            "not JSON": "{",
            "none beside a category": json.dumps(
                self.simple(policy_categories=["none", REFUSED])),
            "an empty list": json.dumps(self.simple(policy_categories=[])),
            "an unknown part": json.dumps(
                self.simple(requires=[{"part_id": "boards/no-such-board", "qty": 1}])),
        }
        for name, text in cases.items():
            with self.subTest(name):
                path = self.folder / "cut-down.json"
                path.write_text(text, encoding="utf-8")
                result = self.run_file(path)
                self.assert_declined(result, "manifest-invalid")
                self.assertTrue(result["declined"][0]["errors"])
                self.assertEqual(result["refusal"]["list"]["categories_listed"], len(ROWS))

    def test_an_invalid_manifest_and_a_missing_list_are_both_said(self):
        path = self.folder / "cut-down.json"
        path.write_text("{", encoding="utf-8")
        registry = fixture_registry()
        result = plan_build.preview_file(path, {}, registry, None, self.folder / "nowhere.md",
                                         as_of=AS_OF, max_age_days=MAX_AGE)
        self.assert_declined(result, "refusal-list-unreadable", "manifest-invalid")


def when_sibling_missing(environ) -> str:
    """What a test that reads OpenPartsCore or ProjectBINGO does when that
    repository is not checked out beside this one: "skip" or "fail".

    On a person's machine it skips. On a CI runner (GitHub Actions sets CI) it
    fails, as tests/test_catalogue_agreement.py does: a skip there would report
    the shipped projects as previewed when none was read."""
    return "fail" if environ.get("CI") else "skip"


class SiblingsTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        missing = [str(path) for path, there in (
            (advisor.DEFAULT_PARTS / "data", HAVE_REAL_REGISTRY),
            (plan_build.DEFAULT_SPEC, HAVE_REAL_SPEC)) if not there]
        if missing:
            message = "not checked out beside this repository: " + ", ".join(missing)
            if when_sibling_missing(os.environ) == "fail":
                raise AssertionError(message)
            raise unittest.SkipTest(message)
        cls.registry = advisor.load_registry(advisor.DEFAULT_PARTS)
        cls.spec = plan_build.DEFAULT_SPEC
        cls.listed = plan_build.read_refusal_list(cls.spec)

    def preview(self, project, from_catalogue=False):
        return plan_build.preview(project, {}, fixture_registry(), None, self.spec,
                                  as_of=AS_OF, max_age_days=MAX_AGE,
                                  from_catalogue=from_catalogue)


class MissingSiblingTests(unittest.TestCase):
    def test_a_missing_sibling_skips_on_a_desk_and_fails_on_ci(self):
        self.assertEqual(when_sibling_missing({}), "skip")
        self.assertEqual(when_sibling_missing({"CI": ""}), "skip")
        self.assertEqual(when_sibling_missing({"CI": "true"}), "fail")


class ProjectBingosListTests(SiblingsTestCase):
    """The list as ProjectBINGO ships it. Every id here is read from the file."""

    def test_the_list_is_in_the_form_expected(self):
        categories = self.listed["categories"]
        self.assertTrue(categories)
        self.assertRegex(self.listed["sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(any(row["refused_network_wide"] for row in categories.values()))
        self.assertNotIn("none", categories)

    def test_the_hash_is_the_committed_files(self):
        committed = self.spec.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(self.listed["sha256"], hashlib.sha256(committed).hexdigest())

    def test_every_category_it_refuses_network_wide_is_declined(self):
        for category, row in self.listed["categories"].items():
            if row["refused_network_wide"]:
                with self.subTest(category):
                    result = self.preview(declaring([category]))
                    self.assertEqual(codes(result), ["category-refused-network-wide"])

    def test_a_misspelling_of_any_of_its_ids_is_declined(self):
        # T17, against the real list. `weapons.firearm` is the plan's example;
        # the rest are every listed id with its last letter dropped.
        misspelt = {"weapons.firearm"} | {cid[:-1] for cid in self.listed["categories"]}
        misspelt -= set(self.listed["categories"])
        self.assertGreater(len(misspelt), 1)
        for category in sorted(misspelt):
            with self.subTest(category):
                result = self.preview(declaring([category]))
                self.assertEqual(codes(result), ["category-not-on-list"])

    def test_none_is_accepted(self):
        self.assertEqual(self.preview(declaring(["none"]))["status"], "preview")


class ShippedProjectsTests(SiblingsTestCase):
    """Every project in data/projects gets a preview or a stated decline."""

    def test_each_shipped_project_gets_a_preview_or_a_stated_decline(self):
        paths = sorted(plan_build.CATALOGUE.glob("*.json"))
        self.assertTrue(paths)
        owned = advisor.load_inventory(advisor.DEFAULT_INVENTORY, self.registry)
        for path in paths:
            with self.subTest(path.stem):
                result = plan_build.preview_file(
                    path, owned, self.registry, None, self.spec,
                    as_of=AS_OF, max_age_days=MAX_AGE, from_catalogue=True)
                self.assertEqual(result["project"], path.stem)
                self.assertEqual(result["refusal"]["list"]["sha256"], self.listed["sha256"])
                if result["status"] == "declined":
                    self.assertTrue(result["declined"])
                    self.assertTrue(all(d["reason"].strip() for d in result["declined"]))
                    continue
                self.assertEqual(result["status"], "preview")
                self.assertTrue(result["refusal"]["declared"])
                for key in BUILD_KEYS:
                    self.assertIn(key, result)
                for block in (result["print"]["time"], result["print"]["filament_mass_g"]):
                    self.assertIn(block["status"], ("not_recorded", "nothing_to_make"))
                json.dumps(result)

    def test_with_the_list_missing_each_shipped_project_is_declined(self):
        for path in sorted(plan_build.CATALOGUE.glob("*.json")):
            with self.subTest(path.stem):
                result = plan_build.preview_file(
                    path, {}, self.registry, None, ROOT / "no-such-folder" / "list.md",
                    as_of=AS_OF, max_age_days=MAX_AGE, from_catalogue=True)
                self.assertEqual(codes(result), ["refusal-list-unreadable"])

    def test_a_wire_to_a_pin_the_part_does_not_list_is_declined(self):
        # The preview checks pins as the validator does (ADR-0023): U2 is the
        # BME280 breakout, whose record lists VIN, 3Vo, GND, SCK, SDO, SDI, CS.
        document = json.loads(
            (plan_build.CATALOGUE / "env-monitor-modules.json").read_text(encoding="utf-8"))
        wire = next(w for w in document["wiring"] if w["to"] == "U2.VIN")
        wire["to"] = "U2.VCC"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "env-monitor-modules.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            result = plan_build.preview_file(
                path, {}, self.registry, None, self.spec,
                as_of=AS_OF, max_age_days=MAX_AGE)
        self.assertEqual(codes(result), ["manifest-invalid"])
        self.assertTrue(any('has no pin "VCC"' in error
                            for error in result["declined"][0]["errors"]), result)

    def test_a_shipped_file_given_as_a_file_is_not_the_catalogues(self):
        undeclared = [path for path in sorted(plan_build.CATALOGUE.glob("*.json"))
                      if json.loads(path.read_text(encoding="utf-8")).get(
                          "policy_categories") is None]
        self.assertTrue(undeclared)
        result = plan_build.preview_file(
            undeclared[0], {}, self.registry, None, self.spec,
            as_of=AS_OF, max_age_days=MAX_AGE, from_catalogue=False)
        self.assertEqual(codes(result), ["no-declaration"])


class CommandLineTests(SiblingsTestCase):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["plan_build.py", *argv]), \
                mock.patch.dict(os.environ), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for name in ("OBC_STORE", "OBC_INVENTORY", "OBC_MACHINES"):
                os.environ.pop(name, None)
            code = plan_build.main()
        return code, out.getvalue(), err.getvalue()

    def a_project(self) -> str:
        return sorted(plan_build.CATALOGUE.glob("*.json"))[0].stem

    def test_a_catalogue_project_by_id(self):
        code, out, err = self.run_main(self.a_project(), "--as-of", AS_OF,
                                       "--max-age-days", str(MAX_AGE), "--json")
        result = json.loads(out)
        self.assertEqual((code, result["status"]), (0, "preview"))
        self.assertEqual(result["refusal"]["declared_by"], "catalogue")
        self.assertIn("example data", err)

    def test_a_declined_preview_exits_1(self):
        code, out, _ = self.run_main(self.a_project(), "--as-of", AS_OF, "--max-age-days",
                                     str(MAX_AGE), "--spec", str(ROOT / "no-such-list.md"))
        self.assertEqual(code, 1)
        self.assertIn("DECLINED", out)
        self.assertIn("no-such-list.md", out)

    def test_a_file_from_the_catalogue_folder_given_by_path_is_declined(self):
        path = plan_build.CATALOGUE / f"{self.a_project()}.json"
        code, out, _ = self.run_main("--manifest", str(path), "--as-of", AS_OF,
                                     "--max-age-days", str(MAX_AGE), "--json")
        self.assertEqual((code, codes(json.loads(out))), (1, ["no-declaration"]))

    def test_what_is_not_a_request_exits_2(self):
        dated = ("--as-of", AS_OF, "--max-age-days", str(MAX_AGE))
        for name, argv in {
            "neither an id nor a file": dated,
            "both": (self.a_project(), "--manifest", "x.json", *dated),
            "an unknown id": ("no-such-project", *dated),
            "a path as an id": ("../projects/" + self.a_project(), *dated),
            "a file that is not there": ("--manifest", str(ROOT / "no-such-file.json"), *dated),
            "a date that is not one": (self.a_project(), "--as-of", "today",
                                       "--max-age-days", "90"),
        }.items():
            with self.subTest(name):
                code, out, err = self.run_main(*argv)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertTrue(err.strip())


def call_tool(server, project_id, *, spec_env=None, as_of=AS_OF, max_age_days=MAX_AGE,
              swap=None, **env):
    """obc_mcp's `plan_build`, called as the function it is: the store's
    variables and OBC_REFUSAL_SPEC unset, then `env` and `spec_env` set.
    With swap None the tool's own default is used."""
    swapping = {} if swap is None else {"swap": swap}
    with environment(**env):
        os.environ.pop(server.SPEC_ENV, None)
        if spec_env is not None:
            os.environ[server.SPEC_ENV] = str(spec_env)
        return server.plan_build(project_id, as_of=as_of, max_age_days=max_age_days,
                                 **swapping)


class McpToolTests(WithSpec):
    """obc_mcp's `plan_build` over a catalogue, a registry, an inventory and a
    list written for the test. The list is found as the tool finds it: the
    sibling default, or the file OBC_REFUSAL_SPEC names."""

    @classmethod
    def setUpClass(cls):
        cls.server = load_server()

    def setUp(self):
        super().setUp()
        self.board = part("boards/placeholder-development-board", ["gpio"])
        self.shipped = {
            "cut-down": version_0(),
            "refused-thing": dict(version_0(), id="refused-thing",
                                  policy_categories=[REFUSED]),
        }
        catalogue = self.folder / "projects"
        catalogue.mkdir()
        for project_id, project in self.shipped.items():
            (catalogue / f"{project_id}.json").write_text(json.dumps(project), encoding="utf-8")
        data = self.folder / "parts" / "data"
        data.mkdir(parents=True)
        (data / "board.json").write_text(json.dumps(self.board), encoding="utf-8")
        self.inventory = self.folder / "inventory.json"
        self.inventory.write_text(json.dumps(
            {"schema_version": 0, "items": [{"part_id": self.board["id"], "qty": 1}]}),
            encoding="utf-8")
        self.env = {"OPC_DIR": self.folder / "parts", "OBC_INVENTORY": self.inventory,
                    "OBC_MACHINES": self.folder / "no-machines.json"}
        for name, value in (("CATALOGUE", catalogue), ("DEFAULT_SPEC", self.spec)):
            patcher = mock.patch.object(plan_build, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, project_id="cut-down", **kwargs):
        return call_tool(self.server, project_id, **self.env, **kwargs)

    def scripts_preview(self, project_id, spec=None):
        """What plan_build.preview() gives for a project of the catalogue."""
        registry = {self.board["id"]: self.board}
        owned = advisor.load_inventory(self.inventory, registry)
        return plan_build.preview(self.shipped[project_id], owned, registry, None,
                                  self.spec if spec is None else spec, as_of=AS_OF,
                                  max_age_days=MAX_AGE, from_catalogue=True)

    def files(self) -> dict:
        return {path.relative_to(self.folder).as_posix(): path.read_bytes()
                for path in sorted(self.folder.rglob("*")) if path.is_file()}

    def test_the_answer_is_the_scripts_preview_and_says_what_it_read(self):
        result = self.call("cut-down")
        with environment(**self.env):
            read = store.describe(store.resolve("inventory"), store.resolve("machines"))
        self.assertEqual(result.pop("data_source"), read)
        self.assertFalse(read["example_data"])
        self.assertEqual(result, self.scripts_preview("cut-down"))
        self.assertEqual(result["status"], "preview")
        self.assertEqual(result["refusal"]["declared_by"], "catalogue")
        self.assertEqual(result["refusal"]["list"]["path"], str(self.spec))
        json.dumps(result)

    def test_a_declined_project_comes_back_as_the_scripts_decline(self):
        result = self.call("refused-thing")
        self.assert_declined(result, "category-refused-network-wide")
        self.assertEqual(result, self.scripts_preview("refused-thing"))
        self.assertNotIn("data_source", result, "a decline was not judged against a store")

    def test_with_the_list_missing_or_unreadable_every_project_is_declined(self):
        cases = {
            "no file": lambda: self.spec.unlink(),
            "a file with no table": lambda: self.write("# No table here\n"),
            "a table with no rows": lambda: self.write(spec_text(table(rows=()))),
        }
        for name, spoil in cases.items():
            spoil()
            for project_id in self.shipped:
                with self.subTest(name, project=project_id):
                    result = self.call(project_id)
                    self.assert_declined(result, "refusal-list-unreadable")
                    self.assertIsNone(result["refusal"]["list"])
                    self.assertNotIn("data_source", result)

    def test_the_list_is_read_on_every_call(self):
        first = self.call("refused-thing")
        self.assert_declined(first, "category-refused-network-wide")
        self.write(spec_text(table(rows=ROWS[1:])))
        second = self.call("refused-thing")
        self.assert_declined(second, "category-not-on-list")
        self.assertNotEqual(first["refusal"]["list"]["sha256"],
                            second["refusal"]["list"]["sha256"])

    def test_the_variable_names_the_list_and_nothing_else_is_tried(self):
        other = self.write(spec_text(table(rows=ROWS[1:])), name="other.md")
        named = self.call("refused-thing", spec_env=other)
        self.assert_declined(named, "category-not-on-list")
        self.assertEqual(named["refusal"]["list"]["path"], str(other))
        self.assertEqual(named, self.scripts_preview("refused-thing", spec=other))
        # The default list is there and readable; a variable that is set is
        # still the only place looked.
        for name, value in {"a file that is not there": self.folder / "nowhere.md",
                            "a folder": self.folder, "an empty value": ""}.items():
            with self.subTest(name):
                self.assertEqual(self.call("cut-down")["status"], "preview")
                self.assert_declined(self.call("cut-down", spec_env=value),
                                     "refusal-list-unreadable")

    def test_an_unknown_project_id_is_refused_by_name(self):
        elsewhere = self.folder / "elsewhere.json"
        elsewhere.write_text(json.dumps(dict(version_0(), id="elsewhere")), encoding="utf-8")
        for name, project_id in {
            "not in the catalogue": "no-such-project",
            "a path into the catalogue": "../projects/cut-down",
            "a file beside the catalogue": "../elsewhere",
            "a full path": str(self.folder / "projects" / "cut-down"),
            "a file name": "cut-down.json",
            "another case": "Cut-Down",
            "nothing": "",
        }.items():
            with self.subTest(name):
                with self.assertRaises(self.server.ToolError) as caught:
                    self.call(project_id)
                message = str(caught.exception)
                self.assertIn(repr(project_id), message)
                self.assertIn("cut-down, refused-thing", message)

    def test_as_of_and_max_age_days_are_required_and_nothing_else_is_taken(self):
        parameters = inspect.signature(self.server.plan_build).parameters
        # Exactly these four: no argument names a list or a file. The swap
        # (ADR-0026) is optional, and empty means none.
        self.assertEqual(list(parameters), ["project_id", "as_of", "max_age_days", "swap"])
        for name in ("project_id", "as_of", "max_age_days"):
            self.assertIs(parameters[name].default, inspect.Parameter.empty, name)
        self.assertEqual(parameters["swap"].default, "")
        with environment(**self.env):
            for name, kwargs in {"no as_of": {"max_age_days": MAX_AGE},
                                 "no max_age_days": {"as_of": AS_OF}, "neither": {}}.items():
                with self.subTest(name), self.assertRaises(TypeError):
                    self.server.plan_build("cut-down", **kwargs)

    def test_an_empty_or_null_swap_is_no_swap(self):
        unswapped = self.call("cut-down")
        with environment(**self.env):
            null = self.server.plan_build("cut-down", AS_OF, MAX_AGE, None)
        for name, result in {"empty": self.call("cut-down", swap=""), "null": null}.items():
            with self.subTest(name):
                self.assertEqual(result, unswapped)
                self.assertNotIn("swap", result)

    def test_a_swap_that_is_not_ref_equals_alternate_is_an_error_not_a_decline(self):
        for name, swap in {"no equals sign": "U2", "no ref": "=electronic/x",
                           "no alternate": "U2=", "two equals signs": "U2=a=b",
                           "a space": " ", "not ascii": "U2\u0131"}.items():
            with self.subTest(name), self.assertRaises(self.server.ToolError) as caught:
                self.call("cut-down", swap=swap)
            self.assertIn("REF=ALTERNATE", str(caught.exception))
            self.assertTrue(str(caught.exception).isascii(), caught.exception)

    def test_a_malformed_swap_is_refused_before_the_store_or_the_parts_are_read(self):
        refuse = AssertionError("read after a swap that cannot be read")
        with mock.patch.object(self.server.advisor, "load_registry", side_effect=refuse), \
                mock.patch.object(self.server.advisor, "read_inventory", side_effect=refuse), \
                self.assertRaises(self.server.ToolError) as caught:
            self.call("cut-down", swap="U2")
        self.assertIn("REF=ALTERNATE", str(caught.exception))

    def test_a_swap_is_checked_against_the_parts_opc_dir_names(self):
        # The registry the preview is judged against is loaded from OPC_DIR,
        # so the swap must be checked against the same folder (ADR-0027).
        with mock.patch.object(plan_build, "preview_swapped",
                               wraps=plan_build.preview_swapped) as seen:
            result = self.call("cut-down", swap="U1=electronic/x")
        self.assertEqual(seen.call_count, 1)
        self.assertEqual(seen.call_args.args[:4],
                         ("cut-down", "U1", "electronic/x", self.folder / "parts"))
        self.assertEqual(result["swap"]["ref"], "U1")

    def test_an_unknown_project_id_with_a_swap_is_refused_by_name(self):
        with self.assertRaises(self.server.ToolError) as caught:
            self.call("no-such-project", swap="U2=electronic/x")
        self.assertIn("'no-such-project'", str(caught.exception))

    def test_a_date_that_is_not_one_is_an_error_not_a_preview(self):
        for name, kwargs in {"a word": {"as_of": "yesterday"},
                             "an age below nothing": {"max_age_days": -1}}.items():
            with self.subTest(name), self.assertRaises(self.server.ToolError):
                self.call("cut-down", **kwargs)

    def test_nothing_is_written_and_no_connection_made(self):
        before = self.files()
        with writes_and_connections_refused():
            shown = self.call("cut-down")
            declined = self.call("refused-thing")
            unreadable = self.call("cut-down", spec_env=self.folder / "nowhere.md")
        self.assertEqual(shown["status"], "preview")
        self.assert_declined(declined, "category-refused-network-wide")
        self.assert_declined(unreadable, "refusal-list-unreadable")
        self.assertEqual(self.files(), before)


class McpToolShippedProjectsTests(SiblingsTestCase):
    """The tool over data/projects, the real registry and ProjectBINGO's list."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = load_server()

    def test_each_shipped_project_gets_the_scripts_answer(self):
        owned = advisor.load_inventory(store.EXAMPLE["inventory"], self.registry)
        machines = machines_lib.load_machines(store.EXAMPLE["machines"])
        paths = sorted(plan_build.CATALOGUE.glob("*.json"))
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(path.stem):
                result = call_tool(self.server, path.stem, OPC_DIR=advisor.DEFAULT_PARTS)
                read = result.pop("data_source", None)
                self.assertEqual(result, plan_build.preview_file(
                    path, owned, self.registry, machines, self.spec,
                    as_of=AS_OF, max_age_days=MAX_AGE, from_catalogue=True))
                self.assertEqual(result["refusal"]["list"]["sha256"], self.listed["sha256"])
                self.assertEqual(read is not None, result["status"] == "preview")
                if read is not None:
                    self.assertTrue(read["example_data"])
                if result.get("wiring", {}).get("status") == "recorded":
                    self.assertTrue(result["wiring"]["diagram"].startswith("flowchart LR\n"))

    def test_the_tool_draws_a_swapped_preview_from_the_swapped_wiring(self):
        result = call_tool(self.server, "env-monitor-modules", OPC_DIR=advisor.DEFAULT_PARTS,
                           swap="U2=electronic/sparkfun-15440-bme280-qwiic")
        diagram = result["wiring"]["diagram"]
        self.assertIn('  ref_U2["U2: electronic/sparkfun-15440-bme280-qwiic"]', diagram)
        self.assertIn('  ref_U1 -.-|"SDA1: SDA1 to SDA"| ref_U2', diagram)

    def test_with_the_list_missing_each_shipped_project_is_declined(self):
        for path in sorted(plan_build.CATALOGUE.glob("*.json")):
            with self.subTest(path.stem):
                result = call_tool(self.server, path.stem, OPC_DIR=advisor.DEFAULT_PARTS,
                                   spec_env=ROOT / "no-such-folder" / "list.md")
                self.assertEqual(codes(result), ["refusal-list-unreadable"])
                self.assertNotIn("data_source", result)


if __name__ == "__main__":
    unittest.main()
