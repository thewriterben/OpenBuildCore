"""What should I build? The ranking of evaluated projects (ADR-0033)."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import advisor  # noqa: E402
from test_matcher_estimates import (  # noqa: E402
    A, B, COUNTED, REGISTRY, WEIGHED, line, project, write_inventory)
from test_store import environment, load_server  # noqa: E402

HAVE_REAL_REGISTRY = (advisor.DEFAULT_PARTS / "data").is_dir()

ENTRY_KEYS = {"rank", "project", "name", "status", "lines_missing", "units_short",
              "inventory_lines_used"}


def held(*part_ids):
    """A satisfied need, taking one of each part."""
    return {"allocated": [{"part_id": pid, "qty": 1} for pid in part_ids]}


def gap(qty_short, *part_ids):
    """A gap short `qty_short` units, having taken one of each part."""
    return {"allocated": [{"part_id": pid, "qty": 1} for pid in part_ids],
            "qty_short": qty_short}


def result(project, *, buildable=None, makeable=True, satisfied=(), gaps=(),
           filament=(), optional=()):
    """An `evaluate` result holding what `rank` reads. `buildable` follows
    the gaps and filament unless stated."""
    filament = [{"status": status} for status in filament]
    if buildable is None:
        buildable = not gaps and all(f["status"] != "missing" for f in filament)
    return {
        "project": project, "name": f"Project {project}",
        "buildable": buildable, "makeable": makeable,
        "satisfied": list(satisfied), "gaps": list(gaps),
        "fabricate": [], "filament": filament, "optional": list(optional),
    }


def order(results):
    return [entry["project"] for entry in advisor.rank(results)]


class EntryTests(unittest.TestCase):

    def test_lines_missing_counts_the_gaps_and_each_filament_class_with_no_spool(self):
        entry = advisor.rank_entry(result(
            "p", gaps=[gap(1), gap(5)], filament=["missing", "held", "unstated", "missing"]))
        self.assertEqual(entry["lines_missing"], 4)

    def test_units_short_adds_the_gaps_units_and_nothing_for_filament(self):
        entry = advisor.rank_entry(result(
            "p", gaps=[gap(2), gap(17)], filament=["missing"]))
        self.assertEqual(entry["units_short"], 19)

    def test_inventory_lines_used_counts_each_part_the_needs_take_once(self):
        entry = advisor.rank_entry(result(
            "p", satisfied=[held("a", "b"), held("a")], gaps=[gap(1, "c")],
            optional=[{"allocated": [{"part_id": "d", "qty": 1}], "qty_short": 0}]))
        # a, b and c; d is an optional line's, and an optional line never decides a build.
        self.assertEqual(entry["inventory_lines_used"], 3)

    def test_without_an_estimate_key_an_entry_holds_the_values_it_is_sorted_by_only(self):
        entry = advisor.rank([result("p", gaps=[gap(3, "a")])])[0]
        self.assertEqual(set(entry), ENTRY_KEYS)
        self.assertEqual(entry, {
            "rank": 1, "project": "p", "name": "Project p", "status": "MISSING PARTS",
            "lines_missing": 1, "units_short": 3, "inventory_lines_used": 1})


def estimating(rests, *args, **kwargs):
    """`result`, as a version 1 inventory gives it: with `rests_on_estimate`."""
    return dict(result(*args, **kwargs), rests_on_estimate=rests)


class EstimateTests(unittest.TestCase):

    def test_the_entry_copies_rests_on_estimate_from_the_result(self):
        for rests in (True, False):
            entry = advisor.rank([estimating(rests, "p", satisfied=[held("a")])])[0]
            self.assertEqual(set(entry), ENTRY_KEYS | {"rests_on_estimate"})
            self.assertIs(entry["rests_on_estimate"], rests)

    def test_an_estimate_does_not_move_a_project(self):
        # Equal in every value ranked by, so the project id decides either way round.
        for first, second in ((True, False), (False, True)):
            results = [estimating(second, "b-project", satisfied=[held("a")]),
                       estimating(first, "a-project", satisfied=[held("a")])]
            self.assertEqual(order(results), ["a-project", "b-project"])
        self.assertEqual(
            order([estimating(True, "ready", satisfied=[held("a")]),
                   estimating(False, "short", gaps=[gap(1)])]),
            ["ready", "short"])

    def test_a_version_1_inventory_carries_through_to_the_ranking(self):
        with tempfile.TemporaryDirectory() as folder:
            held_v1 = advisor.read_inventory(
                write_inventory(Path(folder), line(A, 2), line(B, 1, WEIGHED)), REGISTRY)
        projects = [project([{"part_id": A, "qty": 2}], project_id="counted"),
                    project([{"part_id": B, "qty": 1}], project_id="weighed")]
        results = [advisor.evaluate(p, held_v1["owned"], REGISTRY, None,
                                    **advisor.matcher_inputs(held_v1)) for p in projects]
        self.assertEqual({e["project"]: e["rests_on_estimate"] for e in advisor.rank(results)},
                         {"counted": False, "weighed": True})


class TextTests(unittest.TestCase):

    def test_each_entry_prints_its_rank_status_and_values_in_their_places(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            advisor.render_ranking(advisor.rank([
                result("near", gaps=[gap(4, "a")], filament=["missing"]),
                result("ready", satisfied=[held("a", "b")]),
            ]))
        self.assertEqual(out.getvalue().splitlines(), [
            "  1. [BUILDABLE] ready  (Project ready)",
            "       missing 0 line(s), 0 unit(s) short; uses 2 inventory line(s)",
            "  2. [MISSING PARTS] near  (Project near)",
            "       missing 2 line(s), 4 unit(s) short; uses 1 inventory line(s)",
        ])

    def test_a_project_resting_on_an_estimate_gets_a_third_line_in_renders_words(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            advisor.render_ranking(advisor.rank([
                estimating(True, "ready", satisfied=[held("a")]),
                estimating(True, "no-machine", makeable=False, satisfied=[held("a")]),
                estimating(True, "short", gaps=[gap(1, "a")]),
                estimating(False, "counted", gaps=[gap(2)]),
                estimating(True, "blocked", makeable=False, gaps=[gap(1, "a")]),
            ]))
        lines = out.getvalue().splitlines()
        self.assertEqual(lines, [
            "  1. [BUILDABLE] ready  (Project ready)",
            "       missing 0 line(s), 0 unit(s) short; uses 1 inventory line(s)",
            "       buildable if the estimates hold: some of the units it uses are an "
            "estimate, not a count",
            "  2. [MISSING PARTS] short  (Project short)",
            "       missing 1 line(s), 1 unit(s) short; uses 1 inventory line(s)",
            "       some of the units it uses are an estimate, not a count",
            "  3. [MISSING PARTS] counted  (Project counted)",
            "       missing 1 line(s), 2 unit(s) short; uses 0 inventory line(s)",
            "  4. [NO MACHINE] no-machine  (Project no-machine)",
            "       missing 0 line(s), 0 unit(s) short; uses 1 inventory line(s)",
            "       buildable if the estimates hold: some of the units it uses are an "
            "estimate, not a count",
            "  5. [BLOCKED] blocked  (Project blocked)",
            "       missing 1 line(s), 1 unit(s) short; uses 1 inventory line(s)",
            "       some of the units it uses are an estimate, not a count",
        ])
        # The same words `render` prints for the result.
        self.assertEqual(lines[2].strip(), advisor.estimate_verdict({"buildable": True}))
        self.assertEqual(lines[5].strip(), advisor.estimate_verdict({"buildable": False}))

    def test_a_missing_spool_alone_makes_the_line_say_not_buildable(self):
        # No gap and no unit short: only the filament holds it up, so it is not buildable.
        entries = advisor.rank([estimating(True, "spool", satisfied=[held("a")],
                                           filament=["missing"])])
        self.assertEqual((entries[0]["status"], entries[0]["units_short"]), ("MISSING PARTS", 0))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            advisor.render_ranking(entries)
        self.assertEqual(out.getvalue().splitlines()[2].strip(),
                         advisor.estimate_verdict({"buildable": False}))


class OrderTests(unittest.TestCase):

    def test_the_groups_come_in_order_whatever_the_counts(self):
        # Each later group has the better counts, so only the group can put it lower.
        results = [
            result("blocked", makeable=False, gaps=[gap(1)]),
            result("no-machine", makeable=False, satisfied=[held("a", "b", "c")]),
            result("missing", gaps=[gap(1)], satisfied=[held("a", "b", "c")]),
            result("unknown", makeable=None, satisfied=[held("a", "b")]),
            result("ready", satisfied=[held("a")]),
        ]
        self.assertEqual(order(results),
                         ["ready", "unknown", "missing", "no-machine", "blocked"])

    def test_a_missing_machine_ranks_below_a_project_far_short_of_parts(self):
        results = [
            result("no-machine", makeable=False),
            result("far-short", gaps=[gap(17)] * 9),
        ]
        self.assertEqual(order(results), ["far-short", "no-machine"])

    def test_a_missing_filament_is_a_line_missing(self):
        results = [
            result("two-gaps", gaps=[gap(1), gap(1)]),
            result("no-spool", filament=["missing"]),
        ]
        self.assertEqual(order(results), ["no-spool", "two-gaps"])

    def test_fewer_lines_missing_beats_fewer_units_short(self):
        results = [
            result("three-parts", gaps=[gap(1), gap(1), gap(1)]),
            result("one-bulk-part", gaps=[gap(40)]),
        ]
        self.assertEqual(order(results), ["one-bulk-part", "three-parts"])

    def test_with_lines_level_fewer_units_short_beats_more_inventory_used(self):
        results = [
            result("uses-more", gaps=[gap(2)], satisfied=[held("a", "b", "c")]),
            result("shorter", gaps=[gap(1)]),
        ]
        self.assertEqual(order(results), ["shorter", "uses-more"])

    def test_with_missing_level_more_inventory_used_comes_first(self):
        results = [
            result("uses-one", satisfied=[held("a")]),
            result("uses-three", satisfied=[held("a", "b", "c")]),
        ]
        self.assertEqual(order(results), ["uses-three", "uses-one"])

    def test_with_every_count_level_the_project_id_decides(self):
        results = [result("b-project"), result("a-project")]
        self.assertEqual(order(results), ["a-project", "b-project"])

    def test_ranks_count_from_one_and_the_input_order_does_not_matter(self):
        results = [result("c", gaps=[gap(1)]), result("a"), result("b", makeable=None)]
        ranking = advisor.rank(results)
        self.assertEqual([e["rank"] for e in ranking], [1, 2, 3])
        self.assertEqual(ranking, advisor.rank(list(reversed(results))))

    def test_nothing_to_rank_is_an_empty_ranking(self):
        self.assertEqual(advisor.rank([]), [])


def run_advisor(*argv):
    """advisor.main() on the shipped example data, as the command line runs it."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", ["advisor.py", *argv]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            environment():
        code = advisor.main()
    return code, out.getvalue()


SHIPPED_ORDER = [
    "env-monitor", "camera-trap", "macro-keypad",
    "webcam-stand", "lora-relay", "two-node-mesh",
    "desk-air-quality", "bird-feeder-cam", "env-monitor-modules",
    "soil-moisture-nodes", "scan-bench",
]


@unittest.skipUnless(HAVE_REAL_REGISTRY, "OpenPartsCore is not checked out beside OpenBuildCore")
class ShippedDataTests(unittest.TestCase):

    def test_the_command_ranks_the_shipped_catalogue(self):
        code, out = run_advisor("what-should-i-build", "--json")
        self.assertEqual(code, 0)
        ranking = json.loads(out)
        self.assertEqual([e["project"] for e in ranking], SHIPPED_ORDER)
        by_id = {e["project"]: e for e in ranking}
        self.assertEqual(
            {k: by_id["webcam-stand"][k] for k in ("lines_missing", "units_short")},
            {"lines_missing": 1, "units_short": 0})
        self.assertEqual(
            {k: by_id["scan-bench"][k]
             for k in ("lines_missing", "units_short", "inventory_lines_used")},
            {"lines_missing": 9, "units_short": 40, "inventory_lines_used": 0})

    def test_the_text_puts_one_project_on_each_numbered_line(self):
        code, out = run_advisor("what-should-i-build")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "  1. [BUILDABLE] env-monitor  "
                                   "(Environmental monitor with local display)")
        self.assertEqual(lines[1].strip(),
                         "missing 0 line(s), 0 unit(s) short; uses 5 inventory line(s)")
        self.assertEqual(lines[7].strip(),
                         "missing 1 line(s), 0 unit(s) short; uses 0 inventory line(s)")
        self.assertEqual(len(lines), 2 * len(SHIPPED_ORDER))
        self.assertNotIn("estimate", out)

    def test_the_shipped_version_0_inventory_gives_no_estimate_key(self):
        code, out = run_advisor("what-should-i-build", "--json")
        self.assertEqual(code, 0)
        for entry in json.loads(out):
            self.assertEqual(set(entry), ENTRY_KEYS)

    def test_a_version_1_inventory_reaches_the_command_and_the_mcp_ranking(self):
        # The shipped drawer as a version 1 inventory, the BME280 weighed and the rest counted.
        example = json.loads(advisor.DEFAULT_INVENTORY.read_text(encoding="utf-8"))
        items = [line(i["part_id"], i["qty"],
                      WEIGHED if i["part_id"] == "electronic/bme280" else COUNTED)
                 for i in example["items"]]
        with tempfile.TemporaryDirectory() as folder:
            path = write_inventory(Path(folder), *items)
            # run_advisor clears the store's variables, so the command is given the file.
            code, out = run_advisor("what-should-i-build", "--json", "--inventory", str(path))
            _, text = run_advisor("what-should-i-build", "--inventory", str(path))
            _, evaluated = run_advisor("what-can-i-build", "--json", "--inventory", str(path))
            server = load_server()
            with environment(OBC_INVENTORY=path):
                answer = server.what_can_i_build()
        self.assertEqual(code, 0)
        ranking = json.loads(out)
        self.assertEqual([e["project"] for e in ranking], SHIPPED_ORDER)
        uses_bme280 = {r["project"] for r in json.loads(evaluated)
                       for record in r["satisfied"] + r["gaps"] for a in record["allocated"]
                       if a["part_id"] == "electronic/bme280"}
        self.assertIn("env-monitor", uses_bme280)
        self.assertEqual({e["project"]: e["rests_on_estimate"] for e in ranking},
                         {p: p in uses_bme280 for p in SHIPPED_ORDER})
        self.assertEqual(answer["ranking"], ranking)
        lines = text.splitlines()
        self.assertEqual(lines[2].strip(), advisor.estimate_verdict({"buildable": True}))
        self.assertEqual(len(lines), 2 * len(SHIPPED_ORDER) + len(uses_bme280))

    def test_what_can_i_build_is_unchanged(self):
        code, out = run_advisor("what-can-i-build", "--json")
        self.assertEqual(code, 0)
        self.assertIsInstance(json.loads(out), list)

    def test_the_mcp_answer_carries_the_ranking_beside_the_results(self):
        server = load_server()
        with environment():
            answer = server.what_can_i_build()
        self.assertEqual(set(answer), {"data_source", "results", "ranking"})
        self.assertEqual(answer["ranking"], advisor.rank(answer["results"]))
        self.assertEqual([e["project"] for e in answer["ranking"]], SHIPPED_ORDER)


if __name__ == "__main__":
    unittest.main()
