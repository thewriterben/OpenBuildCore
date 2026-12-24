#!/usr/bin/env python3
"""Tests for sourcing level 0 (ADR-0012): the shopping list as upload files.

What is pinned here is what the export may never do: name a source nobody
wrote down, read the clock, carry a price, or write a file.
"""
from __future__ import annotations

import builtins
import csv
import importlib.util
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
# What read_inventory returns for a version 0 file holding nothing: obc_mcp's _load
# passes it on whole.
HELD_NOTHING = {"schema_version": 0, "owned": {}, "probably_have": {}, "estimated": None,
                "unidentified": []}
sys.path.insert(0, str(ROOT / "scripts"))

import advisor  # noqa: E402
import sourcing  # noqa: E402

HAVE_REAL_REGISTRY = (advisor.DEFAULT_PARTS / "data").is_dir()

SENSOR = "electronic/sensor-a"
SENSOR_B = "electronic/sensor-b"
LEAD = "electronic/lead"
SCREEN = "electronic/screen"

# Words a price would arrive under, and the marks it would carry.
PRICED = re.compile(r"price|cost|currency|usd|eur|gbp|total|[$€£¥]", re.IGNORECASE)


def registry() -> dict:
    return {
        SENSOR: {"id": SENSOR, "name": "Sensor A breakout", "capabilities": [],
                 "part_kind": "module"},
        SENSOR_B: {"id": SENSOR_B, "name": "Sensor B breakout", "capabilities": [],
                   "part_kind": "module"},
        LEAD: {"id": LEAD, "name": "Four-way lead", "capabilities": []},
        SCREEN: {"id": SCREEN, "name": "Small screen", "capabilities": [],
                 "part_kind": "module"},
        "boards/any": {"id": "boards/any", "name": "Any board", "capabilities": ["wifi"]},
    }


def hint(source="acme", kind="maker-part-number", value="1234",
         checked_on="2026-12-01", region=None, lead_time_days=None) -> dict:
    return {"source": source, "kind": kind, "value": value, "checked_on": checked_on,
            "region": region, "lead_time_days": lead_time_days}


def line(ref, part_id, hints=None, alternates=None, optional=False, qty=1) -> dict:
    return {"ref": ref, "part_id": part_id, "qty": qty, "role": None,
            "alternates": alternates, "distributor_hints": hints, "optional": optional}


def project(bom, project_id="thing", requires=None) -> dict:
    if requires is None:
        needed: dict[str, int] = {}
        for entry in bom:
            if not entry["optional"]:
                needed[entry["part_id"]] = needed.get(entry["part_id"], 0) + entry["qty"]
        requires = [{"part_id": part_id, "qty": qty} for part_id, qty in needed.items()]
    return {"schema_version": 1, "id": project_id, "name": project_id.title(),
            "requires": requires, "bom": bom, "printed_parts": None}


def run(projects, as_of="2026-12-15", max_age_days=90, simultaneous=False,
        include_optional=False, owned=None, parts=None) -> dict:
    parts = registry() if parts is None else parts
    results = [advisor.evaluate(p, owned or {}, parts, None) for p in projects]
    return advisor.sourcing_export(results, projects, parts, simultaneous, as_of,
                                   max_age_days, include_optional)


def file_named(export, name) -> dict:
    return next(f for f in export["files"] if f["name"] == name)


def table(export, name) -> list:
    return list(csv.DictReader(io.StringIO(file_named(export, name)["content"])))


def line_for(export, requirement) -> dict:
    return next(entry for entry in export["lines"] if entry["requirement"] == requirement)


class SourceTests(unittest.TestCase):
    """A line names the source a person wrote down, or says there is none."""

    def test_a_hint_is_passed_on_as_written(self):
        written = hint(source="acme", value="AB-12", checked_on="2026-12-01",
                       region="us", lead_time_days=5)
        export = run([project([line("U1", SENSOR, [written])])])
        got = line_for(export, SENSOR)["hints"][0]
        self.assertEqual({key: got[key] for key in written}, written)
        self.assertEqual(got["age_days"], 14)
        self.assertEqual(got["refs"], ["thing:U1"])
        row = table(export, "shopping-list.csv")[0]
        self.assertEqual((row["source"], row["hint_value"], row["checked_on"],
                          row["region"], row["lead_time_days"]),
                         ("acme", "AB-12", "2026-12-01", "us", "5"))

    def test_a_line_with_no_hint_says_none_is_recorded(self):
        export = run([project([line("U1", SENSOR)])])
        entry = line_for(export, SENSOR)
        self.assertEqual(entry["hints"], [])
        self.assertIn("No source recorded", entry["note"])
        row = table(export, "shopping-list.csv")[0]
        self.assertEqual(row["source"], "none recorded")
        self.assertEqual((row["hint_value"], row["checked_on"], row["region"]), ("", "", ""))
        self.assertIn("source: NONE RECORDED",
                      file_named(export, "shopping-list.txt")["content"])
        self.assertEqual(export["counts"]["lines_without_source"], 1)
        self.assertEqual(export["left_out_of_distributor_files"],
                         [{"line": "need", "requirement": SENSOR,
                           "reason": "no source recorded"}])

    def test_a_null_region_and_lead_time_are_said_not_filled_in(self):
        export = run([project([line("U1", SENSOR, [hint()])])])
        row = table(export, "shopping-list.csv")[0]
        self.assertEqual((row["region"], row["lead_time_days"]),
                         ("none recorded", "none recorded"))
        text = file_named(export, "shopping-list.txt")["content"]
        self.assertIn("region: none recorded; lead time: none recorded", text)
        self.assertEqual(export["counts"]["hints_with_region"], 0)
        self.assertEqual(export["counts"]["hints_with_lead_time"], 0)

    def test_a_module_is_a_line_like_any_other_and_says_what_it_is(self):
        export = run([project([line("U1", SENSOR, [hint()]), line("W1", LEAD)])])
        self.assertEqual(line_for(export, SENSOR)["part_kind"], "module")
        self.assertIsNone(line_for(export, LEAD)["part_kind"])
        kinds = {row["requirement"]: row["part_kind"]
                 for row in table(export, "shopping-list.csv")}
        self.assertEqual(kinds, {SENSOR: "module", LEAD: ""})
        self.assertIn(f"{SENSOR}  [module]",
                      file_named(export, "shopping-list.txt")["content"])

    def test_an_alternate_is_named_without_borrowing_the_lines_hint(self):
        export = run([project([line("U1", SENSOR, [hint()], alternates=[SENSOR_B])])])
        entry = line_for(export, SENSOR)
        self.assertEqual(entry["alternates"],
                         [{"part_id": SENSOR_B, "name": "Sensor B breakout",
                           "allowed_by": ["thing"]}])
        self.assertIn("not for an alternate", entry["note"])
        self.assertEqual(table(export, "shopping-list.csv")[0]["alternates"], SENSOR_B)
        for name in ("digikey-bom.csv", "mouser-bom.csv"):
            self.assertNotIn(SENSOR_B, file_named(export, name)["content"])

    def test_the_same_hint_on_two_lines_is_one_hint(self):
        shared = hint()
        export = run([project([line("W1", LEAD, [shared]), line("W2", LEAD, [dict(shared)])])])
        entry = line_for(export, LEAD)
        self.assertEqual(len(entry["hints"]), 1)
        self.assertEqual(entry["hints"][0]["refs"], ["thing:W1", "thing:W2"])
        self.assertEqual(entry["qty"], 2)

    def test_a_capability_and_a_filament_class_have_no_source_to_name(self):
        loose = {"id": "loose", "name": "Loose",
                 "requires": [{"capability": "lora", "qty": 1}]}
        printed = project([], project_id="printed")
        printed["printed_parts"] = [{
            "ref": "P1", "name": "Case", "model": None, "params": None,
            "file": "case.3mf", "material": "petg", "color": None, "qty": 1,
            "size_mm": None, "min_feature_mm": None, "orientation": None}]
        export = run([loose, printed])
        self.assertEqual({entry["line"] for entry in export["lines"]}, {"need", "filament"})
        self.assertTrue(all(not entry["hints"] for entry in export["lines"]))
        self.assertEqual(sorted(left["reason"]
                                for left in export["left_out_of_distributor_files"]),
                         ["a capability, with no part chosen",
                          "a filament class, with no amount and no source"])
        self.assertEqual(file_named(export, "digikey-bom.csv")["rows"], 0)


class AgeTests(unittest.TestCase):
    """Age is counted to a stated date. The rule for the flag is one function."""

    def flagged(self, word):
        return mock.patch.object(sourcing, "hint_freshness", return_value=word)

    def test_age_is_counted_from_checked_on_to_as_of(self):
        seen = []

        def rule(age_days, max_age_days):
            seen.append((age_days, max_age_days))
            return "fresh"

        with mock.patch.object(sourcing, "hint_freshness", side_effect=rule):
            export = run([project([line("U1", SENSOR, [hint(checked_on="2026-11-15")])])],
                         as_of="2026-12-15", max_age_days=7)
        self.assertEqual(seen, [(30, 7)])
        self.assertEqual(line_for(export, SENSOR)["hints"][0]["age_days"], 30)
        self.assertEqual((export["as_of"], export["max_age_days"]), ("2026-12-15", 7))

    def test_an_old_hint_is_flagged(self):
        old = hint(checked_on="2026-01-01", lead_time_days=3)
        export = run([project([line("U1", SENSOR, [old])])], max_age_days=30)
        got = line_for(export, SENSOR)["hints"][0]
        self.assertEqual(got["age_days"], 348)
        self.assertEqual(got["freshness"], "stale")
        self.assertEqual(table(export, "shopping-list.csv")[0]["freshness"], "stale")
        self.assertIn("[STALE]", file_named(export, "shopping-list.txt")["content"])
        self.assertEqual(export["counts"]["hints_not_fresh"], 1)

    def test_a_recent_hint_is_not_flagged(self):
        export = run([project([line("U1", SENSOR, [hint(checked_on="2026-12-14")])])],
                     max_age_days=30)
        self.assertEqual(line_for(export, SENSOR)["hints"][0]["freshness"], "fresh")
        self.assertEqual(export["counts"]["hints_not_fresh"], 0)
        self.assertNotIn("[", file_named(export, "shopping-list.txt")["content"]
                         .split("source:")[1].split("\n")[0])

    def test_the_rule_at_its_edges(self):
        for age, limit, word in ((0, 0, "fresh"), (1, 0, "stale"), (30, 30, "fresh"),
                                 (31, 30, "stale"), (-1, 30, "postdated"),
                                 (-1, 0, "postdated"), (0, 30, "fresh")):
            with self.subTest(age_days=age, max_age_days=limit):
                self.assertEqual(sourcing.hint_freshness(age, limit), word)

    def test_a_hint_exactly_at_the_stated_age_is_still_fresh(self):
        at_limit = hint(value="AT-30", checked_on="2026-11-15")
        export = run([project([line("U1", SENSOR, [at_limit])])], max_age_days=30)
        self.assertEqual(line_for(export, SENSOR)["hints"][0]["freshness"], "fresh")
        self.assertEqual(file_named(export, "mouser-bom.csv")["rows"], 1)
        export = run([project([line("U1", SENSOR, [at_limit])])], max_age_days=29)
        self.assertEqual(line_for(export, SENSOR)["hints"][0]["freshness"], "stale")
        self.assertEqual(file_named(export, "mouser-bom.csv")["rows"], 0)

    def test_a_hint_dated_after_as_of_is_told_apart_and_not_trusted(self):
        ahead = hint(checked_on="2027-12-13")
        export = run([project([line("U1", SENSOR, [ahead])])])
        got = line_for(export, SENSOR)["hints"][0]
        self.assertEqual((got["age_days"], got["freshness"]), (-363, "postdated"))
        self.assertIn("[POSTDATED]", file_named(export, "shopping-list.txt")["content"])
        self.assertEqual(export["counts"]["hints_not_fresh"], 1)
        self.assertEqual(file_named(export, "digikey-bom.csv")["rows"], 0)

    def test_a_flagged_hint_keeps_its_line_and_leaves_the_upload_files(self):
        with self.flagged("stale"):
            export = run([project([line("U1", SENSOR, [hint(lead_time_days=3)])])])
        row = table(export, "shopping-list.csv")[0]
        self.assertEqual((row["hint_value"], row["lead_time_days"], row["freshness"]),
                         ("1234", "3", "stale"))
        self.assertEqual(file_named(export, "digikey-bom.csv")["rows"], 0)
        self.assertEqual(export["left_out_of_distributor_files"][0]["reason"],
                         "every maker's part number recorded for it is flagged for age")

    def test_a_fresh_number_is_picked_over_a_flagged_one(self):
        def rule(age_days, max_age_days):
            return "fresh" if age_days <= max_age_days else "stale"

        hints = [hint(value="OLD-1", checked_on="2026-01-01"),
                 hint(value="NEW-1", checked_on="2026-12-10")]
        with mock.patch.object(sourcing, "hint_freshness", side_effect=rule):
            export = run([project([line("U1", SENSOR, hints)])], max_age_days=30)
        self.assertEqual([row["Manufacturer Part Number"]
                          for row in table(export, "mouser-bom.csv")], ["NEW-1"])

    def test_the_clock_is_never_read(self):
        class Clock(sourcing.datetime.date):
            @classmethod
            def today(cls):
                raise AssertionError("the export read the clock")

        frozen = mock.Mock(wraps=sourcing.datetime)
        frozen.date = Clock
        frozen.datetime.now.side_effect = AssertionError("the export read the clock")
        with mock.patch.object(sourcing, "datetime", frozen), \
                mock.patch("time.time", side_effect=AssertionError("the export read the clock")):
            first = run([project([line("U1", SENSOR, [hint()])])])
        self.assertEqual(first, run([project([line("U1", SENSOR, [hint()])])]))

    def test_as_of_and_max_age_days_are_stated_or_refused(self):
        thing = [project([line("U1", SENSOR, [hint()])])]
        for bad in ("", "today", "2026-2-3", "2026-02-30", "15/12/2026", None, 20261215):
            with self.subTest(as_of=bad), self.assertRaises(ValueError):
                run(thing, as_of=bad)
        for bad in (-1, 1.5, "30", None, True):
            with self.subTest(max_age_days=bad), self.assertRaises(ValueError):
                run(thing, max_age_days=bad)


class DistributorFileTests(unittest.TestCase):

    def test_a_file_per_distributor_holds_the_numbered_parts(self):
        export = run([project([
            line("U1", SENSOR, [hint(source="acme", value="AB-12")], qty=2),
            line("W1", LEAD, [hint(source="shop", kind="listing-name", value="A 100 mm lead")]),
        ])])
        names = [f["name"] for f in export["files"]]
        self.assertEqual(names, ["shopping-list.csv", "shopping-list.txt",
                                 "digikey-bom.csv", "mouser-bom.csv"])
        self.assertEqual(table(export, "digikey-bom.csv"), [{
            "Manufacturer Part Number": "AB-12", "Quantity": "2", "Manufacturer": "acme",
            "Customer Reference": SENSOR, "Description": "Sensor A breakout"}])
        self.assertEqual(table(export, "mouser-bom.csv"), [{
            "Manufacturer Part Number": "AB-12", "Quantity": "2", "Manufacturer": "acme",
            "Customer Part Number": SENSOR, "Description": "Sensor A breakout"}])
        self.assertEqual(export["left_out_of_distributor_files"],
                         [{"line": "need", "requirement": LEAD,
                           "reason": "no maker's part number recorded"}])
        for name in ("digikey-bom.csv", "mouser-bom.csv"):
            entry = file_named(export, name)
            self.assertEqual((entry["rows"], entry["warnings"], entry["map_columns_by_hand"]),
                             (1, [], True))

    def test_an_optional_line_stays_out_unless_asked_for(self):
        things = [project([line("U1", SENSOR, [hint()]),
                           line("U2", SCREEN, [hint(value="77")], optional=True)])]
        export = run(things)
        self.assertEqual(line_for(export, SCREEN)["line"], "optional")
        self.assertEqual([row["Customer Reference"] for row in table(export, "digikey-bom.csv")],
                         [SENSOR])
        self.assertIn({"line": "optional", "requirement": SCREEN,
                       "reason": "optional; pass include_optional to add it"},
                      export["left_out_of_distributor_files"])
        asked = run(things, include_optional=True)
        self.assertEqual([row["Customer Reference"] for row in table(asked, "digikey-bom.csv")],
                         [SENSOR, SCREEN])

    def test_quantity_follows_the_shopping_lists_basis(self):
        things = [project([line("U1", SENSOR, [hint()], qty=2)], project_id="one"),
                  project([line("U1", SENSOR, [hint()], qty=3)], project_id="two")]
        apart = run(things)
        together = run(things, simultaneous=True)
        self.assertEqual((apart["basis"], table(apart, "mouser-bom.csv")[0]["Quantity"]),
                         ("sequential", "3"))
        self.assertEqual((together["basis"], table(together, "mouser-bom.csv")[0]["Quantity"]),
                         ("simultaneous", "5"))

    def test_what_is_owned_is_not_bought(self):
        export = run([project([line("U1", SENSOR, [hint()]), line("W1", LEAD, [hint()])])],
                     owned={SENSOR: 1})
        self.assertEqual([entry["requirement"] for entry in export["lines"]], [LEAD])

    def test_a_list_over_a_stated_limit_is_warned_about_not_cut(self):
        parts = {f"electronic/p{n}": {"id": f"electronic/p{n}", "name": f"Part {n}",
                                      "capabilities": []} for n in range(1001)}
        bom = [line(f"U{n}", part_id, [hint(value=f"N{n}")])
               for n, part_id in enumerate(parts)]
        export = run([project(bom)], parts=parts)
        digikey = file_named(export, "digikey-bom.csv")
        self.assertEqual(digikey["rows"], 1001)
        self.assertEqual(len(digikey["warnings"]), 1)
        self.assertIn("1001 rows", digikey["warnings"][0])
        self.assertEqual(file_named(export, "mouser-bom.csv")["warnings"], [])

    def test_a_cell_a_spreadsheet_would_run_is_refused_not_cleaned(self):
        for value in ("=1+1", "+1", "-1", "@SUM(A1)", "two\nlines", "tab\there"):
            with self.subTest(value=value), self.assertRaises(ValueError) as caught:
                run([project([line("U1", SENSOR, [hint(kind="listing-name", value=value)])])])
            self.assertIn("refused, not cleaned", str(caught.exception))

    def test_csv_lines_end_the_way_csv_says(self):
        export = run([project([line("U1", SENSOR, [hint()])])])
        for name in ("shopping-list.csv", "digikey-bom.csv", "mouser-bom.csv"):
            content = file_named(export, name)["content"]
            self.assertTrue(content.endswith("\r\n"))
            self.assertEqual(content.count("\n"), content.count("\r\n"))


class ReadOnlyTests(unittest.TestCase):

    def things(self):
        return [project([line("U1", SENSOR, [hint(lead_time_days=4, region="us")],
                              alternates=[SENSOR_B]),
                         line("W1", LEAD),
                         line("U2", SCREEN, [hint(value="77")], optional=True)])]

    def test_nothing_priced_appears_in_any_output(self):
        export = run(self.things(), include_optional=True)

        def keys(value):
            if isinstance(value, dict):
                for key, inner in value.items():
                    yield key
                    yield from keys(inner)
            elif isinstance(value, list):
                for inner in value:
                    yield from keys(inner)

        self.assertEqual([key for key in keys(export) if PRICED.search(key)], [])
        for entry in export["files"]:
            if entry["media_type"] == "text/csv":
                header = entry["content"].split("\r\n", 1)[0]
                self.assertIsNone(PRICED.search(header), entry["name"])
            self.assertIsNone(re.search(r"[$€£¥]", entry["content"]), entry["name"])
        self.assertIn("Nothing here is a price",
                      file_named(export, "shopping-list.txt")["content"])

    def test_no_file_is_opened_and_no_socket_made(self):
        things = self.things()
        parts = registry()
        results = [advisor.evaluate(p, {}, parts, None) for p in things]
        refuse = AssertionError("the export opened a file or a connection")
        with mock.patch.object(builtins, "open", side_effect=refuse), \
                mock.patch("socket.socket", side_effect=refuse), \
                mock.patch("os.open", side_effect=refuse):
            export = advisor.sourcing_export(results, things, parts, False,
                                             "2026-12-15", 90)
        self.assertEqual(len(export["files"]), 4)

    def test_the_same_inputs_give_the_same_files(self):
        first = json.dumps(run(self.things()), sort_keys=True)
        self.assertEqual(first, json.dumps(run(self.things()), sort_keys=True))

    def test_the_manifests_are_not_changed(self):
        things = self.things()
        before = json.dumps(things, sort_keys=True)
        run(things, include_optional=True)
        self.assertEqual(json.dumps(things, sort_keys=True), before)


@unittest.skipUnless(HAVE_REAL_REGISTRY, "needs the OpenPartsCore checkout beside this one")
class CatalogueTests(unittest.TestCase):
    """The real projects, against the real registry and the example inventory."""

    @classmethod
    def setUpClass(cls):
        cls.registry = advisor.load_registry(advisor.DEFAULT_PARTS)
        cls.projects = advisor.load_projects(ROOT / "data" / "projects")
        cls.owned = advisor.load_inventory(advisor.DEFAULT_INVENTORY, cls.registry)

    def export(self, projects, owned=None, **options):
        results = [advisor.evaluate(p, self.owned if owned is None else owned,
                                    self.registry, None) for p in projects]
        return advisor.sourcing_export(results, projects, self.registry,
                                       options.get("simultaneous", False), "2026-12-15", 90,
                                       options.get("include_optional", False))

    def test_every_example_project_exports(self):
        self.assertGreaterEqual(len(self.projects), 11)
        for one in self.projects:
            for owned in (None, {}):
                with self.subTest(project=one["id"], nothing_owned=owned is not None):
                    export = self.export([one], owned=owned)
                    self.assertEqual([f["name"] for f in export["files"]],
                                     ["shopping-list.csv", "shopping-list.txt",
                                      "digikey-bom.csv", "mouser-bom.csv"])
                    listed = table(export, "shopping-list.csv")
                    self.assertGreaterEqual(len(listed), len(export["lines"]))
                    for row in listed:
                        self.assertTrue(row["source"])
        both = self.export(self.projects, owned={}, simultaneous=True, include_optional=True)
        self.assertGreater(both["counts"]["lines"], 0)

    def test_the_modules_project_passes_on_its_three_numbered_hints(self):
        one = next(p for p in self.projects if p["id"] == "env-monitor-modules")
        export = self.export([one], owned={}, include_optional=True)
        written = [(h["source"], h["kind"], h["value"], h["checked_on"])
                   for entry in one["bom"] for h in entry["distributor_hints"] or []]
        passed_on = [(h["source"], h["kind"], h["value"], h["checked_on"])
                     for entry in export["lines"] for h in entry["hints"]]
        self.assertEqual(sorted(passed_on), sorted(written))
        self.assertEqual(export["counts"]["hints_with_region"], 0)
        self.assertEqual(export["counts"]["hints_with_lead_time"], 0)
        numbers = sorted(row["Manufacturer Part Number"]
                         for row in table(export, "digikey-bom.csv"))
        self.assertEqual(numbers, sorted(value for _, kind, value, _ in written
                                         if kind == "maker-part-number"))
        modules = [entry for entry in export["lines"] if entry["part_kind"] == "module"]
        self.assertEqual(len(modules), 2)


@unittest.skipUnless(HAVE_REAL_REGISTRY, "needs the OpenPartsCore checkout beside this one")
class CommandLineTests(unittest.TestCase):

    def run_main(self, *argv):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
        err = io.StringIO()
        with mock.patch.object(sys, "argv", ["advisor.py", *argv]), \
                mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            code = advisor.main()
            out.flush()
        return code, out.buffer.getvalue().decode("utf-8"), err.getvalue()

    def test_the_command_prints_text_json_or_one_file(self):
        base = ("sourcing", "--for", "env-monitor-modules", "--as-of", "2026-12-15",
                "--max-age-days", "90")
        code, text, _ = self.run_main(*base)
        self.assertEqual(code, 0)
        self.assertIn("Sourcing, level 0", text)
        code, as_json, _ = self.run_main(*base, "--json")
        self.assertEqual((code, json.loads(as_json)["level"]), (0, 0))
        code, one, _ = self.run_main(*base, "--file", "mouser-bom.csv")
        self.assertEqual(code, 0)
        self.assertTrue(one.startswith("Manufacturer Part Number,Quantity,"))
        self.assertEqual(one.count("\n"), one.count("\r\n"))
        code, _, err = self.run_main(*base, "--file", "nothing.csv")
        self.assertEqual(code, 2)
        self.assertIn("unknown file", err)

    def test_the_command_does_not_guess_the_date_or_the_age(self):
        for argv in (("sourcing",), ("sourcing", "--as-of", "2026-12-15"),
                     ("sourcing", "--max-age-days", "30")):
            with self.subTest(argv=argv):
                code, out, err = self.run_main(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("neither is guessed", err)


@unittest.skipUnless(importlib.util.find_spec("mcp"),
                     "needs the MCP SDK, which CI's with-the-sdk job installs")
class McpSourcingTests(unittest.TestCase):

    def test_the_tool_returns_the_files_and_refuses_an_unknown_project(self):
        sys.path.insert(0, str(ROOT))
        from obc_mcp import server
        thing = project([line("U1", SENSOR, [hint()])])
        with mock.patch.object(server, "_load", return_value=(registry(), HELD_NOTHING, [thing])), \
                mock.patch.object(server, "_machines_or_none", return_value=None):
            export = server.sourcing_export(as_of="2026-12-15", max_age_days=90)
            with self.assertRaises(server.ToolError):
                server.sourcing_export(as_of="2026-12-15", max_age_days=90,
                                       project_ids="nope")
        self.assertEqual([f["name"] for f in export["files"]],
                         ["shopping-list.csv", "shopping-list.txt",
                          "digikey-bom.csv", "mouser-bom.csv"])
        self.assertEqual(export["counts"]["distributor_rows"], 1)


if __name__ == "__main__":
    unittest.main()
