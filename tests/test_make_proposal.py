"""Making an inventory proposal from lines a person types (ADR-0019).

`scripts/make_proposal.py` turns typed lines (add, count, remove) into a
version 1 proposal. These tests hold it to four things. What it writes is a
proposal the preview takes, the same bytes for the same input. A wrong line is
refused by its line number, and then nothing is written. It writes `--out`
and nothing else, and never inside a store: an audit hook lists every file
opened to write. And a count is a number counted: an estimate is refused.
An add of a part already held at the same place is refused in favour of a
count (Benji's "Same-place").
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path, PurePosixPath
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import advisor  # noqa: E402
import apply_proposal  # noqa: E402
import make_proposal  # noqa: E402
import proposal as proposal_lib  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402
from test_inventory_proposal import CHANGES_SOMETHING, OPENS_TO_WRITE, WATCH  # noqa: E402
from test_inventory_v1 import (EXAMPLE_V0, EXAMPLE_V1, IDS, REGISTRY,  # noqa: E402
                               inferred, inventory, item, labelled)
from test_store import environment, sha256  # noqa: E402

AT = "2026-12-18T12:00:00Z"
NAME = "Sam"
HAVE_REAL_REGISTRY = (advisor.DEFAULT_PARTS / "data").is_dir()
EXAMPLE_LINES = ROOT / "example" / "inventory-lines.txt"
A_SHA256 = re.compile(r"\b[0-9a-f]{64}\b")
# Every test inventory holds these two lines: line-1 (electronic/bme280, 1)
# and bag-1 (electronic/r-0603, 100 read from its label). The adds name parts
# it does not hold.
ADD_COUNT_REMOVE = ("add | electronic/bmp388 | 3 | | shelf 2 | spare\n"
                    "count | bag-1 | 82\n"
                    "remove | line-1 | broken\n")


class _Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.lines = self.folder / "lines.txt"
        self.out = self.folder / "proposal.json"
        self.inventory_path = self.folder / "inventory.json"
        self.write_inventory(inventory(item(), labelled()))

    def write_inventory(self, doc: dict) -> None:
        self.inventory_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    def make(self, text, out: Path | None = None, **options) -> dict:
        """Type `text` (None leaves the lines as they are) and make a proposal of it."""
        if text is not None:
            self.lines.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        settings = {"made_at": AT, "made_by": NAME, "env": {}, **options}
        ids = settings.pop("ids", IDS)
        inventory_path = settings.pop("inventory_path", self.inventory_path)
        return make_proposal.make(self.lines, out or self.out, inventory_path, ids, **settings)

    def written(self, text, **options) -> dict:
        result = self.make(text, **options)
        self.assertEqual(result["status"], "written", result)
        return json.loads(self.out.read_text(encoding="utf-8"))

    def refused(self, text, **options) -> list:
        result = self.make(text, **options)
        self.assertEqual(result["status"], "refused", result)
        self.assertFalse(os.path.lexists(self.out), "a refusal wrote the proposal")
        return result["problems"]


class TestWritten(_Case):
    def test_each_op_makes_the_change_it_names(self):
        added, counted, removed = self.written(ADD_COUNT_REMOVE)["changes"]
        self.assertEqual(added, {
            "op": "add", "item_id": "bmp388-1",
            "item": {"item_id": "bmp388-1", "part_id": "electronic/bmp388", "candidates": None,
                     "confidence": "confirmed_by_user", "bin": False,
                     "quantity": {"count": 3, "method": "counted-by-user"},
                     "location": "shelf 2", "evidence": None, "history": None,
                     "note": "spare"},
            "reason": "Counted by hand: 3."})
        before = labelled()
        self.assertEqual(counted, {
            "op": "change", "item_id": "bag-1",
            "item": {**before, "quantity": {"count": 82, "method": "counted-by-user"},
                     "history": (before["history"] or [])
                     + [{"at": AT, "what": "Counted by hand: 82."}]},
            "reason": "Counted by hand: 82."})
        self.assertEqual(removed, {"op": "remove", "item_id": "line-1", "item": None,
                                   "reason": "broken"})

    def test_the_preview_takes_what_it_writes(self):
        self.written(ADD_COUNT_REMOVE)
        result = proposal_lib.preview(self.out, self.inventory_path, REGISTRY)
        self.assertEqual(result["status"], "preview", result)
        self.assertEqual(proposal_lib.op_counts(result), {"add": 1, "change": 1, "remove": 1})
        self.assertEqual(result["inventory"]["lines_after"], 2)

    def test_the_same_input_makes_the_same_bytes(self):
        text = "add | electronic/bmp388 | 3 | bin | drawer 1 | résumé, naïve\ncount | bag-1 | 82\n"
        self.make(text)
        again = self.folder / "again.json"
        self.make(text, out=again)
        self.assertEqual(self.out.read_bytes(), again.read_bytes())
        self.assertRegex(json.loads(again.read_text(encoding="utf-8"))["proposal_id"],
                         r"^typed-[0-9a-f]{12}$")

    def test_the_id_moves_with_what_the_proposal_holds(self):
        ids = []
        for number, (text, options) in enumerate([("count | bag-1 | 82\n", {}),
                                                   ("count | bag-1 | 83\n", {}),
                                                   ("count | bag-1 | 82\n", {"made_by": "Alex"}),
                                                   ("count | bag-1 | 82\n", {"note": "Friday."})]):
            out = self.folder / f"p{number}.json"
            self.assertEqual(self.make(text, out=out, **options)["status"], "written")
            ids.append(json.loads(out.read_text(encoding="utf-8"))["proposal_id"])
        self.assertEqual(len(set(ids)), 4, ids)

    def test_the_file_is_two_space_json_ending_in_one_newline(self):
        self.make("count | bag-1 | 82\n", note="Counted on Friday.")
        data = self.out.read_bytes()
        doc = json.loads(data.decode("utf-8"))
        self.assertEqual(data, (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode())
        self.assertNotIn(b"\r", data)
        self.assertEqual(list(doc), ["schema_version", "proposal_id", "made_at", "made_by",
                                     "inventory_sha256", "note", "changes"])
        self.assertEqual((doc["schema_version"], doc["made_at"], doc["made_by"], doc["note"]),
                         (1, AT, NAME, "Counted on Friday."))
        self.assertEqual(doc["inventory_sha256"], sha256(self.inventory_path.read_bytes()))

    def test_spaces_case_and_empty_fields(self):
        doc = self.written("  ADD|electronic/bmp388|  7 |BIN|  |  \n", made_by="  Sam ",
                           note="   ")
        line = doc["changes"][0]["item"]
        self.assertEqual((line["bin"], line["location"], line["note"]), (True, None, None))
        self.assertEqual(line["quantity"], {"count": 7, "method": "counted-by-user"})
        self.assertEqual((doc["made_by"], doc["note"]), (NAME, None))

    def test_comments_blank_lines_a_byte_order_mark_and_crlf(self):
        doc = self.written("\ufeff# what changed\r\n\r\ncount | bag-1 | 82\r\n"
                           "   # an indented comment\r\nremove | line-1 | gone\r\n")
        self.assertEqual([(c["item_id"], c["reason"]) for c in doc["changes"]],
                         [("bag-1", "Counted by hand: 82."), ("line-1", "gone")])

    def test_a_carriage_return_that_ends_the_last_line(self):
        # A CRLF file cut after its last CR: that CR ends the line, so it is taken off.
        doc = self.written(b"count | bag-1 | 82\r")
        self.assertEqual([(c["item_id"], c["reason"]) for c in doc["changes"]],
                         [("bag-1", "Counted by hand: 82.")])

    def test_a_reason_typed_or_not(self):
        doc = self.written("remove | line-1\ncount | bag-1 | 82 | recounted after the move\n")
        removed, counted = doc["changes"]
        self.assertEqual(removed["reason"], make_proposal.NO_REASON)
        self.assertEqual(counted["reason"], "recounted after the move")
        # The history says what was counted, whatever the reason says.
        self.assertEqual(counted["item"]["history"][-1], {"at": AT, "what": "Counted by hand: 82."})

    def test_a_count_goes_after_the_history_it_finds(self):
        earlier = {"at": "2026-12-01T09:00:00Z", "what": "Bought."}
        same_time = {"at": AT, "what": "Moved to drawer 2."}
        self.write_inventory(inventory(item(history=[earlier, same_time])))
        doc = self.written("count | line-1 | 5\n")
        self.assertEqual(doc["changes"][0]["item"]["history"],
                         [earlier, same_time, {"at": AT, "what": "Counted by hand: 5."}])

    def test_two_hundred_changes_are_taken(self):
        self.write_inventory(inventory(*[item(item_id=f"line-{n}") for n in range(200)]))
        doc = self.written("".join(f"count | line-{n} | 2\n" for n in range(200)))
        self.assertEqual(len(doc["changes"]), 200)


class TestCounts(unittest.TestCase):
    def test_digits_are_a_count(self):
        count_of = make_proposal.count_of
        self.assertEqual(count_of("7"), (7, None))
        self.assertEqual(count_of("007"), (7, None))
        self.assertEqual(count_of("1000000"), (1000000, None))
        self.assertEqual(count_of("0001000000"), (1000000, None))
        self.assertEqual(count_of("0"), (0, None))

    def test_more_than_a_line_holds(self):
        # 5000 digits is past the length int() reads; the length is checked first.
        for text in ("1000001", "9" * 5000):
            count, problem = make_proposal.count_of(text)
            self.assertIsNone(count)
            self.assertIn("more than 1000000, the most one line holds", problem)

    def test_an_estimate_is_not_a_count(self):
        for text in ("~200", "about 200", "200?", "200-250", "1,000", "2.5", "-3", "+3", "two",
                     "\u0662\u0660"):
            with self.subTest(text=text):
                count, problem = make_proposal.count_of(text)
                self.assertIsNone(count)
                self.assertIn("An estimate is not taken", problem)
                self.assertIn("(ADR-0019)", problem)


class TestNewIds(_Case):
    def test_the_part_name_and_the_first_number_free(self):
        new = make_proposal.new_item_id
        self.assertEqual(new("electronic/bmp388", set()), "bmp388-1")
        self.assertEqual(new("electronic/bmp388", {"bmp388-1", "bmp388-2"}), "bmp388-3")
        self.assertEqual(new("electronic/pinheader-2.54-1x04", set()), "pinheader-2-54-1x04-1")
        self.assertEqual(new("mechanical/m3_screw", set()), "m3-screw-1")
        long_one = new("material/" + "a" * 70, set())
        self.assertEqual(long_one, "a" * 62 + "-1")
        # Cut where a hyphen falls last, the hyphen goes, not the number.
        cut = new("material/" + "a" * 61 + "-b", set())
        self.assertEqual(cut, "a" * 61 + "-1")
        many = new("electronic/x", {f"x-{n}" for n in range(1, 10)})
        self.assertEqual(many, "x-10")
        # A number of two digits takes one more character from a long name.
        long_tenth = new("material/" + "a" * 70, {"a" * 62 + f"-{n}" for n in range(1, 10)})
        self.assertEqual(long_tenth, "a" * 61 + "-10")
        # ... and when that leaves a hyphen last, the hyphen goes too.
        slug = "a" * 60 + "-" + "b" * 10
        cut_tenth = new("material/" + slug, {"a" * 60 + f"-b-{n}" for n in range(1, 10)})
        self.assertEqual(cut_tenth, "a" * 60 + "-10")
        for made in (long_one, cut, many, long_tenth, cut_tenth):
            self.assertRegex(made, "^" + validate.INVENTORY_V1_PATTERNS["id"] + "$")

    def test_a_removed_id_is_not_given_again(self):
        self.write_inventory(inventory(item(item_id="bmp388-1")))
        doc = self.written("remove | bmp388-1\nadd | electronic/bmp388 | 2\n")
        self.assertEqual(doc["changes"][1]["item_id"], "bmp388-2")

    def test_each_new_line_gets_its_own_id(self):
        doc = self.written("add | electronic/bmp388 | 2\nadd | boards/esp32-s3 | 1\n")
        self.assertEqual([c["item_id"] for c in doc["changes"]], ["bmp388-1", "esp32-s3-1"])

    def test_a_part_id_with_a_dot_makes_an_id_the_preview_takes(self):
        part = "electronic/pinheader-2.54-1x04"
        self.written(f"add | {part} | 4\n", ids=IDS | {part})
        result = proposal_lib.preview(self.out, self.inventory_path,
                                      {**REGISTRY, part: {**REGISTRY["electronic/bmp388"],
                                                          "id": part}})
        self.assertEqual(result["status"], "preview", result)


class TestSamePlace(_Case):
    """A part already at the place an add names is counted, not added again (ADR-0019)."""

    HELD = ("line 1: the inventory holds line-1, a line of electronic/bme280 at the same place; "
            "to change how many it holds, write: count | line-1 | <the new total>")

    def test_a_part_held_at_the_same_place(self):
        self.assertEqual(self.refused("add | electronic/bme280 | 1\n"), [self.HELD])
        self.write_inventory(inventory(item(location="drawer 2")))
        self.assertEqual(self.refused("add | electronic/bme280 | 1 | | drawer 2\n"), [self.HELD])

    def test_at_another_place_it_is_a_line_of_its_own(self):
        doc = self.written("add | electronic/bme280 | 1 | | drawer 2\n")
        self.assertEqual((doc["changes"][0]["item_id"], doc["changes"][0]["item"]["location"]),
                         ("bme280-1", "drawer 2"))
        result = proposal_lib.preview(self.out, self.inventory_path, REGISTRY)
        self.assertEqual(result["status"], "preview", result)
        self.assertEqual(result["inventory"]["lines_after"], 3)

    def test_two_adds_of_one_part_at_one_place(self):
        self.assertEqual(
            self.refused("add | electronic/bmp388 | 1 | | shelf\n"
                         "add | electronic/bmp388 | 2 | | shelf\n"),
            ["line 2: adds electronic/bmp388 at the same place as line 1; "
             "write the two as one line"])
        self.assertEqual(
            self.refused("add | electronic/bmp388 | 1\n\nadd | electronic/bmp388 | 2\n"),
            ["line 3: adds electronic/bmp388 at the same place as line 1; "
             "write the two as one line"])

    def test_two_adds_of_one_part_at_two_places(self):
        doc = self.written("add | electronic/bmp388 | 1 | | shelf\n"
                           "add | electronic/bmp388 | 2 | | drawer\n")
        self.assertEqual([c["item_id"] for c in doc["changes"]], ["bmp388-1", "bmp388-2"])

    def test_places_compare_as_typed(self):
        self.write_inventory(inventory(item(location="drawer 3")))
        # Spaces around a field are not part of it ...
        self.assertEqual(len(self.refused("add | electronic/bme280 | 1 |  |   drawer 3  \n")), 1)
        # ... but a capital letter makes another place.
        doc = self.written("add | electronic/bme280 | 1 | | Drawer 3\n")
        self.assertEqual(doc["changes"][0]["item"]["location"], "Drawer 3")

    def test_a_line_the_same_file_removes_is_still_held(self):
        self.assertEqual(self.refused("remove | line-1\nadd | electronic/bme280 | 1\n"),
                         [self.HELD.replace("line 1: ", "line 2: ", 1)])

    def test_a_guessed_line_is_held_too(self):
        self.write_inventory(inventory(item(), inferred()))
        problems = self.refused("add | electronic/bmp388 | 1\n")
        self.assertEqual(problems, ["line 1: the inventory holds guess-1, a line of "
                                    "electronic/bmp388 at the same place; to change how many "
                                    "it holds, write: count | guess-1 | <the new total>"])

    def test_a_refused_add_is_not_an_earlier_one(self):
        # Line 1 is refused for its count, so line 2 does not repeat it.
        problems = self.refused("add | electronic/bmp388 | 0 | | shelf\n"
                                "add | electronic/bmp388 | 2 | | shelf\n")
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("line 1: the count is 0"), problems)


class TestRefused(_Case):
    def test_a_part_not_in_the_registry(self):
        self.assertEqual(self.refused("add | electronic/nope | 1\n"),
                         ['line 1: "electronic/nope" is not a part id in the parts registry'])

    def test_a_line_the_inventory_does_not_hold(self):
        self.assertEqual(self.refused("count | nobody | 3\n"),
                         ['line 1: the inventory holds no line with the item_id "nobody"'])

    def test_a_line_named_twice(self):
        self.assertEqual(self.refused("count | bag-1 | 3\n\nremove | bag-1\n"),
                         ["line 3: names bag-1, as line 1 does; one proposal changes a line once"])

    def test_an_estimate_on_a_line(self):
        for text in ("count | bag-1 | about 80\n", "add | electronic/bmp388 | ~5\n"):
            with self.subTest(text=text):
                problems = self.refused(text)
                self.assertEqual(len(problems), 1)
                self.assertTrue(problems[0].startswith("line 1: the count is "), problems)
                self.assertIn("version 1 has no count method for a person's estimate",
                              problems[0])

    def test_a_count_of_0(self):
        self.assertIn("there is nothing to add", self.refused("add | electronic/bmp388 | 0\n")[0])
        self.assertIn("to take the line off, write: remove | bag-1",
                      self.refused("count | bag-1 | 000\n")[0])

    def test_a_count_over_the_limit(self):
        self.assertIn("more than 1000000",
                      self.refused("add | electronic/bmp388 | 1000001\n")[0])

    def test_the_field_after_an_add_count_is_empty_or_bin(self):
        problems = self.refused("add | electronic/bmp388 | 3 | drawer 2\n")
        self.assertTrue(problems[0].startswith(
            'line 1: the field after the count is "drawer 2"; it is empty or bin'), problems)

    def test_the_shape_of_a_line(self):
        self.assertEqual(self.refused("move | bag-1\n"),
                         ['line 1: starts with "move"; a line starts with add, count or remove'])
        too_many = self.refused("remove | bag-1 | a | b\n")[0]
        self.assertIn("has 3 fields after remove, and remove takes at most 2", too_many)
        self.assertIn("No field holds |", too_many)
        self.assertIn("has no count; write it as add | <part id> | <count>",
                      self.refused("add | electronic/bmp388\n")[0])
        self.assertIn("has no item_id;", self.refused("remove |  \n")[0])
        self.assertIn("has no part id and no count;", self.refused("add\n")[0])

    def test_line_numbers_count_blank_lines_and_comments(self):
        self.assertEqual(
            self.refused("# what changed\n\n   \ncount | bag-1 | 3\nadd | electronic/nope | 1\n"),
            ['line 5: "electronic/nope" is not a part id in the parts registry'])

    def test_every_problem_is_counted_and_ten_are_shown(self):
        result = self.make("".join(f"add | electronic/nope-{n} | 1\n" for n in range(12)))
        self.assertEqual((result["status"], result["problem_count"], len(result["problems"])),
                         ("refused", 12, 10))
        self.assertTrue(result["problems"][9].startswith("line 10: "))
        self.assertIn("and 2 more", make_proposal.render(result, ""))

    def test_more_changes_than_a_proposal_holds(self):
        problems = self.refused("count | bag-1 | 1\n" * 201)
        self.assertEqual(len(problems), 1)
        self.assertIn("holds 201 changes, and a proposal holds at most 200", problems[0])
        # A line wrong as typed is listed after the limit, not dropped.
        problems = self.refused("count | bag-1 | 1\n" * 201 + "frob\n")
        self.assertEqual(len(problems), 2)
        self.assertIn("holds 201 changes", problems[0])
        self.assertTrue(problems[1].startswith('line 202: starts with "frob"'), problems)

    def test_problems_are_listed_in_line_order(self):
        # Lines 1 and 10 are refused against the inventory, lines 2 and 11 as
        # typed; the two kinds are found apart and listed together.
        text = "count | nope-1 | 3\nfrob\n" + "\n" * 7 + "count | nope-2 | 3\nzap | x\n"
        problems = self.refused(text)
        self.assertEqual([problem.split(":")[0] for problem in problems],
                         ["line 1", "line 2", "line 10", "line 11"])

    def test_a_carriage_return_inside_a_line(self):
        for text in (b"count | bag-1 | 3\rremove | line-1\n",
                     b"# a comment\rcount | bag-1 | 3\n",
                     b"count | bag-1 | 3\r\r\n"):
            with self.subTest(text=text):
                self.assertEqual(self.refused(text),
                                 ["line 1: holds a carriage return that does not end it; save "
                                  "the file with LF or CRLF line endings"])

    def test_nothing_to_change(self):
        self.assertIn("holds no change", self.refused("# nothing today\n\n")[0])
        self.assertIn("holds no change", self.refused("")[0])

    def test_a_time_that_is_not_one(self):
        for made_at in ("2026-12-18 12:00:00", "2026-12-18T12:00:00+00:00",
                        "2026-02-30T00:00:00Z", "2026-12-18T24:00:00Z", ""):
            with self.subTest(made_at=made_at):
                problems = self.refused("count | bag-1 | 3\n", made_at=made_at)
                self.assertEqual(len(problems), 1)
                self.assertTrue(problems[0].startswith("--made-at: "), problems)

    def test_a_count_earlier_than_the_history(self):
        self.write_inventory(inventory(item(history=[{"at": "2026-12-19T00:00:00Z",
                                                      "what": "Bought."}])))
        problems = self.refused("count | line-1 | 5\n")
        self.assertTrue(problems[0].startswith("line 1: the history of line-1 has an entry at "
                                               "2026-12-19T00:00:00Z, later than --made-at"),
                        problems)

    def test_a_blank_name(self):
        self.assertEqual(self.refused("count | bag-1 | 3\n", made_by=" \t "),
                         ["--made-by: is blank; give the name of whoever counted"])

    def test_what_the_validator_refuses_is_put_on_its_line(self):
        cases = [
            ("count | bag-1 | 3\nadd | electronic/bmp388 | 1 | | | see https://example.com/x\n",
             {}, "line 2: note: holds a link"),
            ("remove | bag-1 | https://example.com\n", {}, "line 1: reason: holds a link"),
            ("add | electronic/bmp388 | 1 | | shelf\u200b2\n", {}, "line 1: location: contains U+200B"),
            ("add | electronic/bmp388 | 1 | | " + "x" * 201 + "\n", {}, "line 1: location: "),
            ("count | bag-1 | 3\n", {"note": "see https://example.com"}, "--note: holds a link"),
            ("count | bag-1 | 3\n", {"made_by": "x" * 201}, "--made-by: "),
            # A name from a command line that was not text on Linux: refused, not a crash.
            ("count | bag-1 | 3\n", {"made_by": "Sam\udcff"}, "--made-by: contains U+DCFF"),
        ]
        for text, options, start in cases:
            with self.subTest(start=start):
                problems = self.refused(text, **options)
                self.assertEqual(len(problems), 1, problems)
                self.assertTrue(problems[0].startswith(start), problems)

    def test_a_version_0_inventory(self):
        self.write_inventory({"schema_version": 0, "items": [{"part_id": "electronic/bme280"}]})
        self.assertEqual(self.refused("count | bag-1 | 3\n"),
                         ["inventory.json: is a version 0 inventory; a proposal names lines by "
                          "item_id, and only a version 1 line has one"])

    def test_an_inventory_the_validator_refuses(self):
        self.inventory_path.write_text("{", encoding="utf-8")
        self.assertTrue(self.refused("count | bag-1 | 3\n")[0].startswith("inventory.json: "))

    def test_lines_that_are_not_utf8(self):
        self.assertEqual(self.refused(b"count | bag-1 | 3\n\xff\n"),
                         ["lines.txt: is not UTF-8 text; save it as UTF-8"])

    def test_lines_too_long_to_have_been_typed(self):
        with mock.patch.object(make_proposal, "LINES_LIMIT", 10):
            self.assertIn("is more than 10 bytes", self.refused("count | bag-1 | 3\n")[0])

    def test_lines_that_are_not_there(self):
        self.lines = self.folder / "absent.txt"
        self.assertEqual(self.refused(None), ["absent.txt: cannot be opened (FileNotFoundError)"])

    def test_a_fault_in_the_maker_is_named_as_one(self):
        with mock.patch.object(validate, "proposal_outcome", return_value=([{"item_id": "x"}], [])):
            problems = self.refused("count | bag-1 | 3\n")
        self.assertIn("a fault in make_proposal, not in the lines", problems[0])

    def test_a_problem_is_pointed_at_what_was_typed(self):
        pointed = make_proposal.pointed
        numbers = [4, 9]
        self.assertEqual(pointed("p.json: changes[1].item.note: holds a link", "p.json", numbers),
                         "line 9: note: holds a link")
        self.assertEqual(pointed("p.json: changes[0]: names x", "p.json", numbers),
                         "line 4: names x")
        self.assertEqual(pointed("p.json: changes[0].reason: is empty", "p.json", numbers),
                         "line 4: reason: is empty")
        self.assertEqual(pointed("p.json: made_by: is too long", "p.json", numbers),
                         "--made-by: is too long")
        self.assertEqual(pointed("p.json: proposal_id: is odd", "p.json", numbers),
                         "proposal_id: is odd")


class TestOut(_Case):
    def test_a_file_already_there_is_left_as_it_is(self):
        self.out.write_bytes(b"kept")
        result = self.make("count | bag-1 | 3\n")
        self.assertIn("is there already", result["problems"][0])
        self.assertEqual(self.out.read_bytes(), b"kept")

    def test_a_link_to_nothing_is_not_followed(self):
        target = self.folder / "elsewhere.json"
        try:
            os.symlink(target, self.out)
        except (OSError, NotImplementedError):
            self.skipTest("links cannot be made here")
        result = self.make("count | bag-1 | 3\n")
        self.assertIn("is there already", result["problems"][0])
        self.assertFalse(os.path.lexists(target))

    def test_the_writer_itself_does_not_follow_a_link_to_nothing(self):
        # The same path met at the last step, when it appears after the check.
        target = self.folder / "elsewhere.json"
        try:
            os.symlink(target, self.out)
        except (OSError, NotImplementedError):
            self.skipTest("links cannot be made here")
        problem = make_proposal.write_new(self.out, b"{}\n")
        self.assertIn("is there already", problem)
        self.assertFalse(os.path.lexists(target))

    @staticmethod
    def failing_open():
        """An `open` whose files take no bytes: every write fails, as on a full disk."""
        real_open = open

        class Failing:
            def __init__(self, handle):
                self.handle = handle

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.handle.close()
                return False

            def write(self, data):
                raise OSError("no room")

        return lambda path, mode: Failing(real_open(path, mode))

    def test_a_write_that_fails_leaves_no_file(self):
        with mock.patch("builtins.open", self.failing_open()):
            problem = make_proposal.write_new(self.out, b"{}\n")
        self.assertIn("writing it failed (OSError); the part written was removed", problem)
        self.assertFalse(os.path.lexists(self.out))

    def test_a_write_that_fails_and_cannot_be_taken_back_names_the_file(self):
        with (mock.patch("builtins.open", self.failing_open()),
              mock.patch("os.remove", side_effect=PermissionError("in use"))):
            problem = make_proposal.write_new(self.out, b"{}\n")
        self.assertIn(f"{self.out}: writing it failed (OSError), and the part written could "
                      "not be removed; remove that file before making the proposal again",
                      problem)
        self.assertTrue(os.path.lexists(self.out))

    def test_not_in_any_store(self):
        # OBC_STORE is not set and the inventory is elsewhere: the marker is enough.
        folder = self.folder / "store"
        store.init(folder)
        for out in (folder / "proposal.json", folder / "applied" / "proposal.json",
                    folder / "a" / "b" / "proposal.json"):
            with self.subTest(out=out):
                result = self.make("count | bag-1 | 3\n", out=out)
                self.assertIn(f"is in the store at {folder.resolve()}, which holds store.json",
                              result["problems"][0])
                self.assertFalse(os.path.lexists(out))

    def test_not_in_the_store_obc_store_names(self):
        folder = self.folder / "store"
        store.init(folder)
        for out in (folder / "proposal.json", folder / "applied" / "proposal.json"):
            with self.subTest(out=out):
                result = self.make("count | bag-1 | 3\n", out=out,
                                   env={store.STORE_ENV: str(folder)})
                self.assertIn("is in the store at", result["problems"][0])
                self.assertFalse(os.path.lexists(out))

    def test_not_in_the_folder_obc_store_names_before_it_is_a_store(self):
        folder = self.folder / "store-to-be"
        for out in (folder, folder / "proposal.json", folder / "applied" / "proposal.json"):
            with self.subTest(out=out):
                result = self.make("count | bag-1 | 3\n", out=out,
                                   env={store.STORE_ENV: str(folder)})
                self.assertIn("the folder OBC_STORE names", result["problems"][0])
                self.assertFalse(os.path.lexists(out))

    def test_not_where_a_store_cannot_be_told(self):
        with mock.patch.object(Path, "is_file", side_effect=PermissionError("denied")):
            result = self.make("count | bag-1 | 3\n")
        self.assertIn("cannot tell whether", result["problems"][0])
        self.assertIn("(PermissionError)", result["problems"][0])
        self.assertFalse(os.path.lexists(self.out))

    def test_not_in_the_store_the_inventory_is_in(self):
        folder = self.folder / "store"
        store.init(folder)
        out = folder / "proposal.json"
        result = self.make("add | electronic/bmp388 | 1\n", out=out,
                           inventory_path=folder / "inventory.json")
        self.assertIn("is in the store at", result["problems"][0])
        self.assertFalse(os.path.lexists(out))


class TestRoundTrip(_Case):
    def test_made_previewed_applied_and_made_again(self):
        folder = self.folder / "store"
        store.init(folder)
        live, env = folder / "inventory.json", {store.STORE_ENV: str(folder)}
        self.written("add | electronic/bmp388 | 3 | | shelf 2\nadd | boards/esp32-s3 | 1\n",
                     inventory_path=live, env=env)
        preview = proposal_lib.preview(self.out, live, REGISTRY)
        self.assertEqual(preview["status"], "preview", preview)
        applied = apply_proposal.apply(folder, self.out, preview["proposal"]["sha256"], IDS, AT)
        self.assertEqual(applied["status"], "applied", applied)
        items = json.loads(live.read_text(encoding="utf-8"))["items"]
        self.assertEqual([line["item_id"] for line in items], ["bmp388-1", "esp32-s3-1"])
        # The next count is made against the inventory the apply left.
        second = self.folder / "second.json"
        result = self.make("count | bmp388-1 | 2\n", out=second, inventory_path=live, env=env)
        self.assertEqual(result["status"], "written", result)


class TestWrites(_Case):
    def watched(self, text: str, **options) -> tuple:
        self.lines.write_text(text, encoding="utf-8")
        WATCH["seen"].clear()
        WATCH["on"] = True
        try:
            result = self.make(None, **options)
        finally:
            WATCH["on"] = False
        seen = list(WATCH["seen"])
        opened = {Path(os.fsdecode(os.fspath(args[0]))) for name, args in seen
                  if name == "open" and not isinstance(args[0], int)
                  and isinstance(args[2], int) and args[2] & OPENS_TO_WRITE}
        changed = [name for name, _ in seen if name.startswith(CHANGES_SOMETHING)]
        return result, opened, changed

    def test_it_writes_the_proposal_and_nothing_else(self):
        result, opened, changed = self.watched(ADD_COUNT_REMOVE)
        self.assertEqual(result["status"], "written")
        self.assertEqual(opened, {self.out})
        self.assertEqual(changed, [])

    def test_a_refusal_writes_nothing(self):
        # One refusal from each stage: the arguments, the lines against the
        # registry, and the validator's check of the proposal made.
        refusals = (
            ("count | bag-1 | 3\n", {"made_at": "2026-12-18 12:00"}, "--made-at: "),
            ("add | electronic/nope | 3\n", {}, "is not a part id in the parts registry"),
            ("add | electronic/bmp388 | 1 | | shelf\u200b2\n", {}, "location: contains U+200B"),
        )
        for text, options, problem in refusals:
            with self.subTest(problem=problem):
                result, opened, changed = self.watched(text, **options)
                self.assertEqual(result["status"], "refused", result)
                self.assertIn(problem, result["problems"][0])
                self.assertEqual((opened, changed), (set(), []))

    def test_a_refusal_of_the_out_file_or_the_inventory_writes_nothing(self):
        self.out.write_bytes(b"kept")
        result, opened, changed = self.watched("count | bag-1 | 3\n")
        self.assertIn("is there already", result["problems"][0])
        self.assertEqual((opened, changed, self.out.read_bytes()), (set(), [], b"kept"))
        self.out.unlink()
        self.write_inventory({"schema_version": 0, "items": []})
        result, opened, changed = self.watched("count | bag-1 | 3\n")
        self.assertIn("is a version 0 inventory", result["problems"][0])
        self.assertEqual((opened, changed), (set(), []))


class TestMain(_Case):
    def run_main(self, *argv, env=None, registry=REGISTRY) -> tuple:
        out, err = io.StringIO(), io.StringIO()
        with environment(**(env or {})), \
                mock.patch.object(advisor, "load_registry", return_value=registry), \
                redirect_stdout(out), redirect_stderr(err):
            code = make_proposal.main([str(arg) for arg in argv])
        return code, out.getvalue(), err.getvalue()

    def argv(self, *more, out: Path | None = None) -> tuple:
        return (self.lines, "--made-at", AT, "--made-by", NAME, "--out", out or self.out,
                "--inventory", self.inventory_path, *more)

    def test_written(self):
        self.lines.write_text(ADD_COUNT_REMOVE, encoding="utf-8")
        code, out, err = self.run_main(*self.argv())
        self.assertEqual(code, 0, out + err)
        self.assertIn("Wrote proposal typed-", out)
        self.assertIn("1 to add, 1 to change, 1 to remove.", out)
        self.assertIn("Nothing in the store was written.", out)
        quoted = make_proposal._quoted
        self.assertIn(f"python scripts/proposal.py {quoted(self.out)} --inventory "
                      f"{quoted(self.inventory_path)}", out)
        # A proposal is confirmed by the hash its preview prints, never by one printed here.
        self.assertIsNone(A_SHA256.search(out + err))
        self.assertEqual(err, "")

    def test_json(self):
        self.lines.write_text("count | bag-1 | 82\n", encoding="utf-8")
        code, out, _ = self.run_main(*self.argv("--json"))
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual((result["status"], result["path"], result["change_count"]),
                         ("written", str(self.out), 1))
        self.assertEqual(result["op_counts"], {"add": 0, "change": 1, "remove": 0})
        self.assertRegex(result["proposal_id"], r"^typed-[0-9a-f]{12}$")

    def test_refused(self):
        self.lines.write_text("count | nobody | 3\n", encoding="utf-8")
        code, out, _ = self.run_main(*self.argv())
        self.assertEqual(code, 1)
        self.assertIn("Refused: 1 problem(s). No proposal was made.", out)
        self.assertIn("line 1: the inventory holds no line", out)
        self.assertFalse(os.path.lexists(self.out))

    def test_a_path_with_a_space_is_quoted_in_the_next_command(self):
        spaced = self.folder / "my proposal.json"
        self.lines.write_text("count | bag-1 | 3\n", encoding="utf-8")
        code, out, _ = self.run_main(*self.argv(out=spaced))
        self.assertEqual(code, 0, out)
        self.assertIn(f'scripts/proposal.py "{spaced}"', out)

    def test_an_inventory_that_cannot_be_named(self):
        self.lines.write_text("count | bag-1 | 3\n", encoding="utf-8")
        code, out, err = self.run_main(self.lines, "--made-at", AT, "--made-by", NAME,
                                       "--out", self.out, env={store.STORE_ENV: "relative"})
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.strip())

    def test_with_no_inventory_named_it_says_it_read_the_example(self):
        # The shipped default is the version 0 example: refused, and the note says so.
        self.lines.write_text("count | bag-1 | 3\n", encoding="utf-8")
        shipped = json.loads(EXAMPLE_V0.read_text(encoding="utf-8"))
        code, out, err = self.run_main(
            self.lines, "--made-at", AT, "--made-by", NAME, "--out", self.out,
            registry={line["part_id"]: REGISTRY["electronic/bme280"]
                      for line in shipped["items"]})
        self.assertEqual(code, 1)
        self.assertIn("is a version 0 inventory", out)
        self.assertIn("reading example data", err)


@unittest.skipUnless(HAVE_REAL_REGISTRY, "the parts registry is not checked out beside this repo")
class TestShippedExample(unittest.TestCase):
    # The README's command makes the example proposal with this time and name.
    COMMAND = ("python scripts/make_proposal.py example/inventory-lines.txt --inventory "
               "example/inventory.v1.json --made-at 2026-12-18T15:00:00Z --made-by example "
               "--out typed.json")

    def made(self, tmp: str) -> tuple:
        """The example proposal, made as the README makes it: (result, its path)."""
        out = Path(tmp) / "typed.json"
        result = make_proposal.make(EXAMPLE_LINES, out, EXAMPLE_V1,
                                    set(advisor.load_registry(advisor.DEFAULT_PARTS)),
                                    made_at="2026-12-18T15:00:00Z", made_by="example", env={})
        self.assertEqual(result["status"], "written", result)
        return result, out

    def test_the_example_lines_make_a_proposal_the_preview_takes(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, out = self.made(tmp)
            self.assertEqual(result["op_counts"], {"add": 1, "change": 1, "remove": 1})
            preview = proposal_lib.preview(out, EXAMPLE_V1,
                                           advisor.load_registry(advisor.DEFAULT_PARTS))
            self.assertEqual(preview["status"], "preview", preview)

    def test_the_readme_shows_what_the_example_lines_make(self):
        # Each block is checked whole, as the commands print it. The README's
        # were made on Windows and are checked here on whatever runs the tests,
        # so this also holds the bytes, and with them the proposal's id and
        # hash, to being the same on every system.
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        typed = [line for line in EXAMPLE_LINES.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.startswith("#")]
        self.assertEqual(len(typed), 3)
        self.assertIn("\n```\n" + "\n".join(typed) + "\n```\n", readme)
        self.assertIn(f"\n```\n{self.COMMAND}\n```\n", readme)
        with tempfile.TemporaryDirectory() as tmp:
            result, out = self.made(tmp)
            preview = proposal_lib.preview(out, EXAMPLE_V1,
                                           advisor.load_registry(advisor.DEFAULT_PARTS))
        # A path is printed as it was typed, and the README's were typed with /.
        command = make_proposal.preview_command(PurePosixPath("typed.json"),
                                                PurePosixPath("example/inventory.v1.json"),
                                                advisor.DEFAULT_PARTS)
        printed = make_proposal.render(dict(result, path="typed.json"), command)
        self.assertIn(f"\n```\n{printed}\n```\n", readme)
        self.assertIn(f"\n```\n{proposal_lib.render(preview)}\n```\n", readme)


if __name__ == "__main__":
    unittest.main()
