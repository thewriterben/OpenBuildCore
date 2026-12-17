#!/usr/bin/env python3
"""Tests for plan-build (ADR-0014): the build preview and its refusal check.

What is pinned here is what the preview may never do: go ahead without reading
the refusal list, read an id the list does not hold as permitted, read a
missing declaration as `none` for a project that is not the catalogue's, state
a print time or a filament mass nobody measured, or write a file.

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

import advisor  # noqa: E402
import plan_build  # noqa: E402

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


BUILD_KEYS = ("have_and_need", "to_buy", "tools", "skills", "print", "hazards")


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
        # records what is done until Benji decides: the preview goes ahead and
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

        before = sorted(path.name for path in self.folder.iterdir())
        with mock.patch.object(builtins, "open", read_only), \
                mock.patch.object(io, "open", read_only), \
                mock.patch.object(os, "open", read_only_os), \
                mock.patch("os.mkdir", side_effect=refuse), \
                mock.patch("os.replace", side_effect=refuse), \
                mock.patch("os.remove", side_effect=refuse), \
                mock.patch("socket.socket", side_effect=refuse):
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
            "a date that is not one": (self.a_project(), "--as-of", "today",
                                       "--max-age-days", "90"),
        }.items():
            with self.subTest(name):
                code, out, err = self.run_main(*argv)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertTrue(err.strip())


if __name__ == "__main__":
    unittest.main()
