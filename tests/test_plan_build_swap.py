"""Tests for plan_build --swap: a catalogue project previewed with one part swapped (ADR-0026).

They read the shipped env-monitor-modules, OpenPartsCore and ProjectBINGO's
list, so they run as test_plan_build's sibling tests do: skipped on a person's
machine without the siblings, failed on CI.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]

import advisor  # noqa: E402
import plan_build  # noqa: E402
import swap_part  # noqa: E402
from test_plan_build import (  # noqa: E402
    AS_OF, BUILD_KEYS, MAX_AGE, CommandLineTests, SiblingsTestCase, call_tool, codes,
    writes_and_connections_refused)
from test_store import load_server  # noqa: E402

PROJECT = "env-monitor-modules"
ADAFRUIT = "electronic/adafruit-2652-bme280-stemma-qt"
SPARKFUN = "electronic/sparkfun-15440-bme280-qwiic"
# Where each wired pin of U2 goes on the alternate, as OpenPartsCore's records map it,
# with both pins' voltage ranges and the verdict (ADR-0032).
NARROWER = {"from_v": [3.0, 5.0], "to_v": [1.8, 3.6], "voltage": "narrower"}
PINS = [{"pin": "VIN", "to": "3V3", "net": "3V3", **NARROWER},
        {"pin": "GND", "to": "GND", "net": "GND",
         "from_v": None, "to_v": None, "voltage": "not stated"},
        {"pin": "SDI", "to": "SDA", "net": "SDA1", **NARROWER},
        {"pin": "SCK", "to": "SCL", "net": "SCL1", **NARROWER}]
# The shipped steps whose parts name U2, and the one that names U3 (ADR-0029).
STEPS = [1, 3, 4]
OLED_ADAFRUIT = "electronic/adafruit-326-oled-128x64-stemma-qt"
OLED_SPARKFUN = "electronic/sparkfun-23453-oled-128x64-qwiic"


def requirements(result: dict) -> list:
    need = result["have_and_need"]
    return [record["requirement"] for record in need["satisfied"] + need["gaps"]]


class SwappedPreviewTests(SiblingsTestCase):
    def swapped(self, ref="U2", alternate=SPARKFUN, spec=None, owned=None):
        return plan_build.preview_swapped(
            PROJECT, ref, alternate, advisor.DEFAULT_PARTS,
            self.owned if owned is None else owned, self.registry, None, spec or self.spec,
            as_of=AS_OF, max_age_days=MAX_AGE)

    def unswapped(self, owned=None):
        return plan_build.preview_file(
            plan_build.catalogue_manifest(PROJECT), self.owned if owned is None else owned,
            self.registry, None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE,
            from_catalogue=True)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owned = advisor.load_inventory(advisor.DEFAULT_INVENTORY, cls.registry)

    def test_a_swapped_preview_is_the_catalogues_and_says_what_that_rests_on(self):
        result = self.swapped()
        self.assertEqual(result["status"], "preview", result.get("declined"))
        self.assertEqual(result["refusal"]["declared_by"], "catalogue")
        self.assertEqual(result["refusal"]["declared"], ["none"])
        self.assertEqual(result["swap"], {"ref": "U2", "from": ADAFRUIT, "to": SPARKFUN,
                                          "basis": plan_build.SWAP_BASIS, "pins": PINS,
                                          "steps": STEPS, "printed_parts": []})
        for key in BUILD_KEYS:
            self.assertIn(key, result)

    def test_the_requirement_and_its_to_buy_line_name_the_alternate_with_no_source(self):
        result = self.swapped(owned={})
        self.assertIn(SPARKFUN, requirements(result))
        self.assertNotIn(ADAFRUIT, requirements(result))
        line = next(line for line in result["to_buy"]["lines"]
                    if line["requirement"] == SPARKFUN)
        self.assertEqual(line["hints"], [])
        shipped = next(line for line in self.unswapped(owned={})["to_buy"]["lines"]
                       if line["requirement"] == ADAFRUIT)
        self.assertTrue(shipped["hints"])

    def test_only_the_swap_block_have_and_need_and_to_buy_differ(self):
        swapped, shipped = self.swapped(), self.unswapped()
        self.assertNotIn("swap", shipped)
        self.assertEqual(set(swapped) - set(shipped), {"swap"})
        differ = sorted(key for key in shipped if swapped[key] != shipped[key])
        # i2c: U2 is read on the alternate's data pin (ADR-0034); voltage: on
        # the alternate's pins and their ranges (ADR-0037).
        self.assertEqual(differ, ["have_and_need", "i2c", "to_buy", "voltage", "wiring"])

    def test_the_wiring_shows_each_moved_end_on_its_new_pin(self):
        swapped, shipped = self.swapped()["wiring"], self.unswapped()["wiring"]
        moved = {f"U2.{row['pin']}": f"U2.{row['to']}" for row in PINS}
        for before, after in zip(shipped["wires"], swapped["wires"], strict=True):
            self.assertEqual(after["net"], before["net"])
            for side in ("from", "to"):
                self.assertEqual(after[side]["end"],
                                 moved.get(before[side]["end"], before[side]["end"]))
                if after[side]["ref"] == "U2":
                    self.assertEqual(after[side]["part_id"], SPARKFUN)
        self.assertEqual(sum(swapped["counts"].values()), sum(shipped["counts"].values()))

    def test_the_pins_are_the_maps_rows_for_this_line_and_alternate_only(self):
        real = plan_build.validate.alternate_pin_map

        def with_others(project, functions):
            rows = real(project, functions)
            other = dict(rows[0], alternate="electronic/another-bme280", to="X")
            return [other, dict(rows[0], ref="U9", to="Y")] + rows

        with mock.patch.object(plan_build.validate, "alternate_pin_map", with_others):
            self.assertEqual(self.swapped()["swap"]["pins"], PINS)

    def test_the_text_gives_each_moved_pin(self):
        text = plan_build.render(self.swapped())
        self.assertIn("U2 pins: VIN -> 3V3, GND -> GND, SDI -> SDA, SCK -> SCL", text)
        self.assertIn("    SDA1: U1.SDA1 -> U2.SDA", text)
        unwired = self.swapped()
        unwired["swap"]["pins"] = []
        self.assertIn("    U2 pins: none wired\n", plan_build.render(unwired))

    def test_the_text_gives_each_moved_pins_voltage(self):
        text = plan_build.render(self.swapped())
        self.assertIn(
            "    U2 pins: VIN -> 3V3, GND -> GND, SDI -> SDA, SCK -> SCL\n"
            "    U2 voltage, by each pin's domain in its record:\n"
            "      VIN -> 3V3: 3 to 5 V -> 1.8 to 3.6 V, narrower: check the supply fits "
            "1.8 to 3.6 V\n"
            "      GND -> GND: no voltage stated for one pin or both\n"
            "      SDI -> SDA: 3 to 5 V -> 1.8 to 3.6 V, narrower: check the supply fits "
            "1.8 to 3.6 V\n"
            "      SCK -> SCL: 3 to 5 V -> 1.8 to 3.6 V, narrower: check the supply fits "
            "1.8 to 3.6 V\n"
            f"    steps naming U2", text)
        oled = plan_build.render(self.swapped(ref="U3", alternate=OLED_SPARKFUN))
        self.assertIn("      Data -> SDA: 3 to 5 V -> 3.3 V, narrower: check the supply fits "
                      "3.3 V\n", oled)
        unwired = self.swapped()
        unwired["swap"]["pins"] = []
        self.assertNotIn("voltage, by", plan_build.render(unwired))

    def test_a_flag_refuses_nothing(self):
        # Every non-ground pin is narrower, yet the preview is read in full.
        result = self.swapped()
        self.assertEqual(result["status"], "preview", result.get("declined"))
        for key in BUILD_KEYS:
            self.assertIn(key, result)

    def test_the_text_names_the_steps_to_re_read(self):
        text = plan_build.render(self.swapped())
        self.assertIn(f"    steps naming U2, written for {ADAFRUIT}: 1, 3, 4\n", text)
        oled = plan_build.render(self.swapped(ref="U3", alternate=OLED_SPARKFUN))
        self.assertIn(f"    steps naming U3, written for {OLED_ADAFRUIT}: 4\n", oled)
        self.assertNotIn("steps naming", plan_build.render(self.swapped(ref="U1")))

    def test_the_diagram_is_drawn_from_the_swapped_wiring(self):
        # ADR-0030: the box names the alternate and the lines its pins.
        diagram = self.swapped()["wiring"]["diagram"]
        self.assertIn(f'  ref_U2["U2: {SPARKFUN}"]', diagram)
        self.assertIn('  ref_U1 -.-|"SDA1: SDA1 to SDA"| ref_U2', diagram)
        self.assertNotIn(ADAFRUIT, diagram)
        self.assertIn('  ref_U1 -.-|"SDA1: SDA1 to SDI"| ref_U2',
                      self.unswapped()["wiring"]["diagram"])

    def test_the_steps_to_re_read_are_the_ones_whose_parts_name_the_line(self):
        shipped = json.loads(plan_build.catalogue_manifest(PROJECT).read_text(encoding="utf-8"))
        for ref, alternate, expected in (("U2", SPARKFUN, STEPS), ("U3", OLED_SPARKFUN, [4])):
            with self.subTest(ref):
                self.assertEqual([step["n"] for step in shipped["steps"]
                                  if ref in step["parts"]], expected)
                result = self.swapped(ref=ref, alternate=alternate)
                self.assertEqual(result["swap"]["steps"], expected)
                # Named, not rewritten: the steps' hazards, the steps a preview
                # shows, are the shipped ones.
                self.assertEqual(result["hazards"], self.unswapped()["hazards"])

    def test_a_manifest_with_no_steps_has_none_to_re_read(self):
        shipped = json.loads(plan_build.catalogue_manifest(PROJECT).read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            for steps in (None, [dict(shipped["steps"][1], n=1)]):
                with self.subTest(steps=steps):
                    (Path(folder) / f"{PROJECT}.json").write_text(
                        json.dumps(dict(shipped, steps=steps)), encoding="utf-8")
                    with mock.patch.object(plan_build, "CATALOGUE", Path(folder)):
                        result = self.swapped()
                    self.assertEqual(result["status"], "preview", result.get("declined"))
                    self.assertEqual(result["swap"]["steps"], [])
                    self.assertIn(f"    steps naming U2, written for {ADAFRUIT}: none\n",
                                  plan_build.render(result))

    def test_a_step_that_names_no_part_is_not_one_to_re_read(self):
        # Its parts is null. The preview once read that as a list, and stopped.
        shipped = json.loads(plan_build.catalogue_manifest(PROJECT).read_text(encoding="utf-8"))
        first, *rest = shipped["steps"]
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / f"{PROJECT}.json").write_text(
                json.dumps(dict(shipped, steps=[dict(first, parts=None), *rest])),
                encoding="utf-8")
            with mock.patch.object(plan_build, "CATALOGUE", Path(folder)):
                result = self.swapped()
        self.assertEqual(result["status"], "preview", result.get("declined"))
        self.assertEqual(result["swap"]["steps"], [3, 4])

    def test_the_text_says_no_case_follows_the_swap(self):
        # ADR-0031: the shipped project names no printed part, said under the steps.
        for ref, alternate, part in (("U2", SPARKFUN, ADAFRUIT),
                                     ("U3", OLED_SPARKFUN, OLED_ADAFRUIT)):
            with self.subTest(ref):
                result = self.swapped(ref=ref, alternate=alternate)
                self.assertEqual(result["swap"]["printed_parts"], [])
                self.assertRegex(plan_build.render(result),
                                 rf"    steps naming {ref}, written for {part}: [^\n]*\n"
                                 r"    printed parts: none named, so no case follows the swap\n")
        self.assertNotIn("printed parts", plan_build.render(self.swapped(ref="U1")))
        self.assertNotIn("printed parts", plan_build.render(self.unswapped()))

    def test_a_manifests_printed_parts_are_listed_as_shipped(self):
        shipped = json.loads(plan_build.catalogue_manifest(PROJECT).read_text(encoding="utf-8"))
        printed = [{"ref": ref, "model": "probe-case/0.1", "params": None, "file": None,
                    "material": "pla", "fit_critical": None} for ref in ("LID", "CASE")]
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / f"{PROJECT}.json").write_text(
                json.dumps(dict(shipped, printed_parts=printed)), encoding="utf-8")
            with mock.patch.object(plan_build, "CATALOGUE", Path(folder)):
                result = self.swapped()
                unswapped = self.unswapped()
        self.assertEqual(result["status"], "preview", result.get("declined"))
        self.assertEqual(result["swap"]["printed_parts"], ["LID", "CASE"])
        # Listed, not rewritten: what the preview says is printed is the shipped list.
        self.assertEqual(result["print"], unswapped["print"])
        self.assertEqual([part["ref"] for part in result["print"]["printed_parts"]],
                         ["LID", "CASE"])
        self.assertIn(f"    steps naming U2, written for {ADAFRUIT}: 1, 3, 4\n"
                      "    printed parts, not changed by the swap: LID, CASE\n",
                      plan_build.render(result))

    def test_holding_the_shipped_part_still_meets_the_swapped_need(self):
        owned = {ADAFRUIT: 1}
        swapped, shipped = self.swapped(owned=owned), self.unswapped(owned=owned)
        self.assertNotIn(SPARKFUN, [gap["requirement"]
                                    for gap in swapped["have_and_need"]["gaps"]])
        self.assertEqual(len(swapped["have_and_need"]["gaps"]),
                         len(shipped["have_and_need"]["gaps"]))

    def test_a_refused_swap_is_declined_with_swap_parts_reasons(self):
        result = self.swapped(ref="U1")
        self.assertEqual(result["status"], "declined")
        self.assertEqual(codes(result), ["swap-refused"])
        self.assertEqual(result["declined"][0]["errors"],
                         self.refusal_reasons("U1", SPARKFUN))
        self.assertEqual(result["swap"], {"ref": "U1", "from": None, "to": SPARKFUN,
                                          "basis": None, "pins": None, "steps": None,
                                          "printed_parts": None})
        self.assertIsNone(result["name"])
        self.assertEqual(result["refusal"]["list"]["sha256"], self.listed["sha256"])
        for key in BUILD_KEYS:
            self.assertNotIn(key, result)

    def refusal_reasons(self, ref, alternate) -> list:
        path = plan_build.catalogue_manifest(PROJECT)
        with self.assertRaises(swap_part.SwapRefused) as refused:
            swap_part.swap_file(path, ref, alternate, advisor.DEFAULT_PARTS)
        return refused.exception.reasons

    def test_a_part_that_is_not_an_alternate_is_refused(self):
        result = self.swapped(alternate="electronic/lead-jst-sh-1.0-4pin")
        self.assertEqual(codes(result), ["swap-refused"])

    def test_with_the_list_missing_a_swap_is_declined_either_way(self):
        missing = ROOT / "no-such-folder" / "list.md"
        refused = self.swapped(ref="U1", spec=missing)
        self.assertEqual(codes(refused), ["refusal-list-unreadable", "swap-refused"])
        self.assertIsNone(refused["refusal"]["list"])
        swapped = self.swapped(spec=missing)
        self.assertEqual(codes(swapped), ["refusal-list-unreadable"])
        self.assertEqual(swapped["swap"]["from"], ADAFRUIT)

    def test_an_id_the_catalogue_does_not_hold_raises(self):
        for project_id in ("no-such-project", "../data/projects/" + PROJECT):
            with self.subTest(project_id), self.assertRaises(ValueError):
                plan_build.preview_swapped(
                    project_id, "U2", SPARKFUN, advisor.DEFAULT_PARTS, {}, self.registry,
                    None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE)

    def test_nothing_is_written_and_no_connection_made(self):
        before = sorted(path.name for path in plan_build.CATALOGUE.iterdir())
        shipped_text = plan_build.catalogue_manifest(PROJECT).read_bytes()
        with writes_and_connections_refused():
            shown, refused = self.swapped(), self.swapped(ref="U1")
            plan_build.render(shown), plan_build.render(refused)
        self.assertEqual((shown["status"], refused["status"]), ("preview", "declined"))
        self.assertEqual(sorted(path.name for path in plan_build.CATALOGUE.iterdir()), before)
        self.assertEqual(plan_build.catalogue_manifest(PROJECT).read_bytes(), shipped_text)

    def test_the_text_view_says_what_was_swapped(self):
        shown = plan_build.render(self.swapped())
        self.assertIn(f"  swapped: U2 {ADAFRUIT} -> {SPARKFUN}", shown)
        self.assertIn(plan_build.SWAP_BASIS, shown)
        refused = plan_build.render(self.swapped(ref="U1"))
        self.assertIn(f'  swap asked: "U1" -> "{SPARKFUN}"', refused)
        self.assertNotIn(plan_build.SWAP_BASIS, refused)
        self.assertIn("DECLINED", refused)
        self.assertNotIn("swap", plan_build.render(self.unswapped()))


class PreviewFileTextTests(SiblingsTestCase):
    """preview_file's text is read in place of the file, under the file's name."""

    def run_text(self, text, from_catalogue=True):
        return plan_build.preview_file(
            plan_build.catalogue_manifest(PROJECT), {}, self.registry, None, self.spec,
            as_of=AS_OF, max_age_days=MAX_AGE, from_catalogue=from_catalogue, text=text)

    def shipped(self) -> dict:
        return json.loads(plan_build.catalogue_manifest(PROJECT).read_text(encoding="utf-8"))

    def test_the_text_is_previewed_not_the_file(self):
        project = self.shipped()
        project["name"] = "Read from the text"
        self.assertEqual(self.run_text(json.dumps(project))["name"], "Read from the text")

    def test_text_the_validator_refuses_is_declined_under_the_files_name(self):
        project = self.shipped()
        next(w for w in project["wiring"] if w["to"] == "U2.VIN")["to"] = "U2.VCC"
        result = self.run_text(json.dumps(project))
        self.assertEqual(codes(result), ["manifest-invalid"])
        self.assertEqual(result["project"], PROJECT)
        self.assertIn(f"{PROJECT}.json", result["declined"][0]["reason"])


class SwapCommandLineTests(SiblingsTestCase):
    run_main = CommandLineTests.run_main
    dated = ("--as-of", AS_OF, "--max-age-days", str(MAX_AGE))

    def test_a_swapped_preview_exits_0(self):
        code, out, _ = self.run_main(PROJECT, "--swap", f"U2={SPARKFUN}", *self.dated,
                                     "--json")
        result = json.loads(out)
        self.assertEqual((code, result["status"]), (0, "preview"))
        self.assertEqual((result["swap"]["from"], result["swap"]["to"]), (ADAFRUIT, SPARKFUN))
        code, out, _ = self.run_main(PROJECT, "--swap", f"U2={SPARKFUN}", *self.dated)
        self.assertEqual(code, 0)
        self.assertIn(f"swapped: U2 {ADAFRUIT} -> {SPARKFUN}", out)

    def test_a_refused_swap_exits_1(self):
        code, out, _ = self.run_main(PROJECT, "--swap", f"U1={SPARKFUN}", *self.dated,
                                     "--json")
        self.assertEqual((code, codes(json.loads(out))), (1, ["swap-refused"]))

    def test_what_was_typed_is_quoted_in_ascii(self):
        # A mistyped argument reaches the reason and the text view as the
        # validator quotes a value, so it cannot carry characters a cp1252
        # console fails on, or invisible ones.
        typed = "electronic/caf\u0131\u202e"
        code, out, _ = self.run_main(PROJECT, "--swap", f"U2={typed}", *self.dated)
        self.assertEqual(code, 1)
        self.assertTrue(out.isascii(), out)
        self.assertIn('swap asked: "U2" -> "electronic/caf\\u0131\\u202e"', out)
        code, _, err = self.run_main(PROJECT, "--swap", typed, *self.dated)
        self.assertEqual(code, 2)
        self.assertTrue(err.isascii(), err)

    def test_no_swap_key_without_swap(self):
        code, out, _ = self.run_main(PROJECT, *self.dated, "--json")
        self.assertEqual(code, 0)
        self.assertNotIn("swap", json.loads(out))

    def test_a_swap_that_is_not_a_request_exits_2(self):
        path = str(plan_build.CATALOGUE / f"{PROJECT}.json")
        for name, argv in {
            "no equals sign": (PROJECT, "--swap", "U2"),
            "no ref": (PROJECT, "--swap", f"={SPARKFUN}"),
            "no alternate": (PROJECT, "--swap", "U2="),
            "two equals signs": (PROJECT, "--swap", f"U2={SPARKFUN}=x"),
            "with a manifest file": ("--manifest", path, "--swap", f"U2={SPARKFUN}"),
            "an unknown id": ("no-such-project", "--swap", f"U2={SPARKFUN}"),
        }.items():
            with self.subTest(name):
                code, out, err = self.run_main(*argv, *self.dated)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertTrue(err.strip())


class SwapScriptTests(SiblingsTestCase):
    """plan_build.py run as a script, where it is __main__ and swap_part
    imports a second copy of it: the one path the in-process tests miss."""

    def run_script(self, *argv, encoding="utf-8"):
        env = {name: value for name, value in os.environ.items()
               if name not in ("OBC_STORE", "OBC_INVENTORY", "OBC_MACHINES")}
        env["PYTHONIOENCODING"] = encoding
        env.pop("PYTHONUTF8", None)
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "plan_build.py"), *argv,
             "--spec", str(self.spec), "--parts", str(advisor.DEFAULT_PARTS),
             "--as-of", AS_OF, "--max-age-days", str(MAX_AGE)],
            capture_output=True, env=env, timeout=120)

    def test_a_swap_and_a_refusal_from_the_script(self):
        shown = self.run_script(PROJECT, "--swap", f"U2={SPARKFUN}", "--json")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(json.loads(shown.stdout)["swap"]["from"], ADAFRUIT)
        refused = self.run_script(PROJECT, "--swap", f"U1={SPARKFUN}", "--json")
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertEqual(codes(json.loads(refused.stdout)), ["swap-refused"])

    def test_a_mistyped_alternate_on_a_cp1252_console(self):
        run = self.run_script(PROJECT, "--swap", "U2=electronic/caf\u0131", encoding="cp1252")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertNotIn(b"Traceback", run.stderr)
        self.assertIn(b"DECLINED", run.stdout)


class McpSwapTests(SiblingsTestCase):
    """obc_mcp's `plan_build` with a swap, over the shipped catalogue, registry
    and inventory: its answer is the script's, with `data_source` on a preview."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = load_server()
        cls.env = {"OPC_DIR": advisor.DEFAULT_PARTS, "OBC_INVENTORY": advisor.DEFAULT_INVENTORY,
                   "OBC_MACHINES": ROOT / "no-such-folder" / "machines.json"}
        cls.held = advisor.read_inventory(advisor.DEFAULT_INVENTORY, cls.registry)

    def call(self, swap):
        return call_tool(self.server, PROJECT, spec_env=self.spec, swap=swap, **self.env)

    def scripts(self, ref, alternate):
        return plan_build.preview_swapped(
            PROJECT, ref, alternate, advisor.DEFAULT_PARTS, self.held["owned"], self.registry,
            None, self.spec, as_of=AS_OF, max_age_days=MAX_AGE,
            **advisor.matcher_inputs(self.held))

    def test_a_swap_is_the_scripts_swapped_preview(self):
        result = self.call(f"U2={SPARKFUN}")
        self.assertEqual(result["status"], "preview", result.get("declined"))
        self.assertIn("data_source", result)
        result.pop("data_source")
        self.assertEqual(result, self.scripts("U2", SPARKFUN))
        self.assertEqual((result["swap"]["from"], result["swap"]["to"]), (ADAFRUIT, SPARKFUN))
        self.assertEqual(result["swap"]["printed_parts"], [])
        json.dumps(result)

    def test_a_refused_swap_is_the_scripts_decline(self):
        result = self.call(f"U1={SPARKFUN}")
        self.assertEqual(codes(result), ["swap-refused"])
        self.assertNotIn("data_source", result, "a decline was not judged against a store")
        self.assertEqual(result, self.scripts("U1", SPARKFUN))

    def test_without_a_swap_there_is_no_swap_block(self):
        result = call_tool(self.server, PROJECT, spec_env=self.spec, **self.env)
        self.assertEqual(result["status"], "preview")
        self.assertNotIn("swap", result)

    def test_nothing_is_written_and_no_connection_made(self):
        shipped_text = plan_build.catalogue_manifest(PROJECT).read_bytes()
        with writes_and_connections_refused():
            shown, refused = self.call(f"U2={SPARKFUN}"), self.call(f"U1={SPARKFUN}")
        self.assertEqual((shown["status"], refused["status"]), ("preview", "declined"))
        self.assertEqual(plan_build.catalogue_manifest(PROJECT).read_bytes(), shipped_text)


# CommandLineTests is imported for its run_main; left in this module's
# namespace, unittest would run its tests a second time here.
del CommandLineTests

if __name__ == "__main__":
    unittest.main()
