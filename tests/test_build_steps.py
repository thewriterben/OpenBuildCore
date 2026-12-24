"""Tests for build_steps: a project's assembly steps, in order (ADR-0040).

The fixture manifest has a step of each kind: one that names no part, one with
a picture, one with a meter reading and a hazard, one with a printed part. Its
parts get a registry written for the test, so most of these need no sibling
checkout. A swap is mapped from OpenPartsCore's own records, so those tests run
as test_plan_build's sibling tests do: skipped on a person's machine without
the siblings, failed on CI.
"""
from __future__ import annotations

import contextlib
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
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]

import advisor  # noqa: E402
import build_steps  # noqa: E402
import plan_build  # noqa: E402
from test_plan_build import (  # noqa: E402
    AS_OF, MAX_AGE, OPT_IN, REFUSED, SiblingsTestCase, WithSpec, codes, declaring, fixture,
    fixture_registry, spec_text, version_0, writes_and_connections_refused)
from test_store import environment, load_server  # noqa: E402

PROJECT = "env-monitor-modules"
ADAFRUIT = "electronic/adafruit-2652-bme280-stemma-qt"
SPARKFUN = "electronic/sparkfun-15440-bme280-qwiic"
# What an answered result has and a declined one does not.
ANSWERED_KEYS = ("manifest_sha256", "manifest_hash_basis", "record_project", "tools",
                 "hazards", "steps")
# What Oh-Ben-Claw's build record takes as a project (name/version) and as a
# step (its crates/obc-build-record/src/schema.rs).
RECORD_PROJECT = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}/[A-Za-z0-9][A-Za-z0-9._+-]{0,31}")
RECORD_STEP = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


def run_main(*argv) -> tuple:
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", ["build_steps.py", *map(str, argv)]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = build_steps.main()
    return code, out.getvalue(), err.getvalue()


class WithCatalogue(WithSpec):
    """The fixture in a catalogue of its own, with a registry that has a record
    for each of its parts, each under a name its id does not give away."""

    def setUp(self):
        super().setUp()
        self.registry = {part_id: dict(entry, name=f"The part {number}") for number, (part_id, entry)
                         in enumerate(fixture_registry().items(), 1)}
        self.parts = self.folder / "parts"
        (self.parts / "data").mkdir(parents=True)
        for number, entry in enumerate(self.registry.values()):
            (self.parts / "data" / f"{number}.json").write_text(json.dumps(entry),
                                                                encoding="utf-8")
        self.catalogue = self.folder / "projects"
        self.catalogue.mkdir()
        patcher = mock.patch.object(plan_build, "CATALOGUE", self.catalogue)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = self.put(fixture())

    def put(self, project: dict) -> Path:
        path = self.catalogue / f"{project['id']}.json"
        path.write_text(json.dumps(project), encoding="utf-8")
        return path

    def answer(self, path=None, spec=None, from_catalogue=True) -> dict:
        return build_steps.build_steps(path or self.path, self.parts, spec or self.spec,
                                       from_catalogue=from_catalogue)

    def steps(self, project=None) -> list:
        return self.answer(self.put(project) if project else None)["steps"]["items"]

    def assert_no_steps(self, result, *expected_codes):
        self.assertEqual((result["status"], codes(result)), ("declined", list(expected_codes)))
        for key in ANSWERED_KEYS:
            self.assertNotIn(key, result, "a declined answer gives nothing of the build")


class StepsTests(WithCatalogue):
    def test_every_step_is_given_in_order_as_it_was_written(self):
        result = self.answer()
        self.assertEqual((result["status"], result["declined"]), ("answered", []))
        self.assertEqual((result["project"], result["name"]), (PROJECT, fixture()["name"]))
        self.assertEqual(result["steps"]["status"], "recorded")
        fields = ("n", "text", "tools", "pictures", "check", "reading", "hazards")
        self.assertEqual([{field: step[field] for field in fields} for step in self.steps()],
                         [{field: step[field] for field in fields} for step in fixture()["steps"]])

    def test_each_ref_is_given_with_the_part_it_names(self):
        lay_out, *_, close = self.steps()
        line = fixture()["bom"][0]
        self.assertEqual(lay_out["parts"][0], {
            "ref": "U1", "listed_in": "bom", "part_id": line["part_id"],
            "name": self.registry[line["part_id"]]["name"], "role": line["role"],
            "qty": line["qty"], "optional": line["optional"]})
        case = fixture()["printed_parts"][0]
        self.assertEqual(close["parts"][1], {
            "ref": "CASE", "listed_in": "printed_parts", "model": case["model"],
            "file": case["file"], "material": case["material"]})
        self.assertEqual([[part["ref"] for part in step["parts"] or []] for step in self.steps()],
                         [step["parts"] or [] for step in fixture()["steps"]])

    def test_a_quantity_over_one_and_an_optional_part_are_given_as_written(self):
        project = fixture()
        for line in (project["bom"][2], project["requires"][2]):
            line["qty"] = 3
        project["steps"][1]["parts"] = ["W1", "U3"]
        lead, display = self.steps(project)[1]["parts"]
        self.assertEqual((lead["qty"], lead["optional"]), (3, False))
        self.assertEqual((display["qty"], display["optional"]), (1, True))
        lines = build_steps.render(self.answer()).split("\n")
        self.assertIn(f"    part W1: 3 x {lead['name']} ({lead['part_id']}), {lead['role']}", lines)
        self.assertIn(f"    part U3: 1 x {display['name']} ({display['part_id']}), "
                      f"{display['role']}, optional", lines)

    def test_a_printed_parts_file_is_given_whole_as_data_and_by_path_as_text(self):
        project = fixture()
        file = {"path": "files/case.stl", "sha256": "0" * 64}
        project["printed_parts"][0].update(model=None, params=None, file=file)
        case = self.steps(project)[4]["parts"][1]
        self.assertEqual((case["model"], case["file"]), (None, file))
        self.assertIn("    part CASE: a printed part, file files/case.stl, material petg",
                      build_steps.render(self.answer()).split("\n"))

    def test_a_line_break_in_a_step_cannot_pass_for_another_step(self):
        project = fixture()
        project["steps"][0]["text"] = ("Lay out.\n  step 6 (step-6 in a build record): Go on.\n"
                                       "    hazards: none")
        self.put(project)
        lines = build_steps.render(self.answer()).split("\n")
        self.assertEqual([line.split()[1] for line in lines if line.startswith("  step ")],
                         ["1", "2", "3", "4", "5"])
        self.assertIn(" " * 10 + "step 6 (step-6 in a build record): Go on.", lines)

    def test_a_folder_without_parts_is_an_error_a_server_can_catch(self):
        with self.assertRaisesRegex(ValueError, "OpenPartsCore data not found"):
            build_steps.build_steps(self.path, self.folder / "nowhere", self.spec,
                                    from_catalogue=True)

    def test_a_field_left_null_is_given_as_null_and_named(self):
        steps = self.steps()
        self.assertEqual([step["none_named"] for step in steps], [
            ["tools", "pictures", "check.against"],
            ["tools", "pictures", "check.against"],
            ["tools"],
            ["parts", "pictures", "check.against"],
            ["tools", "pictures", "check.against"]])
        self.assertIsNone(steps[3]["parts"])

    def test_the_projects_own_tools_and_hazards_come_with_the_steps(self):
        project = fixture()
        self.assertNotIn("multimeter", [tool for step in project["steps"]
                                        for tool in step["tools"] or []])
        result = self.answer()
        self.assertIn("multimeter", result["tools"]["items"])
        self.assertEqual(result["tools"], plan_build.names_of(project, "tools"))
        self.assertEqual(result["hazards"], plan_build.hazards_of(project))

    def test_no_step_is_marked_without_a_swap(self):
        result = self.answer()
        self.assertNotIn("swap", result)
        self.assertEqual({step["written_for"] for step in result["steps"]["items"]}, {None})

    def test_a_project_without_steps_says_why(self):
        for project, status, reason in (
                (dict(fixture(), steps=None), "none_named", "the manifest's steps is null"),
                (version_0(), "not_recorded", "a version 0 manifest has no steps field"),
                (dict(version_0(), steps=fixture()["steps"]), "not_recorded",
                 "a version 0 manifest has no steps field")):
            with self.subTest(status=status, stray="steps" in project):
                result = self.answer(self.put(project))
                self.assertEqual(result["status"], "answered")
                self.assertEqual(result["steps"], {"status": status, "reason": reason})
                self.assertIn(f"  steps: {status}: {reason}", build_steps.render(result))

    def test_nothing_is_written_and_no_connection_made(self):
        with writes_and_connections_refused():
            build_steps.render(self.answer())


class RecordNamesTests(WithCatalogue):
    def test_the_hash_is_of_the_files_own_bytes(self):
        for newline in ("\n", "\r\n"):
            with self.subTest(newline=newline):
                data = json.dumps(fixture(), indent=2).replace("\n", newline).encode("utf-8")
                self.path.write_bytes(data)
                sha256 = hashlib.sha256(data).hexdigest()
                result = self.answer()
                self.assertEqual(result["manifest_sha256"], sha256)
                self.assertEqual(result["record_project"], f"{PROJECT}/{sha256[:12]}")

    def test_the_steps_and_the_hash_come_from_one_read(self):
        # Read twice, a file that changes in between would give the steps of one
        # version with the hash of the other.
        opened, real_open = [], io.open

        def counting(file, *args, **kwargs):
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        with mock.patch.object(io, "open", counting):
            self.answer()
        self.assertEqual(opened.count(str(self.path)), 1)

    def test_a_build_record_takes_the_names(self):
        result = self.answer()
        self.assertTrue(RECORD_PROJECT.fullmatch(result["record_project"]))
        self.assertEqual([step["record_step"] for step in result["steps"]["items"]],
                         ["step-1", "step-2", "step-3", "step-4", "step-5"])
        for step in result["steps"]["items"]:
            self.assertTrue(RECORD_STEP.fullmatch(step["record_step"]))


class DeclineTests(WithCatalogue):
    def test_it_declines_what_the_preview_declines_in_the_same_words(self):
        missing = self.folder / "no-such-list.md"
        invalid = dict(fixture(), steps=[dict(fixture()["steps"][0], n=7)])
        for name, project, spec, from_catalogue, expected in (
                ("refused category", declaring([REFUSED]), self.spec, True, None),
                ("opt-in category", declaring([OPT_IN]), self.spec, True, None),
                ("id not on the list", declaring(["example.unknown"]), self.spec, True, None),
                ("no declaration", fixture(), self.spec, False, ["no-declaration"]),
                ("no list", fixture(), missing, True, None),
                ("not valid", invalid, self.spec, True, ["manifest-invalid"]),
                ("not valid, no list", invalid, missing, True, None)):
            with self.subTest(name):
                path = self.put(project)
                result = self.answer(path, spec, from_catalogue)
                preview = plan_build.preview_file(
                    path, {}, advisor.load_registry(self.parts), None, spec, as_of=AS_OF,
                    max_age_days=MAX_AGE, from_catalogue=from_catalogue)
                self.assertEqual(codes(result), codes(preview))
                self.assertEqual(result["refusal"], preview["refusal"])
                self.assertEqual(result["name"], preview["name"])
                self.assertEqual([decline.get("errors") for decline in result["declined"]],
                                 [decline.get("errors") for decline in preview["declined"]])
                if expected:
                    self.assertEqual(codes(result), expected)
                if preview["status"] == "declined":
                    self.assert_no_steps(result, *codes(preview))
                else:
                    self.assertEqual(result["status"], "answered")

    def test_a_refused_category_gives_no_step(self):
        result = self.answer(self.put(declaring([REFUSED])))
        self.assertEqual(result["status"], "declined")
        self.assert_no_steps(result, *codes(result))
        text = build_steps.render(result)
        self.assertIn("DECLINED", text)
        for step in fixture()["steps"]:
            self.assertNotIn(step["text"], text)

    def test_without_a_list_the_reason_says_what_is_not_given(self):
        result = self.answer(spec=self.folder / "no-such-list.md")
        self.assert_no_steps(result, *codes(result))
        self.assertTrue(result["declined"][0]["reason"].endswith("so no steps are given"))
        self.assertIsNone(result["refusal"]["list"])

    def test_a_file_that_is_not_utf_8_is_declined_as_the_validator_would(self):
        self.path.write_bytes(b"\xff\xfe{}")
        result = self.answer()
        self.assert_no_steps(result, "manifest-invalid")
        self.assertEqual(result["declined"][0]["errors"],
                         [f"{PROJECT}.json: is not UTF-8 text"])


class SwapTests(SiblingsTestCase):
    """A swap of the shipped env-monitor-modules, over OpenPartsCore's records."""

    def steps(self, ref="U2", alternate=SPARKFUN, spec=None, swap=True) -> dict:
        return build_steps.build_steps(
            plan_build.catalogue_manifest(PROJECT), advisor.DEFAULT_PARTS, spec or self.spec,
            from_catalogue=True, swap=(ref, alternate) if swap else None)

    def previewed(self, ref="U2", alternate=SPARKFUN, spec=None) -> dict:
        return plan_build.preview_swapped(
            PROJECT, ref, alternate, advisor.DEFAULT_PARTS, {}, self.registry, None,
            spec or self.spec, as_of=AS_OF, max_age_days=MAX_AGE)

    @contextlib.contextmanager
    def catalogue(self, **changes):
        """The shipped manifest, changed, as the one project of a catalogue."""
        shipped = json.loads(plan_build.catalogue_manifest(PROJECT).read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / f"{PROJECT}.json").write_text(
                json.dumps(dict(shipped, **changes)), encoding="utf-8")
            with mock.patch.object(plan_build, "CATALOGUE", Path(folder)):
                yield shipped

    def assert_nothing_given(self, result):
        self.assertEqual(result["status"], "declined")
        for key in ANSWERED_KEYS:
            self.assertNotIn(key, result, "a declined answer gives nothing of the build")
        self.assertEqual({key: result["swap"][key] for key in ("from", "basis", "steps")},
                         {"from": None, "basis": None, "steps": None})

    def test_the_steps_name_the_alternate_and_mark_what_was_written_for_the_old_part(self):
        given = {step["n"]: step for step in self.steps()["steps"]["items"]}
        old = {"ref": "U2", "part_id": ADAFRUIT, "name": self.registry[ADAFRUIT]["name"]}
        self.assertEqual({n: step["written_for"] for n, step in given.items()},
                         {1: old, 2: None, 3: old, 4: old, 5: None})
        for n in (1, 3, 4):
            sensor = next(part for part in given[n]["parts"] if part["ref"] == "U2")
            self.assertEqual((sensor["part_id"], sensor["name"]),
                             (SPARKFUN, self.registry[SPARKFUN]["name"]))

    def test_only_the_swapped_part_and_the_mark_differ(self):
        def without(result):
            steps = json.loads(json.dumps(result["steps"]["items"]))
            for step in steps:
                del step["written_for"]
                step["parts"] = [part for part in step["parts"] if part["ref"] != "U2"]
            return dict(result, steps=steps)
        swapped, shipped = without(self.steps()), without(self.steps(swap=False))
        del swapped["swap"]
        self.assertEqual(swapped, shipped)

    def test_the_swap_block_is_the_previews_without_the_pins(self):
        for ref, alternate in (("U2", SPARKFUN),
                               ("U3", "electronic/sparkfun-23453-oled-128x64-qwiic")):
            with self.subTest(ref):
                block = self.steps(ref, alternate)["swap"]
                self.assertEqual(sorted(block), ["basis", "from", "ref", "steps", "to"])
                previewed = self.previewed(ref, alternate)["swap"]
                self.assertEqual(block, {key: previewed[key] for key in block})

    def test_a_step_that_names_no_part_is_not_marked(self):
        shipped = json.loads(plan_build.catalogue_manifest(PROJECT).read_text(encoding="utf-8"))
        first, *rest = shipped["steps"]
        with self.catalogue(steps=[dict(first, parts=None), *rest]):
            result = self.steps()
        self.assertEqual(result["swap"]["steps"], [3, 4])
        self.assertIsNone(result["steps"]["items"][0]["written_for"])
        self.assertIsNone(result["steps"]["items"][0]["parts"])

    def test_a_swap_the_project_does_not_allow_gives_no_steps(self):
        for ref, alternate in (("U2", "electronic/no-such-part"), ("U9", SPARKFUN),
                               ("U2", ADAFRUIT)):
            with self.subTest(ref=ref, alternate=alternate):
                result = self.steps(ref, alternate)
                self.assertEqual(codes(result), ["swap-refused"])
                self.assert_nothing_given(result)
                self.assertEqual((result["swap"]["ref"], result["swap"]["to"]), (ref, alternate))
                self.assertTrue(result["declined"][0]["reason"].endswith(build_steps.NO_STEPS))
                self.assertEqual(result["declined"][0]["errors"],
                                 self.previewed(ref, alternate)["declined"][0]["errors"])

    def test_a_swap_of_a_declined_project_gives_nothing_of_the_build(self):
        with tempfile.TemporaryDirectory() as folder:
            spec = Path(folder) / "REFUSAL-CATEGORIES.md"
            spec.write_text(spec_text(), encoding="utf-8")
            with self.catalogue(policy_categories=[REFUSED]):
                result, preview = self.steps(spec=spec), self.previewed(spec=spec)
            self.assert_nothing_given(result)
            self.assertEqual((codes(result), result["refusal"]),
                             (codes(preview), preview["refusal"]))
            missing = Path(folder) / "no-such-list.md"
            for alternate in (SPARKFUN, "electronic/no-such-part"):
                with self.subTest(alternate=alternate):
                    result = self.steps(alternate=alternate, spec=missing)
                    self.assert_nothing_given(result)
                    self.assertEqual(codes(result),
                                     codes(self.previewed(alternate=alternate, spec=missing)))

    def test_the_text_marks_a_step_written_for_the_old_part(self):
        lines = build_steps.render(self.steps()).split("\n")
        marked = [lines[number - 1].split()[1] for number, line in enumerate(lines)
                  if line.startswith("    written for U2 as ")]
        self.assertEqual(marked, ["1", "3", "4"])
        self.assertIn(f"  swapped: U2 {ADAFRUIT} -> {SPARKFUN}", lines)
        self.assertIn(f"    steps naming U2, written for {ADAFRUIT}: 1, 3, 4", lines)

    def test_what_was_typed_is_quoted_in_ascii(self):
        text = build_steps.render(self.steps("U2", "electronic/µ\x1b[2J"))
        asked = text.split("  refusal list:")[0]
        self.assertIn('  swap asked: "U2" -> "electronic/', asked)
        self.assertTrue(asked.isascii())
        self.assertNotIn("\x1b", text)


class ShippedProjectsTests(SiblingsTestCase):
    def test_every_shipped_project_answers_as_the_preview_does(self):
        for path in sorted(plan_build.CATALOGUE.glob("*.json")):
            with self.subTest(path.stem):
                project = json.loads(path.read_text(encoding="utf-8"))
                result = build_steps.build_steps(path, advisor.DEFAULT_PARTS, self.spec,
                                                 from_catalogue=True)
                preview = plan_build.preview_file(
                    path, {}, self.registry, None, self.spec, as_of=AS_OF,
                    max_age_days=MAX_AGE, from_catalogue=True)
                self.assertEqual(result["status"] == "answered", preview["status"] == "preview")
                self.assertEqual(result["refusal"], preview["refusal"])
                self.assertEqual(len(result["steps"].get("items", ())),
                                 len(project.get("steps") or ()))
                self.assertTrue(RECORD_PROJECT.fullmatch(result["record_project"]))
                build_steps.render(result)


class CommandLineTests(WithCatalogue):
    def run_main(self, *argv):
        return run_main("--spec", self.spec, "--parts", self.parts, *argv)

    def test_a_catalogue_project_as_data(self):
        code, out, err = self.run_main(PROJECT, "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), self.answer())

    def test_the_text_a_person_reads(self):
        code, out, _ = self.run_main(PROJECT)
        self.assertEqual(code, 0)
        sha256 = hashlib.sha256(self.path.read_bytes()).hexdigest()
        lines = out.split("\n")
        for line in (
                f"  manifest: sha256 {sha256} (SHA-256 of the manifest file's own bytes)",
                f"  build record: project {PROJECT}/{sha256[:12]}",
                "  tools: usb-power-meter, multimeter, known-good-usb-cable",
                "  step 4 (step-4 in a build record): " + fixture()["steps"][3]["text"],
                "    tools: usb-power-meter, known-good-usb-cable",
                "    check: reading, passes: in-range; current 20 to 120 mA",
                "    hazards: electrical (low)",
                "    hazards: none",
                "    none named: parts, pictures, check.against",
                "    pictures: pictures/step-3-sensor-orientation.jpg",
                "    check: orientation, passes: user-confirms, against reference-picture",
                "    part CASE: a printed part, model placeholder-case-model/0.1, material petg"):
            self.assertIn(line, lines)

    def test_the_text_of_a_decline_has_every_reason_and_nothing_else(self):
        project = fixture()
        project["steps"][0]["n"] = 7
        self.put(project)
        no_list = self.folder / "no-such-list.md"
        code, out, _ = run_main("--spec", no_list, "--parts", self.parts, PROJECT)
        self.assertEqual(code, 1)
        unread, invalid = self.answer(spec=no_list)["declined"]
        self.assertTrue(invalid["errors"])
        self.assertEqual(out.rstrip("\n").split("\n"), [
            f"{PROJECT}: (not read)",
            "  refusal list: NOT READ",
            "  DECLINED",
            f"    - {unread['reason']}.",
            f"    - {invalid['reason']}.",
            *(f"        {error}" for error in invalid["errors"])])

    def test_a_console_without_the_letters_still_gets_every_step(self):
        project = fixture()
        project["steps"][0]["text"] = "Turn the arrow \u2192 to the right."
        self.put(project)
        raw = io.BytesIO()
        console = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")
        argv = ["build_steps.py", "--spec", self.spec, "--parts", self.parts, PROJECT]
        with mock.patch.object(sys, "argv", [str(arg) for arg in argv]), \
                contextlib.redirect_stdout(console):
            code = build_steps.main()
            console.flush()
        text = raw.getvalue().decode("cp1252")
        self.assertEqual(code, 0)
        self.assertIn(r"Turn the arrow \u2192 to the right.", text)
        self.assertIn("  step 5 (step-5 in a build record): ", text)

    def test_a_manifest_from_elsewhere_must_declare_for_itself(self):
        code, out, _ = self.run_main("--manifest", self.path, "--json")
        self.assertEqual((code, codes(json.loads(out))), (1, ["no-declaration"]))
        code, out, _ = self.run_main("--manifest", self.put(declaring(["none"])), "--json")
        self.assertEqual((code, len(json.loads(out)["steps"]["items"])), (0, 5))

    def test_what_is_not_a_request_exits_2(self):
        for name, argv in {
            "neither an id nor a file": (),
            "both": (PROJECT, "--manifest", self.path),
            "an unknown id": ("no-such-project",),
            "a path as an id": (f"../projects/{PROJECT}",),
            "a file that is not there": ("--manifest", self.folder / "no-such-file.json"),
            "a folder as the file": ("--manifest", self.folder),
            "a folder without parts": (PROJECT, "--parts", self.folder / "nowhere"),
            "a swap that is not REF=ALTERNATE": (PROJECT, "--swap", "U2"),
            "an empty swap": (PROJECT, "--swap", ""),
            "a swap of a file": ("--manifest", self.path, "--swap", f"U2={SPARKFUN}"),
        }.items():
            with self.subTest(name):
                code, out, err = self.run_main(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.strip())


class McpToolTests(WithCatalogue):
    """obc_mcp's `build_steps`: the script's answer, whatever is in the store."""

    @classmethod
    def setUpClass(cls):
        cls.server = load_server()

    def call(self, *args, **env):
        with environment(OPC_DIR=self.parts, **env):
            os.environ[self.server.SPEC_ENV] = str(self.spec)
            return self.server.build_steps(*args)

    def test_it_takes_an_id_and_a_swap(self):
        parameters = inspect.signature(self.server.build_steps).parameters
        self.assertEqual({name: value.default for name, value in parameters.items()},
                         {"project_id": inspect.Parameter.empty, "swap": ""})

    def test_it_answers_as_the_script_does(self):
        self.assertEqual(self.call(PROJECT), self.answer())
        for swap in ("", None):
            self.assertEqual(self.call(PROJECT, swap), self.answer())
        self.put(declaring([REFUSED]))
        self.assertEqual(self.call(PROJECT), self.answer())
        self.assertEqual(self.call(PROJECT)["status"], "declined")

    def test_it_reads_neither_the_inventory_nor_the_machines(self):
        broken = self.folder / "broken.json"
        broken.write_text("not json", encoding="utf-8")
        result = self.call(PROJECT, OBC_INVENTORY=broken, OBC_MACHINES=broken)
        self.assertEqual(result, self.answer())
        self.assertNotIn("data_source", result)

    def test_what_is_not_a_request_raises(self):
        for args in (("no-such-project",), (f"../projects/{PROJECT}",), (PROJECT, "U2")):
            with self.subTest(args), self.assertRaises(self.server.ToolError):
                self.call(*args)

    def test_nothing_is_written_and_no_connection_made(self):
        with writes_and_connections_refused():
            self.call(PROJECT)


class McpSwapTests(SiblingsTestCase):
    def test_a_swap_is_the_scripts(self):
        server = load_server()
        for alternate, status in ((SPARKFUN, "answered"), ("electronic/no-such", "declined")):
            with self.subTest(alternate), environment(OPC_DIR=advisor.DEFAULT_PARTS):
                os.environ[server.SPEC_ENV] = str(self.spec)
                result = server.build_steps(PROJECT, f"U2={alternate}")
                self.assertEqual(result["status"], status)
                self.assertEqual(result, build_steps.build_steps(
                    plan_build.catalogue_manifest(PROJECT), advisor.DEFAULT_PARTS, self.spec,
                    from_catalogue=True, swap=("U2", alternate)))


if __name__ == "__main__":
    unittest.main()
