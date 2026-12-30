"""Tests for a swap in what a build still needs: `gaps`, `shopping_list` and
`sourcing_export` answer for the manifest a swapped preview was made for (ADR-0041).

They read the shipped env-monitor-modules, OpenPartsCore and ProjectBINGO's
list, so they run as test_plan_build's sibling tests do: skipped on a person's
machine without the siblings, failed on CI.
"""
from __future__ import annotations

import asyncio
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]

import advisor  # noqa: E402
import plan_build  # noqa: E402
import sourcing  # noqa: E402
import swap_part  # noqa: E402
from test_plan_build import (  # noqa: E402
    AS_OF, MAX_AGE, SiblingsTestCase, call_tool, writes_and_connections_refused)
from test_store import environment, load_server  # noqa: E402

try:
    from mcp import Client
except ImportError:
    Client = None

PROJECT = "env-monitor-modules"
OTHER = "env-monitor"
ADAFRUIT = "electronic/adafruit-2652-bme280-stemma-qt"
SPARKFUN = "electronic/sparkfun-15440-bme280-qwiic"
OLED_ADAFRUIT = "electronic/adafruit-326-oled-128x64-stemma-qt"
OLED_SPARKFUN = "electronic/sparkfun-23453-oled-128x64-qwiic"
SWAP = f"U2={SPARKFUN}"
# What an answer made with SWAP says of itself.
BLOCK = {"project": PROJECT, "ref": "U2", "from": ADAFRUIT, "to": SPARKFUN,
         "basis": plan_build.SWAP_BASIS}
TOOLS = ("gaps", "shopping_list", "sourcing_export")
LISTS = ("shopping_list", "sourcing_export")
REFUSED = (f'"U1" cannot be swapped for "{SPARKFUN}", '
           "so what the build needs is not worked out")
# The shipped registry and inventory, and no machines: nothing here is printed.
ENV = {"OPC_DIR": advisor.DEFAULT_PARTS, "OBC_INVENTORY": advisor.DEFAULT_INVENTORY,
       "OBC_MACHINES": ROOT / "no-such-folder" / "machines.json"}


def asked_of(tool: str, swap: str, **asked) -> dict:
    """What `tool` is asked: for PROJECT, unless `asked` names something else."""
    if tool == "sourcing_export":
        asked = {"as_of": AS_OF, "max_age_days": MAX_AGE, **asked}
    asked.setdefault("project_id" if tool == "gaps" else "project_ids", PROJECT)
    return {**asked, "swap": swap}


def needed(lines: list) -> list:
    return [line["requirement"] for line in lines]


def without(answer: dict, *keys: str) -> dict:
    return {key: value for key, value in answer.items() if key not in keys}


def line_of(export: dict, part_id: str) -> dict:
    [line] = [line for line in export["lines"] if line["part_id"] == part_id]
    return line


def text_of(export: dict) -> list:
    """The lines of the export's readable text."""
    [file] = [file for file in export["files"] if file["name"] == "shopping-list.txt"]
    return file["content"].split("\n")


def distributor_files(export: dict) -> str:
    """Every file made for a distributor's import, as one text."""
    files = [file["content"] for file in export["files"] if file["distributor"]]
    assert files, "the export has no distributor file to look in"
    return "\n".join(files)


class SwappedListsTests(SiblingsTestCase):
    """obc_mcp's three answers to what a build still needs, with a swap, over
    the shipped catalogue, registry and inventory. Each test reads the answer
    for the project as shipped first: a swap that changed nothing would
    otherwise pass."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = load_server()
        cls.env = ENV
        cls.held = advisor.read_inventory(advisor.DEFAULT_INVENTORY, cls.registry)

    def ask(self, tool: str, swap: str = "", **asked) -> dict:
        with environment(**self.env):
            return getattr(self.server, tool)(**asked_of(tool, swap, **asked))

    def refused(self, tool: str, swap: str, **asked) -> str:
        with self.assertRaises(self.server.ToolError) as refusal:
            self.ask(tool, swap, **asked)
        return str(refusal.exception)

    def evaluated(self, project: dict) -> dict:
        return advisor.evaluate(project, self.held["owned"], self.registry, None,
                                **advisor.matcher_inputs(self.held))

    def swapped(self, ref: str = "U2", alternate: str = SPARKFUN) -> dict:
        return plan_build.swapped_project(PROJECT, ref, alternate, advisor.DEFAULT_PARTS)[0]

    def test_gaps_are_worked_out_for_the_alternate(self):
        shipped, swapped = self.ask("gaps"), self.ask("gaps", SWAP)
        self.assertIn(ADAFRUIT, needed(shipped["gaps"]), "the shipped part has to be a gap")
        self.assertNotIn(SPARKFUN, needed(shipped["gaps"]))
        self.assertIn(SPARKFUN, needed(swapped["gaps"]))
        self.assertNotIn(ADAFRUIT, needed(swapped["gaps"]))
        self.assertEqual(swapped["swap"], BLOCK)
        self.assertEqual(without(swapped, "swap", "data_source"), self.evaluated(self.swapped()))
        json.dumps(swapped)

    def test_gaps_follow_a_swap_of_the_optional_part(self):
        shipped, swapped = self.ask("gaps"), self.ask("gaps", f"U3={OLED_SPARKFUN}")
        [was], [now] = shipped["optional"], swapped["optional"]
        self.assertEqual((was["ref"], was["part_id"]), ("U3", OLED_ADAFRUIT))
        self.assertEqual((now["ref"], now["part_id"]), ("U3", OLED_SPARKFUN))
        self.assertEqual(now["alternates"], [OLED_ADAFRUIT])
        # Nothing else in the answer is about that line.
        self.assertEqual(without(swapped, "swap", "optional"), without(shipped, "optional"))
        self.assertEqual(swapped["swap"],
                         {**BLOCK, "ref": "U3", "from": OLED_ADAFRUIT, "to": OLED_SPARKFUN})

    def test_the_shopping_list_is_for_the_alternate(self):
        shipped, swapped = self.ask("shopping_list"), self.ask("shopping_list", SWAP)
        self.assertIn(ADAFRUIT, needed(shipped["items"]), "the shipped part has to be on the list")
        self.assertNotIn(SPARKFUN, needed(shipped["items"]))
        self.assertIn(SPARKFUN, needed(swapped["items"]))
        self.assertNotIn(ADAFRUIT, needed(swapped["items"]))
        self.assertEqual(swapped["swap"], BLOCK)
        self.assertEqual(sorted(swapped), sorted([*shipped, "swap"]))
        results = [self.evaluated(self.swapped())]
        self.assertEqual(swapped["items"], advisor.shopping_list(results, False))
        self.assertEqual(swapped["filament"], advisor.filament_shopping(results))
        json.dumps(swapped)

    def test_the_order_files_are_for_the_alternate_and_give_it_no_source(self):
        shipped, swapped = self.ask("sourcing_export"), self.ask("sourcing_export", SWAP)
        self.assertTrue(line_of(shipped, ADAFRUIT)["hints"], "the shipped line needs a source")
        self.assertIn(ADAFRUIT, distributor_files(shipped))
        # The sources were written for the part the line shipped with (ADR-0025).
        self.assertEqual(line_of(swapped, SPARKFUN)["hints"], [])
        self.assertEqual(line_of(swapped, SPARKFUN)["refs"], [f"{PROJECT}:U2"])
        self.assertNotIn(ADAFRUIT, [line["part_id"] for line in swapped["lines"]])
        self.assertIn({"line": "need", "requirement": SPARKFUN, "reason": "no source recorded"},
                      swapped["left_out_of_distributor_files"])
        self.assertNotIn(ADAFRUIT, distributor_files(swapped))
        self.assertNotIn(SPARKFUN, distributor_files(swapped))
        self.assertEqual(swapped["counts"]["distributor_rows"],
                         shipped["counts"]["distributor_rows"] - 1)
        self.assertEqual(swapped["swap"], BLOCK)
        self.assertIs(swapped["include_optional"], False)
        self.assertEqual(sorted(swapped), sorted([*shipped, "swap"]))
        json.dumps(swapped)

    def test_the_readable_order_text_says_what_was_swapped(self):
        shipped, swapped = self.ask("sourcing_export"), self.ask("sourcing_export", SWAP)
        said = sourcing.swap_line(BLOCK)
        # Written out here, so that the two parts cannot change places unseen.
        self.assertEqual(said, f"This list is for {PROJECT} with U2 swapped: {SPARKFUN} in place "
                               f"of {ADAFRUIT}. Note that {plan_build.SWAP_BASIS}.")
        self.assertEqual(text_of(swapped).count(said), 1)
        self.assertFalse([line for line in text_of(shipped) if "swapped" in line])
        # It is the last line of the heading, which is otherwise what it was.
        self.assertEqual(text_of(shipped)[3], "")
        self.assertEqual(text_of(swapped)[:5], [*text_of(shipped)[:3], said, ""])

    def test_a_swap_of_the_optional_part_reaches_the_order_files(self):
        shipped = self.ask("sourcing_export")
        swapped = self.ask("sourcing_export", f"U3={OLED_SPARKFUN}")
        self.assertTrue(line_of(shipped, OLED_ADAFRUIT)["hints"])
        self.assertEqual(line_of(swapped, OLED_SPARKFUN)["hints"], [])
        self.assertNotIn(OLED_ADAFRUIT, [line["part_id"] for line in swapped["lines"]])
        self.assertTrue(line_of(swapped, ADAFRUIT)["hints"], "U2 is as shipped")
        self.assertEqual(swapped["swap"],
                         {**BLOCK, "ref": "U3", "from": OLED_ADAFRUIT, "to": OLED_SPARKFUN})

    def test_an_optional_part_asked_for_and_swapped_has_no_source_either(self):
        shipped = self.ask("sourcing_export", include_optional=True)
        swapped = self.ask("sourcing_export", f"U3={OLED_SPARKFUN}", include_optional=True)
        self.assertIs(swapped["include_optional"], True)
        self.assertIn(OLED_ADAFRUIT, distributor_files(shipped), "asked for, it is ordered")
        self.assertNotIn(OLED_ADAFRUIT, distributor_files(swapped))
        self.assertNotIn(OLED_SPARKFUN, distributor_files(swapped))
        self.assertIn({"line": "optional", "requirement": OLED_SPARKFUN,
                       "reason": "no source recorded"},
                      swapped["left_out_of_distributor_files"])
        self.assertEqual(swapped["counts"]["distributor_rows"],
                         shipped["counts"]["distributor_rows"] - 1)

    def test_building_all_at_once_is_still_said_with_a_swap(self):
        apart, together = (self.ask("shopping_list", SWAP, simultaneous=at_once)
                           for at_once in (False, True))
        self.assertEqual((apart["basis"], together["basis"]), ("sequential", "simultaneous"))
        self.assertEqual(together["swap"], BLOCK)
        apart, together = (self.ask("sourcing_export", SWAP, simultaneous=at_once)
                           for at_once in (False, True))
        self.assertIn("one at a time", text_of(apart)[0])
        self.assertIn("all at once", text_of(together)[0])
        self.assertEqual(together["swap"], BLOCK)

    def test_without_a_swap_the_answers_are_for_the_project_as_shipped(self):
        [project] = [project for project in advisor.load_projects(ROOT / "data" / "projects")
                     if project["id"] == PROJECT]
        results = [self.evaluated(project)]
        for asked in ({}, {"swap": ""}):
            with self.subTest(asked=asked), environment(**self.env):
                gaps = self.server.gaps(PROJECT, **asked)
                listed = self.server.shopping_list(PROJECT, **asked)
                export = self.server.sourcing_export(AS_OF, MAX_AGE, PROJECT, **asked)
                for answer in (gaps, listed, export):
                    self.assertNotIn("swap", answer)
                self.assertEqual(without(gaps, "data_source"), results[0])
                self.assertEqual(listed["items"], advisor.shopping_list(results, False))
                self.assertEqual(without(export, "data_source"), advisor.sourcing_export(
                    results, [project], self.registry, False, AS_OF, MAX_AGE))

    def test_the_swap_said_is_the_swapped_previews(self):
        preview = call_tool(self.server, PROJECT, spec_env=self.spec, swap=SWAP, **self.env)
        self.assertEqual(preview["status"], "preview", preview.get("declined"))
        for tool in TOOLS:
            with self.subTest(tool=tool):
                said = self.ask(tool, SWAP)["swap"]
                self.assertEqual(without(said, "project"),
                                 {key: preview["swap"][key]
                                  for key in ("ref", "from", "to", "basis")})

    def test_a_swap_that_is_refused_is_refused_with_its_reasons(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                reason = self.refused(tool, f"U1={SPARKFUN}").split("\n")
                self.assertEqual(reason[0], REFUSED)
                self.assertTrue([line for line in reason[1:] if "lists no alternates" in line],
                                reason)

    def test_a_project_without_a_bom_has_no_part_to_swap(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                asked = {"project_id" if tool == "gaps" else "project_ids": OTHER}
                self.assertNotIn("swap", self.ask(tool, **asked))
                reason = self.refused(tool, SWAP, **asked).split("\n")
                self.assertEqual(reason[0], REFUSED.replace("U1", "U2"))
                self.assertEqual(reason[1:], [f"{OTHER}: is not a version 1 manifest, "
                                              "and only version 1 has a bom to swap a part on"])

    def test_a_misspelt_swap_is_refused(self):
        for tool in TOOLS:
            for swap in ("U2", "=", " "):
                with self.subTest(tool=tool, swap=swap):
                    self.assertIn("a swap is REF=ALTERNATE", self.refused(tool, swap))
        # Whatever `project_ids` holds: the spelling is read before the projects are counted.
        for tool in LISTS:
            for named in ("", f"{PROJECT},{OTHER}"):
                with self.subTest(tool=tool, named=named):
                    self.assertIn("a swap is REF=ALTERNATE",
                                  self.refused(tool, "U2", project_ids=named))

    def test_a_swap_takes_exactly_one_project(self):
        shipped = len(list((ROOT / "data" / "projects").glob("*.json")))
        self.assertGreater(shipped, 1)
        one = ("a swap replaces a part in one project, so with `swap` `project_ids` "
               "has to name exactly one project: ")
        for tool in LISTS:
            with self.subTest(tool=tool):
                self.assertEqual(self.refused(tool, SWAP, project_ids=""),
                                 f"{one}left empty, it means all {shipped}")
                # The swap fits the first of the two, and is refused all the same.
                self.assertEqual(self.refused(tool, SWAP, project_ids=f"{PROJECT},{OTHER}"),
                                 f"{one}it names 2")
                self.assertEqual(self.refused(tool, SWAP, project_ids=" , "), f"{one}it names 0")
                # Named twice, it is one project.
                again = self.ask(tool, SWAP, project_ids=f"{PROJECT}, {PROJECT}")
                self.assertEqual(again["swap"], BLOCK)

    def test_left_empty_names_no_project_however_many_there_are(self):
        # In a catalogue of one project an empty `project_ids` chooses one, and names none.
        only = [project for project in advisor.load_projects(plan_build.CATALOGUE)
                if project["id"] == PROJECT]
        self.assertEqual(len(only), 1)
        with mock.patch.object(self.server.advisor, "load_projects", return_value=only):
            for tool in LISTS:
                with self.subTest(tool=tool):
                    self.assertNotIn("swap", self.ask(tool, project_ids=""))
                    for named in ("", "  "):
                        self.assertIn("has to name exactly one project: left empty",
                                      self.refused(tool, SWAP, project_ids=named))
                    self.assertEqual(self.ask(tool, SWAP, project_ids=PROJECT)["swap"], BLOCK)

    def test_an_unknown_project_is_refused_as_it_was(self):
        self.assertIn("unknown project 'nope'", self.refused("gaps", SWAP, project_id="nope"))
        # Before the swap is read at all.
        self.assertIn("unknown project 'nope'", self.refused("gaps", "U2", project_id="nope"))
        for tool in LISTS:
            with self.subTest(tool=tool):
                self.assertIn("unknown project(s): nope",
                              self.refused(tool, SWAP, project_ids=f"{PROJECT},nope"))
                self.assertIn("unknown project(s): nope",
                              self.refused(tool, "U2", project_ids="nope"))

    def test_nothing_is_written_and_no_connection_is_made(self):
        manifest = plan_build.catalogue_manifest(PROJECT)
        before = manifest.read_bytes()
        with writes_and_connections_refused():
            for tool in TOOLS:
                self.assertEqual(self.ask(tool, SWAP)["swap"], BLOCK)
                self.refused(tool, f"U1={SPARKFUN}")
        self.assertEqual(manifest.read_bytes(), before)


class SwappedProjectTests(SiblingsTestCase):
    """plan_build.swapped_project: the manifest the three answers are made for."""

    def test_it_is_the_manifest_swap_part_makes(self):
        path = plan_build.catalogue_manifest(PROJECT)
        text = path.read_text(encoding="utf-8")
        project, block = plan_build.swapped_project(PROJECT, "U2", SPARKFUN,
                                                    advisor.DEFAULT_PARTS)
        self.assertEqual(project, json.loads(
            swap_part.swap_text(path, text, "U2", SPARKFUN, advisor.DEFAULT_PARTS)))
        self.assertEqual(block, BLOCK)
        self.assertEqual(project["id"], PROJECT)
        parts = {line["ref"]: line["part_id"] for line in project["bom"]}
        shipped = {line["ref"]: line["part_id"] for line in json.loads(text)["bom"]}
        self.assertEqual((shipped["U2"], parts["U2"]), (ADAFRUIT, SPARKFUN))
        self.assertEqual(without(parts, "U2"), without(shipped, "U2"))
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_a_refused_swap_raises_with_the_reasons(self):
        with self.assertRaises(ValueError) as refused:
            plan_build.swapped_project(PROJECT, "U1", SPARKFUN, advisor.DEFAULT_PARTS)
        reason = str(refused.exception).split("\n")
        self.assertEqual(reason[0], REFUSED)
        self.assertTrue([line for line in reason[1:] if "lists no alternates" in line], reason)

    def test_an_unknown_project_raises(self):
        with self.assertRaisesRegex(ValueError, "unknown project 'nope'"):
            plan_build.swapped_project("nope", "U2", SPARKFUN, advisor.DEFAULT_PARTS)


class CommandLineTests(SiblingsTestCase):
    """`scripts/advisor.py --swap`: its `gaps`, `shopping-list` and `sourcing`
    answer for the swapped manifest as obc_mcp's three tools do."""

    # The command for each tool, as it is typed for PROJECT.
    COMMANDS = {
        "gaps": ("gaps", PROJECT),
        "shopping_list": ("shopping-list", "--for", PROJECT),
        "sourcing_export": ("sourcing", "--for", PROJECT, "--as-of", AS_OF,
                            "--max-age-days", str(MAX_AGE)),
    }
    ONE = "a swap replaces a part in one project, so with --swap --for has to name exactly one project: "

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = load_server()

    def run_main(self, *argv) -> tuple:
        """advisor.main() for `argv`: its exit code, and what it printed."""
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
        err = io.StringIO()
        with environment(**ENV), mock.patch.object(sys, "argv", ["advisor.py", *argv]), \
                mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            code = advisor.main()
            out.flush()
        return code, out.buffer.getvalue().decode("utf-8"), err.getvalue()

    def refused(self, *argv) -> list:
        """The lines a refused command gives its reason in. It exits 2 and
        prints no answer: one for the project as shipped would not say so."""
        code, printed, said = self.run_main(*argv)
        self.assertEqual((code, printed), (2, ""), said)
        return [line for line in said.split("\n") if line and not line.startswith("note: ")]

    def test_each_command_answers_as_its_tool_does(self):
        for tool, command in self.COMMANDS.items():
            with self.subTest(tool=tool):
                with environment(**ENV):
                    asked = getattr(self.server, tool)
                    shipped = asked(**asked_of(tool, ""))
                    swapped = asked(**asked_of(tool, SWAP))
                self.assertNotEqual(without(swapped, "swap"), shipped,
                                    "the swap has to change the answer")
                _, printed, _ = self.run_main(*command, "--json")
                self.assertEqual(json.loads(printed), without(shipped, "data_source"))
                _, printed, _ = self.run_main(*command, "--json", "--swap", SWAP)
                answer = json.loads(printed)
                self.assertEqual(answer["swap"], BLOCK)
                self.assertEqual(answer, without(swapped, "data_source"))

    def test_the_exit_code_stays_the_answers(self):
        # 1 says parts are missing, with a swap as without one; 2 is a refusal.
        for swap in ((), ("--swap", SWAP)):
            with self.subTest(swap=swap):
                code, printed, _ = self.run_main("gaps", PROJECT, "--json", *swap)
                self.assertFalse(json.loads(printed)["buildable"])
                self.assertEqual(code, 1)
                for tool in LISTS:
                    self.assertEqual(self.run_main(*self.COMMANDS[tool], *swap)[0], 0)

    def test_the_readable_text_says_what_it_was_made_for(self):
        line = sourcing.swap_line(BLOCK)
        for tool, command in self.COMMANDS.items():
            with self.subTest(tool=tool):
                self.assertNotIn(line, self.run_main(*command)[1])
                text = self.run_main(*command, "--swap", SWAP)[1].split("\n")
                self.assertEqual(text.count(line), 1, text[:6])
                if tool != "sourcing_export":   # its text has the line in its head (ADR-0041)
                    self.assertEqual(text[0], line)
                self.assertTrue([row for row in text if SPARKFUN in row and row != line])

    def test_a_swap_that_is_refused_is_refused_with_its_reasons(self):
        for tool, command in self.COMMANDS.items():
            with self.subTest(tool=tool):
                reason = self.refused(*command, "--swap", f"U1={SPARKFUN}")
                self.assertEqual(reason[0], REFUSED)
                self.assertTrue([line for line in reason[1:] if "lists no alternates" in line],
                                reason)
                bare = [OTHER if word == PROJECT else word for word in command]
                self.assertEqual(self.refused(*bare, "--swap", SWAP), [
                    REFUSED.replace("U1", "U2"),
                    f"{OTHER}: is not a version 1 manifest, "
                    "and only version 1 has a bom to swap a part on"])

    def test_a_misspelt_swap_is_refused(self):
        for tool, command in self.COMMANDS.items():
            for swap in ("U2", "=", " ", ""):
                with self.subTest(tool=tool, swap=swap):
                    [reason] = self.refused(*command, "--swap", swap)
                    self.assertTrue(reason.startswith("--swap: a swap is REF=ALTERNATE"), reason)
        # Whatever --for holds: the spelling is read before the projects are counted.
        for named in ((), ("--for", f"{PROJECT},{OTHER}")):
            with self.subTest(named=named):
                [reason] = self.refused("shopping-list", *named, "--swap", "U2")
                self.assertIn("a swap is REF=ALTERNATE", reason)

    def test_an_unknown_project_is_said_first(self):
        [reason] = self.refused("gaps", "nope", "--swap", "U2")
        self.assertTrue(reason.startswith("unknown project 'nope'. Known: "), reason)
        self.assertEqual(self.refused("shopping-list", "--for", "nope", "--swap", "U2"),
                         ["unknown project(s): nope"])

    def test_a_swap_takes_exactly_one_project(self):
        shipped = len(list((ROOT / "data" / "projects").glob("*.json")))
        self.assertGreater(shipped, 1)
        for tool in LISTS:
            command = [word for word in self.COMMANDS[tool] if word not in ("--for", PROJECT)]
            with self.subTest(tool=tool):
                for left_out in ((), ("--for", "")):
                    self.assertEqual(self.refused(*command, *left_out, "--swap", SWAP),
                                     [f"{self.ONE}left out, it means all {shipped}"])
                # The swap fits the first of the two, and is refused all the same.
                self.assertEqual(
                    self.refused(*command, "--for", f"{PROJECT},{OTHER}", "--swap", SWAP),
                    [f"{self.ONE}it names 2"])
                # The count is said before the swap is tried: a swap the first of
                # them refuses gets the count's refusal, not the swap's.
                for named in (("--for", f"{PROJECT},{OTHER}"), ()):
                    said = self.refused(*command, *named, "--swap", f"U1={SPARKFUN}")
                    self.assertEqual(len(said), 1, said)
                    self.assertTrue(said[0].startswith(self.ONE), said)
                # Named twice, it is one project.
                _, printed, _ = self.run_main(*command, "--for", f"{PROJECT}, {PROJECT}",
                                              "--swap", SWAP, "--json")
                self.assertEqual(json.loads(printed)["swap"], BLOCK)

    def test_left_out_names_no_project_however_many_there_are(self):
        # In a catalogue of one project, --for left out chooses one, and names none.
        only = [project for project in advisor.load_projects(plan_build.CATALOGUE)
                if project["id"] == PROJECT]
        self.assertEqual(len(only), 1)
        with mock.patch.object(advisor, "load_projects", return_value=only):
            self.assertEqual(self.refused("shopping-list", "--swap", SWAP),
                             [f"{self.ONE}left out, it means all 1"])

    def test_the_other_commands_refuse_a_swap(self):
        for command in ("what-can-i-build", "what-should-i-build", "inventory"):
            with self.subTest(command=command):
                self.assertEqual(self.run_main(command)[0], 0)
                self.assertEqual(self.refused(command, "--swap", SWAP), [
                    f"--swap is taken by gaps, shopping-list and sourcing, not by {command}"])

    def test_nothing_is_written_and_no_connection_is_made(self):
        manifest = plan_build.catalogue_manifest(PROJECT)
        before = manifest.read_bytes()
        with writes_and_connections_refused():
            for command in self.COMMANDS.values():
                self.assertIn(SPARKFUN, self.run_main(*command, "--swap", SWAP)[1])
                self.refused(*command, "--swap", f"U1={SPARKFUN}")
        self.assertEqual(manifest.read_bytes(), before)


@unittest.skipUnless(Client, "needs the MCP SDK, which CI's with-the-sdk job installs")
class AsTheCallerReadsThemTests(SiblingsTestCase):
    """The same through a client in the same process, as an assistant reads it.
    A refused swap's reasons are lines of one text: every line has to arrive
    (test_server_refusals says why an ordinary exception's would not)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from obc_mcp import server
        cls.server = server.server

    def call(self, tool: str, swap: str):
        async def call():
            async with Client(self.server) as client:
                return await client.call_tool(tool, asked_of(tool, swap))
        with environment(**ENV):
            answer = asyncio.run(call())
        return answer, "\n".join(getattr(item, "text", "") for item in answer.content)

    def test_a_refused_swap_arrives_with_every_reason(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                answer, text = self.call(tool, f"U1={SPARKFUN}")
                self.assertTrue(answer.is_error, answer)
                self.assertIn(REFUSED, text)
                self.assertIn("lists no alternates", text)

    def test_a_swap_reaches_the_tool(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                answer, text = self.call(tool, SWAP)
                self.assertFalse(answer.is_error, text)
                # The alternate's id is in an unswapped answer too, among the
                # line's alternates: only the block says that a swap was made.
                self.assertEqual(json.loads(text)["swap"], BLOCK)
                shipped, text = self.call(tool, "")
                self.assertFalse(shipped.is_error, text)
                self.assertNotIn("swap", json.loads(text))


if __name__ == "__main__":
    unittest.main()
