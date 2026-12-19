"""Tests for version 1 of the inventory file (ADR-0015): evidence, confidence, counts.

Every value in a fixture here is invented for the test: the hashes, the scan
record ids, the decoder names and the label text describe no real bag, scan or
decoder. The shipped example carries no evidence at all, because nothing in it
was scanned, and a test below holds it to that.

The shape of most of these is a file that must be refused, and the reason it
is refused. A line in an inventory is a claim that a part is on a shelf: the
file has to say how the part was identified and whether its count is a count.
"""
import copy
import io
import json
import sys
import tempfile
import unicodedata
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import advisor  # noqa: E402
import plan_build  # noqa: E402
import validate  # noqa: E402

EXAMPLE_V0 = ROOT / "example" / "inventory.json"
EXAMPLE_V1 = ROOT / "example" / "inventory.v1.json"

IDS = {"boards/esp32-s3", "electronic/bme280", "electronic/bmp388", "electronic/r-0603"}
REGISTRY = {part_id: {"id": part_id, "name": f"Test {part_id}",
                      "attributes": {"capabilities": []}} for part_id in IDS}
SHA_IMAGE, SHA_SCAN = "a" * 64, "b" * 64
LABEL_TEXT = "{pbn:PICK0000000000,on:WM0000000000,pc:C00000,pm:INVENTED-0603,qty:100}"


def evidence(kind="distributor-label", **overrides) -> dict:
    entry = {"kind": kind, "image_sha256": SHA_IMAGE,
             "scan_record": {"id": "scan-0001", "sha256": SHA_SCAN},
             "decoder": {"name": "invented-decoder", "version": "0.1"},
             "raw_value": LABEL_TEXT}
    entry.update(overrides)
    return entry


def item(**overrides) -> dict:
    line = {"item_id": "line-1", "part_id": "electronic/bme280", "candidates": None,
            "confidence": "confirmed_by_user", "bin": False,
            "quantity": {"count": 1, "method": "counted-by-user"},
            "location": None, "evidence": None, "history": None, "note": None}
    line.update(overrides)
    return line


def labelled(**overrides) -> dict:
    """A bag identified by its distributor's label, its count read from the label."""
    return item(**{"item_id": "bag-1", "part_id": "electronic/r-0603",
                   "confidence": "decoded_label",
                   "quantity": {"count": 100, "method": "read-from-label"},
                   "evidence": [evidence()], **overrides})


def inferred(**overrides) -> dict:
    return item(**{"item_id": "guess-1", "part_id": "electronic/bmp388",
                   "confidence": "inferred",
                   "evidence": [evidence("marking-ocr", raw_value="BMP388")], **overrides})


def unidentified(**overrides) -> dict:
    return item(**{"item_id": "mystery-1", "part_id": None, "confidence": None,
                   "candidates": ["electronic/bme280", "electronic/bmp388"], **overrides})


def inventory(*items, **overrides) -> dict:
    doc = {"schema_version": 1, "owner": None, "note": None, "items": list(items) or None}
    doc.update(overrides)
    return doc


def without(doc: dict, key: str) -> dict:
    return {name: value for name, value in doc.items() if name != key}


class _FileCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "inventory.json"

    def write(self, doc) -> Path:
        text = doc if isinstance(doc, str) else json.dumps(doc)
        self.path.write_text(text, encoding="utf-8")
        return self.path

    def check(self, doc) -> list:
        return validate.check_inventory(self.write(doc), IDS)

    def accepted(self, doc) -> None:
        self.assertEqual(self.check(doc), [])

    def refused(self, doc, *fragments) -> None:
        """`doc` is refused, and one message carries every fragment."""
        errors = self.check(doc)
        self.assertTrue(any(all(fragment in error for fragment in fragments)
                            for error in errors),
                        f"no message with {fragments} in {errors}")

    def line_refused(self, line, *fragments) -> None:
        self.refused(inventory(line), *fragments)


class VersionSwitchTests(_FileCase):
    """The file's version picks the rules, and a version nobody knows is refused."""

    def test_a_version_1_file_is_accepted(self):
        self.accepted(inventory(item(), labelled(), inferred(), unidentified()))

    def test_a_version_0_file_still_validates_as_version_0(self):
        self.accepted({"schema_version": 0,
                       "items": [{"part_id": "electronic/bme280", "qty": 2}]})

    def test_a_version_0_file_is_held_to_version_0_rules_not_version_1s(self):
        # No item_id, no confidence, a field version 1 has never heard of.
        self.accepted({"schema_version": 0,
                       "items": [{"part_id": "electronic/bme280", "shelf": "left"}]})

    def test_version_0_keeps_its_checks(self):
        self.refused({"schema_version": 0, "items": [{"part_id": "boards/ghost"}]},
                     "items[0]", "not in the registry")
        self.refused({"schema_version": 0, "items": [{"part_id": "Not An Id"}]},
                     "items[0]", "malformed part_id")
        self.refused({"schema_version": 0,
                      "items": [{"part_id": "electronic/bme280", "qty": 0}]},
                     "items[0]", "qty must be >= 1")

    def test_a_version_0_file_that_is_the_wrong_shape_is_refused_not_crashed_on(self):
        self.refused({"schema_version": 0, "items": ["electronic/bme280"]},
                     "items[0]", "not an object")
        self.refused({"schema_version": 0, "items": {"part_id": "electronic/bme280"}},
                     "items is an object, not an array")
        self.refused({"schema_version": 0,
                      "items": [{"part_id": "electronic/bme280", "qty": "many"}]},
                     "items[0]", "qty must be >= 1")
        self.refused({"schema_version": 0, "items": [{"part_id": 7}]},
                     "items[0]", "malformed part_id")

    def test_a_version_1_line_in_a_version_0_file_is_refused(self):
        # Read by version 0's rules, an inferred line would be an owned part
        # at a count of 1: the class and the count are fields version 0 skips.
        for line in (item(), inferred(), unidentified()):
            with self.subTest(line=line["item_id"]):
                self.refused({"schema_version": 0, "items": [line]}, "items[0]",
                             "which only a version 1 line has", "schema_version 1")

    def test_a_version_0_qty_is_no_more_than_one_line_holds(self):
        line = {"part_id": "electronic/bme280", "qty": validate.INVENTORY_MAX_COUNT}
        self.accepted({"schema_version": 0, "items": [line]})
        self.refused({"schema_version": 0, "items": [{**line, "qty": line["qty"] + 1}]},
                     "items[0]", "qty is more than")

    def test_a_version_0_message_does_not_carry_the_files_own_characters(self):
        errors = self.check({"schema_version": 0, "items": [{"part_id": "\x1b[31mRED\u202e"}]})
        self.assertTrue(any("malformed part_id" in error for error in errors), errors)
        self.assertTrue(all(error.isascii() and "\x1b" not in error for error in errors), errors)
        self.refused({"schema_version": 0, "items": [{"part_id": "electronic/bme280\n"}]},
                     "items[0]", "malformed part_id")

    def test_an_unknown_version_is_refused_by_name(self):
        for version in (2, -1, 10):
            with self.subTest(version=version):
                self.refused(inventory(item(), schema_version=version),
                             f"schema_version {version} is not a version this validator knows",
                             "0 and 1", "refusing rather than guessing")

    def test_a_version_that_is_not_an_integer_is_refused(self):
        for version in ("1", 1.0, True, None, [1]):
            with self.subTest(version=version):
                self.refused(inventory(item(), schema_version=version),
                             "not an integer", "0 and 1")

    def test_a_file_with_no_version_is_refused(self):
        self.refused(without(inventory(item()), "schema_version"),
                     "has no schema_version", "0 and 1")

    def test_a_key_written_twice_is_refused(self):
        text = json.dumps(inventory(item())).replace(
            '"bin": false', '"bin": false, "bin": true')
        self.refused(text, '"bin"', "appears twice in one object")

    def test_a_key_written_twice_gives_a_reader_nothing_to_read(self):
        nested = json.dumps({"schema_version": 0, "items": [{"part_id": "electronic/bme280"}]})
        nested = nested.replace('"part_id"', '"qty": 9, "qty": 1, "part_id"')
        for text in ('{"schema_version": 1, "schema_version": 0, "items": []}',
                     '{"schema_version": 0, "items": [], "items": []}', nested):
            with self.subTest(text=text):
                document, problems = validate.read_inventory(self.write(text), IDS)
                self.assertIsNone(document)
                self.assertTrue(problems)
                self.assertTrue(all("appears twice" in problem for problem in problems),
                                problems)

    def test_a_file_that_is_not_a_json_object_is_refused(self):
        self.refused("[]", "the top level is an array, not an object")
        self.refused("{", "invalid JSON")
        self.path.write_bytes(b'{"schema_version": 1, "note": "\xff"}')
        self.assertEqual(validate.check_inventory(self.path, IDS),
                         ["inventory.json: is not UTF-8 text"])


class StructureTests(_FileCase):
    """Closed objects, every field written out, null where there is nothing to say."""

    def test_an_empty_inventory_is_null_items(self):
        self.accepted(inventory())
        self.refused(inventory(items=[]), "items", "empty array", "write null")

    def test_an_unknown_field_is_refused(self):
        self.line_refused(item(shelf="left"), "items[0]", 'unknown field "shelf"',
                          "a new field needs a new schema version")
        self.refused(inventory(item(), machines=None), 'unknown field "machines"')

    def test_version_0s_qty_is_told_where_a_count_lives_now(self):
        self.line_refused(item(qty=3), "items[0]", 'unknown field "qty"', "quantity.count")

    def test_every_field_is_written_out(self):
        for key in item():
            with self.subTest(item_field=key):
                self.line_refused(without(item(), key), "items[0]", "missing field", key)
        for key in ("count", "method"):
            with self.subTest(quantity_field=key):
                self.line_refused(item(quantity=without(item()["quantity"], key)),
                                  "items[0].quantity", "missing field", key)
        for key in evidence():
            with self.subTest(evidence_field=key):
                self.line_refused(labelled(evidence=[without(evidence(), key)]),
                                  "items[0].evidence[0]", "missing field", key)
        for key in ("owner", "note", "items"):
            with self.subTest(file_field=key):
                self.refused(without(inventory(item()), key), "missing field", key)

    def test_an_empty_list_is_refused_in_favour_of_null(self):
        for key in ("evidence", "history"):
            with self.subTest(key=key):
                self.line_refused(item(**{key: []}), f"items[0].{key}", "empty array")
        self.line_refused(unidentified(candidates=[]), "items[0].candidates", "empty array")

    def test_what_cannot_be_null_is_not(self):
        for key in ("item_id", "bin", "quantity"):
            with self.subTest(key=key):
                self.line_refused(item(**{key: None}), f"items[0].{key}", "must not be null")
        self.line_refused(item(evidence=[None]), "items[0].evidence[0]")

    def test_a_count_is_a_whole_number_of_at_least_one(self):
        for count in (0, -3, 1.5, 2.0, True, "3", None):
            with self.subTest(count=count):
                self.line_refused(item(quantity={"count": count, "method": "counted-by-user"}),
                                  "items[0].quantity.count")

    def test_a_count_is_no_more_than_one_line_holds(self):
        most = validate.INVENTORY_MAX_COUNT
        self.accepted(inventory(item(quantity={"count": most, "method": "weighed"})))
        for count in (most + 1, 10 ** 30):
            with self.subTest(count=count):
                self.line_refused(item(quantity={"count": count, "method": "weighed"}),
                                  "items[0].quantity.count", f"more than {most}")
        # A count too long for Python to print is refused without printing it.
        text = json.dumps(inventory(item())).replace('"count": 1', '"count": 1' + "0" * 5000)
        errors = self.check(text)
        self.assertTrue(errors)
        self.assertTrue(all(len(error) < 400 for error in errors), errors)

    def test_a_method_is_one_the_validator_knows(self):
        self.line_refused(item(quantity={"count": 1, "method": "guessed"}),
                          "items[0].quantity.method")
        for method in validate.INVENTORY_V1_ENUMS["count_method"]:
            with self.subTest(method=method):
                line = labelled(quantity={"count": 5, "method": method})
                self.accepted(inventory(line))

    def test_bin_is_a_boolean_and_never_a_number(self):
        self.accepted(inventory(item(bin=True)))
        for value in (0, 1, "true"):
            with self.subTest(value=value):
                self.line_refused(item(bin=value), "items[0].bin")

    def test_an_item_id_is_a_plain_token(self):
        for item_id in ("Line 1", "-line", "line_1", "", "a" * 65, 7):
            with self.subTest(item_id=item_id):
                self.line_refused(item(item_id=item_id), "items[0].item_id")

    def test_a_part_id_has_the_registrys_shape(self):
        for part_id in ("bme280", "Electronic/bme280", "electronic/../x", "tools/hammer", 7):
            with self.subTest(part_id=part_id):
                self.line_refused(item(part_id=part_id), "items[0].part_id")

    def test_text_fields_have_limits(self):
        self.line_refused(item(location="x" * 201), "items[0].location")
        self.line_refused(item(note="x" * 2001), "items[0].note")
        self.line_refused(item(note="   "), "items[0].note")
        self.accepted(inventory(item(location="Drawer 3, left", note="x" * 2000)))


class IdentityTests(_FileCase):
    """A line names a part and says how it was identified, or names none and claims nothing."""

    def test_a_part_must_be_in_the_registry(self):
        self.line_refused(item(part_id="electronic/ghost"), "items[0].part_id",
                          "is not in the registry")

    def test_an_unidentified_line_may_list_what_it_might_be_or_nothing(self):
        self.accepted(inventory(unidentified()))
        self.accepted(inventory(unidentified(candidates=None)))

    def test_an_unidentified_line_has_no_confidence_class(self):
        for confidence in validate.INVENTORY_V1_ENUMS["confidence"]:
            with self.subTest(confidence=confidence):
                self.line_refused(unidentified(confidence=confidence, evidence=[evidence()]),
                                  "items[0].confidence", "no part_id")

    def test_a_line_that_names_a_part_says_how_it_was_identified(self):
        self.line_refused(item(confidence=None), "items[0].confidence", "is null",
                          "confirmed_by_user")
        self.line_refused(item(confidence="certain"), "items[0].confidence")

    def test_candidates_belong_to_an_unidentified_line(self):
        self.line_refused(item(candidates=["electronic/bmp388"]), "items[0].candidates",
                          "names its part")

    def test_a_candidate_is_a_registry_part_named_once(self):
        self.line_refused(unidentified(candidates=["electronic/ghost"]),
                          "items[0].candidates[0]", "is not in the registry")
        self.line_refused(unidentified(candidates=["electronic/bme280", "electronic/bme280"]),
                          "items[0].candidates", "twice")

    def test_an_item_id_names_one_line(self):
        self.refused(inventory(item(), item(part_id="electronic/bmp388")),
                     "items[1].item_id", "items[0]", "names one line")

    def test_two_lines_may_hold_one_part(self):
        self.accepted(inventory(item(), item(item_id="line-2")))


class EvidenceTests(_FileCase):
    """A confidence class rests on evidence of the right kind, and an entry shows its source."""

    def test_confirmed_by_user_needs_no_evidence(self):
        self.accepted(inventory(item(evidence=None)))
        self.accepted(inventory(item(evidence=[evidence("picture", decoder=None,
                                                        raw_value=None)])))

    def test_decoded_label_rests_on_a_distributors_label(self):
        counted = {"count": 100, "method": "counted-by-user"}
        self.line_refused(labelled(evidence=None, quantity=counted), "items[0].evidence",
                          "distributor-label", "decoded_label")
        for kind in ("own-label", "marking-ocr", "picture"):
            with self.subTest(kind=kind):
                self.line_refused(labelled(evidence=[evidence(kind)], quantity=counted),
                                  "items[0].evidence", "distributor-label")

    def test_inferred_rests_on_a_match_a_marking_or_a_measurement(self):
        for kind in ("module-match", "marking-ocr", "lcr-measurement"):
            with self.subTest(kind=kind):
                self.accepted(inventory(inferred(evidence=[evidence(kind)])))
        self.line_refused(inferred(evidence=None), "items[0].evidence", "inferred")
        self.line_refused(inferred(evidence=[evidence("picture")]), "items[0].evidence",
                          "module-match or marking-ocr or lcr-measurement")

    def test_every_kind_the_tables_name_is_a_kind(self):
        kinds = set(validate.INVENTORY_V1_ENUMS["evidence_kind"])
        self.assertEqual(set(validate.INVENTORY_V1_EVIDENCE_NEEDS), kinds)
        for table in (validate.INVENTORY_V1_CLASS_EVIDENCE, validate.INVENTORY_V1_METHOD_EVIDENCE):
            for wanted in table.values():
                self.assertLessEqual(set(wanted), kinds)
        self.assertLessEqual(set(validate.INVENTORY_V1_CLASS_EVIDENCE),
                             set(validate.INVENTORY_V1_ENUMS["confidence"]))
        methods = set(validate.INVENTORY_V1_ENUMS["count_method"])
        self.assertLessEqual(set(validate.INVENTORY_V1_METHOD_EVIDENCE), methods)
        self.assertLessEqual(set(validate.INVENTORY_V1_COUNTED), methods)

    def test_an_entry_shows_what_its_kind_rests_on(self):
        for kind, needs in validate.INVENTORY_V1_EVIDENCE_NEEDS.items():
            everything_else = {key: None for key in ("image_sha256", "scan_record", "decoder",
                                                     "raw_value") if key not in needs}
            with self.subTest(kind=kind, case="only what it needs"):
                self.accepted(inventory(item(evidence=[evidence(kind, **everything_else)])))
            for field in needs:
                with self.subTest(kind=kind, without=field):
                    self.line_refused(item(evidence=[evidence(kind, **{field: None})]),
                                      f"items[0].evidence[0].{field}", "is null", kind)

    def test_an_unknown_kind_is_refused(self):
        self.line_refused(item(evidence=[evidence("hearsay")]), "items[0].evidence[0].kind")

    def test_a_count_read_from_a_label_needs_the_label(self):
        self.line_refused(item(quantity={"count": 50, "method": "read-from-label"}),
                          "items[0].quantity.method", "read-from-label", "distributor-label")
        self.accepted(inventory(labelled()))

    def test_a_raw_value_of_printable_ascii_is_accepted_whatever_it_says(self):
        for raw in (LABEL_TEXT, "[)>06P123-ABC;Q100", "$(rm -rf ~) `x` | & < > \\ ' \" #",
                    "https://example.invalid/p?id=1", "<script>alert(1)</script>",
                    "-not-an-option", " ", "x" * 1024):
            with self.subTest(raw=raw[:30]):
                self.accepted(inventory(labelled(evidence=[evidence(raw_value=raw)])))

    def test_a_raw_value_is_printable_ascii_of_a_bounded_length(self):
        cases = {"a group separator": "06\x1dP123", "a newline": "a\nb", "a tab": "a\tb",
                 "a letter outside ASCII": "caf\u00e9", "a direction override": "a\u202eb",
                 "a delete": "a\x7fb"}
        for name, raw in cases.items():
            with self.subTest(case=name):
                self.line_refused(labelled(evidence=[evidence(raw_value=raw)]),
                                  "items[0].evidence[0].raw_value", "U+", "printable ASCII")
        self.line_refused(labelled(evidence=[evidence(raw_value="x" * 1025)]),
                          "items[0].evidence[0].raw_value", "1025", "1024")
        self.line_refused(labelled(evidence=[evidence(raw_value="")]),
                          "items[0].evidence[0].raw_value", "is empty")
        for raw in (7, ["a"], {"a": 1}, True):
            with self.subTest(raw=raw):
                self.line_refused(labelled(evidence=[evidence(raw_value=raw)]),
                                  "items[0].evidence[0].raw_value", "not a string")

    def test_a_hash_is_64_lowercase_hex_characters(self):
        for value in ("a" * 63, "A" * 64, "g" * 64, "sha256:" + "a" * 64, 7):
            with self.subTest(value=value):
                self.line_refused(labelled(evidence=[evidence(image_sha256=value)]),
                                  "items[0].evidence[0].image_sha256")
                self.line_refused(
                    labelled(evidence=[evidence(scan_record={"id": "scan-1", "sha256": value})]),
                    "items[0].evidence[0].scan_record.sha256")

    def test_a_scan_record_is_named_by_id_and_hash(self):
        for record in ({"id": "scan-1"}, {"sha256": SHA_SCAN},
                       {"id": "scan-1", "sha256": None}, {"id": None, "sha256": SHA_SCAN},
                       {"id": "../scan", "sha256": SHA_SCAN}, "scan-1"):
            with self.subTest(record=record):
                self.line_refused(labelled(evidence=[evidence(scan_record=record)]),
                                  "items[0].evidence[0].scan_record")

    def test_a_decoder_is_named_with_its_version(self):
        for decoder in ({"name": "invented-decoder"}, {"name": "invented-decoder", "version": None},
                        {"name": "invented-decoder", "version": "latest"},
                        {"name": "x; rm -rf ~", "version": "0.1"},
                        {"name": "--help", "version": "0.1"}):
            with self.subTest(decoder=decoder):
                self.line_refused(labelled(evidence=[evidence(decoder=decoder)]),
                                  "items[0].evidence[0].decoder")


class HistoryTests(_FileCase):

    def history(self, *moments) -> dict:
        return item(history=[{"at": moment, "what": "Invented for a test."}
                             for moment in moments])

    def test_a_history_is_accepted_oldest_first(self):
        self.accepted(inventory(self.history("2026-12-01T09:00:00Z", "2026-12-01T09:00:00Z",
                                             "2026-12-02T00:00:00Z")))

    def test_a_time_is_written_one_way(self):
        for moment in ("2026-12-01", "2026-12-01T09:00:00", "2026-12-01T09:00:00z",
                       "2026-12-01T09:00:00+00:00", "2026-12-01 09:00:00Z",
                       "2026-12-01T09:00:00.5Z", 1796115600, None):
            with self.subTest(moment=moment):
                self.line_refused(self.history(moment), "items[0].history[0].at")

    def test_a_time_is_a_real_moment(self):
        for moment in ("2026-02-30T09:00:00Z", "2026-13-01T09:00:00Z", "2026-12-01T24:00:00Z",
                       "2026-12-01T09:60:00Z"):
            with self.subTest(moment=moment):
                self.line_refused(self.history(moment), "items[0].history[0].at",
                                  "not a moment")

    def test_history_does_not_run_backwards(self):
        self.line_refused(self.history("2026-12-02T00:00:00Z", "2026-12-01T23:59:59Z"),
                          "items[0].history[1].at", "oldest first")

    def test_an_event_says_what_happened(self):
        for what in (None, "", "   ", "x" * 201):
            with self.subTest(what=what):
                self.line_refused(item(history=[{"at": "2026-12-01T09:00:00Z", "what": what}]),
                                  "items[0].history[0].what")


class ContentScanTests(_FileCase):
    """Text the owner writes is display text; text a label wrote stays in raw_value."""

    UNSEEN = ("\n", "\x00", "\x1b", "\u00ad", "\u034f", "\u0600", "\u070f", "\u115f", "\u1160",
              "\u17b4", "\u180b", "\u200b", "\u2028", "\u202e", "\u206a", "\u2800", "\u3164",
              "\ue000", "\ufe0f", "\uffa0", "\ufff0", "\U0001d173", "\U000e0001", "\U000e0080",
              "\u0378", "\ufdd0", "\ufffc", "\U00016fe4", "\U0001d159", "\U0010ffff")

    def test_a_character_that_does_not_show_is_refused_in_every_free_text(self):
        for char in self.UNSEEN:
            text, code = f"shelf{char}2", f"U+{ord(char):04X}"
            cases = {
                "owner": inventory(item(), owner=text),
                "note": inventory(item(), note=text),
                "items[0].note": inventory(item(note=text)),
                "items[0].location": inventory(item(location=text)),
                "items[0].history[0].what": inventory(item(
                    history=[{"at": "2026-12-01T09:00:00Z", "what": text}])),
            }
            for where, doc in cases.items():
                with self.subTest(char=code, where=where):
                    self.refused(doc, f"inventory.json: {where}: ", code, "(T2)")

    def test_every_control_and_format_character_this_python_knows_is_unseen(self):
        missed = [f"U+{point:04X}" for point in range(sys.maxunicode + 1)
                  if unicodedata.category(chr(point)) in validate.INVENTORY_V1_UNSEEN_CATEGORIES
                  and validate.inventory_unseen(chr(point)) is None]
        self.assertEqual(missed, [])

    def test_a_location_of_blank_cells_is_not_a_location(self):
        self.line_refused(item(location="\u2800\u2800"), "items[0].location", "U+2800")
        self.line_refused(item(location="\u00a0 \u3000"), "items[0].location", "is blank")

    def test_text_a_reader_can_see_is_accepted_in_any_script(self):
        for text in ("caf\u00e9 shelf", "\u68da 2", "drawer\u00a03", "bin \U0001f527", "a - b"):
            with self.subTest(text=text):
                self.accepted(inventory(item(location=text, note=text), owner=text, note=text))

    def test_the_link_forms_the_check_knows_are_refused_and_a_bare_host_is_not(self):
        for text in ("ftp://example.invalid", "see www.example.invalid", "javascript:alert(1)",
                     "mailto:a@example.invalid", "data:text/html,x", "file:///c:/x"):
            with self.subTest(refused=text):
                self.line_refused(item(note=text), "items[0].note", "holds a link")
        # Stated in the rules as outside the check, and held here so that the
        # rule's wording and the check move together.
        for text in ("example.invalid/path", "//example.invalid/x", "tel:+15550100"):
            with self.subTest(accepted=text):
                self.accepted(inventory(item(note=text)))

    def test_a_link_outside_a_raw_value_is_refused(self):
        self.line_refused(item(note="see https://example.invalid/datasheet"), "items[0].note",
                          "holds a link", "raw_value")
        self.refused(inventory(item(), note="www.example.invalid"), "note", "holds a link")

    def test_a_script_tag_outside_a_raw_value_is_refused(self):
        self.line_refused(item(location="<script>x</script>"), "items[0].location",
                          "script tag")

    def test_only_an_evidence_entrys_raw_value_is_exempt(self):
        # A field that merely shares the name, somewhere it does not belong.
        errors = self.check(inventory(item(raw_value="https://example.invalid")))
        self.assertTrue(any('unknown field "raw_value"' in error for error in errors), errors)
        self.assertTrue(any("holds a link" in error for error in errors), errors)

    def test_a_file_nested_past_the_cap_is_refused(self):
        deep = "x"
        for _ in range(40):
            deep = [deep]
        self.line_refused(item(note=deep), "nests more than 32 levels deep", "an inventory")


class SchemaTests(unittest.TestCase):

    def test_the_version_1_schema_file_is_generated_from_the_validator(self):
        on_disk = (ROOT / "schema" / "inventory.v1.schema.json").read_bytes().decode("utf-8")
        self.assertEqual(
            on_disk, validate.inventory_schema_v1_text(),
            "schema/inventory.v1.schema.json differs from the validator's tables; run "
            "python scripts/validate.py --write-inventory-v1-schema")

    def test_the_schema_closes_every_object_and_requires_every_field(self):
        defs = validate.inventory_schema_v1_document()["$defs"]
        for name, fields in validate.INVENTORY_V1_OBJECTS.items():
            with self.subTest(object=name):
                self.assertIs(defs[name]["additionalProperties"], False)
                self.assertEqual(defs[name]["required"], list(fields))

    def test_the_schema_carries_the_enums_and_the_raw_value_as_the_validator_holds_them(self):
        defs = validate.inventory_schema_v1_document()["$defs"]
        for name, values in validate.INVENTORY_V1_ENUMS.items():
            with self.subTest(enum=name):
                self.assertEqual(defs[name], {"enum": list(values)})
        self.assertEqual(defs["raw"]["maxLength"], validate.INVENTORY_V1_RAW_LIMIT)
        self.assertEqual(defs["count"], {"type": "integer", "minimum": 1,
                                         "maximum": validate.INVENTORY_MAX_COUNT})

    def test_the_version_0_schema_file_is_untouched_and_still_says_version_0(self):
        schema = json.loads((ROOT / "schema" / "inventory.schema.json").read_text("utf-8"))
        self.assertEqual(schema["properties"]["schema_version"], {"const": 0})


class ReaderTests(_FileCase):
    """advisor.read_inventory: what is owned, what is probably had, what is unnamed."""

    def read(self, doc) -> dict:
        return advisor.read_inventory(self.write(doc), REGISTRY)

    def test_a_version_0_file_is_read_as_it_always_was(self):
        held = self.read({"schema_version": 0, "items": [
            {"part_id": "electronic/bme280", "qty": 2}, {"part_id": "electronic/bme280"},
            {"part_id": "boards/esp32-s3", "qty": 1}]})
        self.assertEqual(held, {"schema_version": 0,
                                "owned": {"electronic/bme280": 3, "boards/esp32-s3": 1},
                                "probably_have": {}, "estimated": None, "unidentified": []})

    def test_a_file_with_no_version_is_read_as_version_0(self):
        self.assertEqual(self.read({"items": [{"part_id": "electronic/bme280"}]})["owned"],
                         {"electronic/bme280": 1})

    def test_version_0_still_stops_on_a_part_outside_the_registry(self):
        with self.assertRaises(SystemExit) as stop:
            self.read({"schema_version": 0, "items": [{"part_id": "boards/ghost"}]})
        self.assertIn("not in the registry", str(stop.exception))

    MALFORMED_V0 = (
        '{"schema_version": 0, "items": [1]}',
        '{"schema_version": 0, "items": null}',
        '{"schema_version": 0, "items": "electronic/bme280"}',
        '{"schema_version": 0, "items": [{"qty": 1}]}',
        '{"schema_version": 0, "items": [{"part_id": ["electronic/bme280"]}]}',
        '{"schema_version": 0, "items": [{"part_id": null}]}',
        '{"schema_version": 0, "items": [{"part_id": 5}]}',
        '{"items": [1]}',
    ) + tuple('{"schema_version": 0, "items": [{"part_id": "electronic/bme280", "qty": %s}]}' % qty
              for qty in ("1e400", "-1e400", "null", "[1]", "-3", "0", '"5"', "true", "0.5", "NaN",
                          "1000001", "1e300", "9" * 4299))

    def test_a_malformed_version_0_file_is_a_refusal_and_not_a_crash(self):
        for text in self.MALFORMED_V0:
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as refusal:
                    self.read(text)
                self.assertIn("not a valid version 0 file, so none of it is read",
                              str(refusal.exception))

    def test_the_reader_refuses_every_version_0_shape_the_validator_refuses(self):
        registered = '{"schema_version": 0, "items": [{"part_id": "electronic/bme280", "qty": %s}]}'
        for text in self.MALFORMED_V0[:7] + (registered % "2", registered % "2.5"):
            with self.subTest(text=text):
                refused_by_validator = bool(validate.check_inventory(self.write(text), IDS))
                try:
                    self.read(text)
                    refused_by_reader = False
                except ValueError:
                    refused_by_reader = True
                self.assertEqual(refused_by_reader, refused_by_validator)

    def test_version_1_lines_without_a_version_are_not_read_as_owned(self):
        for doc in (without(inventory(inferred()), "schema_version"),
                    inventory(inferred(), schema_version=0)):
            with self.subTest(version=doc.get("schema_version")):
                with self.assertRaises(ValueError) as refusal:
                    self.read(doc)
                self.assertIn("which only a version 1 line has", str(refusal.exception))

    def test_a_file_that_cannot_be_opened_is_a_refusal(self):
        folder = Path(self._tmp.name)
        for path in (folder / "absent.json", folder):
            with self.subTest(path=path.name):
                self.assertTrue(validate.check_inventory(path, IDS))
                with self.assertRaises(ValueError) as refusal:
                    advisor.read_inventory(path, REGISTRY)
                self.assertIn("cannot be opened", str(refusal.exception))

    def test_a_refusal_is_never_as_long_as_the_file(self):
        doubled = "{%s}" % ", ".join('"k%d": 1, "k%d": 2' % (n, n) for n in range(5000))
        ghosts = [{"part_id": "boards/ghost-%d" % n} for n in range(5000)]
        cases = {
            "keys": doubled,
            "version": json.dumps({"schema_version": "9" * 100000, "items": []}),
            "lines": json.dumps({"schema_version": 0, "items": [1] * 20000}),
            "parts": json.dumps({"schema_version": 0, "items": ghosts}),
            "part": json.dumps({"schema_version": 0,
                                "items": [{"part_id": "boards/" + "g" * 100000}]}),
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                self.assertGreater(len(text), 50000)
                with self.assertRaises((ValueError, SystemExit)) as refusal:
                    self.read(text)
                self.assertLess(len(str(refusal.exception)), 3000)

    def test_a_version_0_file_with_a_key_written_twice_is_not_read(self):
        text = '{"schema_version": 0, "items": [{"part_id": "electronic/bme280", "qty": 9, "qty": 1}]}'
        with self.assertRaises(ValueError) as refusal:
            self.read(text)
        self.assertIn("appears twice", str(refusal.exception))

    def test_version_1_sorts_lines_by_how_sure_the_file_is(self):
        held = self.read(inventory(
            item(quantity={"count": 2, "method": "counted-by-user"}),
            item(item_id="line-2", quantity={"count": 3, "method": "weighed"}, bin=True),
            labelled(),
            inferred(quantity={"count": 4, "method": "counted-by-user"}),
            unidentified(location="Drawer 3")))
        self.assertEqual(held["schema_version"], 1)
        self.assertEqual(held["owned"], {"electronic/bme280": 5, "electronic/r-0603": 100})
        self.assertEqual(held["probably_have"], {"electronic/bmp388": 4})
        self.assertEqual(held["estimated"], {"electronic/bme280": 3, "electronic/r-0603": 100})
        self.assertEqual(held["unidentified"], [
            {"item_id": "mystery-1", "count": 1, "location": "Drawer 3",
             "candidates": ["electronic/bme280", "electronic/bmp388"]}])

    def test_an_inferred_line_is_never_owned(self):
        held = self.read(inventory(inferred()))
        self.assertEqual(held["owned"], {})
        self.assertEqual(advisor.load_inventory(self.path, REGISTRY), {})

    def test_a_counted_part_has_an_estimate_of_zero_not_a_missing_one(self):
        self.assertEqual(self.read(inventory(item()))["estimated"], {"electronic/bme280": 0})

    def test_an_empty_version_1_inventory_owns_nothing(self):
        held = self.read(inventory())
        self.assertEqual((held["owned"], held["probably_have"], held["unidentified"]),
                         ({}, {}, []))

    def test_nothing_a_label_said_comes_back(self):
        held = self.read(inventory(labelled(), unidentified(evidence=[evidence("picture")])))
        self.assertNotIn(LABEL_TEXT, json.dumps(held))

    def test_an_invalid_version_1_file_is_refused_whole(self):
        good, bad = item(), item(item_id="line-2", part_id="electronic/ghost")
        with self.assertRaises(ValueError) as refusal:
            self.read(inventory(good, bad))
        self.assertIn("none of it is read", str(refusal.exception))
        self.assertIn("items[1].part_id", str(refusal.exception))

    def test_another_version_is_refused_by_name(self):
        for version in (2, "1", True, None):
            with self.subTest(version=version):
                with self.assertRaises(ValueError) as refusal:
                    self.read(inventory(item(), schema_version=version))
                self.assertIn("reads versions 0 and 1", str(refusal.exception))

    def test_a_file_that_cannot_be_read_is_a_refusal_and_never_ends_the_process(self):
        for text in ("[]", "{", '{"schema_version": 1, "schema_version": 0, "items": []}'):
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as refusal:
                    self.read(text)
                self.assertIn("cannot be read", str(refusal.exception))

    def test_a_long_list_of_problems_is_cut_and_says_so(self):
        lines = [item(item_id=f"line-{n}", part_id="electronic/ghost") for n in range(14)]
        with self.assertRaises(ValueError) as refusal:
            self.read(inventory(*lines))
        self.assertIn("14 problem(s)", str(refusal.exception))
        self.assertIn("and 4 more", str(refusal.exception))


class CommandTests(_FileCase):
    """The command lines stop with the reason, and say what they left out of a list."""

    def run_advisor(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["advisor.py", *argv]), \
                mock.patch.object(advisor, "load_registry", return_value=REGISTRY), \
                redirect_stdout(out), redirect_stderr(err):
            try:
                code = advisor.main()
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_the_inventory_command_shows_the_three_groups_apart(self):
        path = self.write(inventory(item(), labelled(), inferred(), unidentified()))
        code, out, _ = self.run_advisor("inventory", "--inventory", str(path))
        self.assertEqual(code, 0)
        owned, _, rest = out.partition("Probably have (inferred, not counted as owned):")
        probably, _, unnamed = rest.partition("Unidentified:")
        self.assertIn("electronic/bme280", owned)
        self.assertIn("100 of these are an estimate, not a count", owned)
        self.assertNotIn("electronic/bmp388", owned)
        self.assertIn("electronic/bmp388", probably)
        self.assertIn("mystery-1", unnamed)
        self.assertNotIn(LABEL_TEXT, out)

    def test_the_json_list_keeps_its_shape_and_says_what_is_not_in_it(self):
        path = self.write(inventory(item(), inferred(), unidentified()))
        code, out, err = self.run_advisor("inventory", "--json", "--inventory", str(path))
        self.assertEqual(code, 0)
        self.assertEqual([(line["part_id"], line["qty"]) for line in json.loads(out)],
                         [("electronic/bme280", 1)])
        self.assertIn("2 inferred or unidentified line(s) are not owned", err)

    def test_a_version_0_list_says_nothing_extra(self):
        path = self.write({"schema_version": 0, "items": [{"part_id": "electronic/bme280"}]})
        code, out, err = self.run_advisor("inventory", "--json", "--inventory", str(path))
        self.assertEqual(code, 0)
        self.assertEqual(set(json.loads(out)[0]), {"part_id", "qty", "name", "capabilities"})
        self.assertNotIn("not owned", err)

    def test_the_largest_counts_a_file_may_hold_still_print(self):
        most = {"count": validate.INVENTORY_MAX_COUNT, "method": "weighed"}
        lines = [item(item_id=f"line-{n}", quantity=most) for n in range(3)]
        path = self.write(inventory(*lines))
        for argv in (("inventory",), ("inventory", "--json")):
            with self.subTest(argv=argv):
                code, out, _ = self.run_advisor(*argv, "--inventory", str(path))
                self.assertEqual(code, 0)
                self.assertIn(str(3 * validate.INVENTORY_MAX_COUNT), out)

    def test_the_advisor_stops_with_the_reason_on_an_invalid_file(self):
        path = self.write(inventory(item(confidence=None)))
        code, out, _ = self.run_advisor("what-can-i-build", "--inventory", str(path))
        self.assertIn("not a valid version 1 file", str(code))
        self.assertIn("items[0].confidence", str(code))
        self.assertEqual(out, "")

    def test_the_planner_exits_2_with_the_reason_on_an_invalid_file(self):
        path = self.write(inventory(item(), schema_version=2))
        out, err = io.StringIO(), io.StringIO()
        argv = ["plan_build.py", "env-monitor-modules", "--inventory", str(path),
                "--as-of", "2026-12-16", "--max-age-days", "90"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(advisor, "load_registry", return_value=REGISTRY), \
                redirect_stdout(out), redirect_stderr(err):
            code = plan_build.main()
        self.assertEqual(code, 2)
        self.assertIn("reads versions 0 and 1", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_the_planner_exits_2_on_a_malformed_version_0_file(self):
        path = self.write('{"schema_version": 0, "items": [1]}')
        out, err = io.StringIO(), io.StringIO()
        argv = ["plan_build.py", "env-monitor-modules", "--inventory", str(path),
                "--as-of", "2026-12-16", "--max-age-days", "90"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(advisor, "load_registry", return_value=REGISTRY), \
                redirect_stdout(out), redirect_stderr(err):
            code = plan_build.main()
        self.assertEqual(code, 2)
        self.assertIn("not a valid version 0 file", err.getvalue())
        self.assertEqual(out.getvalue(), "")


class ShippedExampleTests(unittest.TestCase):

    def setUp(self):
        self.doc = json.loads(EXAMPLE_V1.read_text(encoding="utf-8"))
        self.ids = {line["part_id"] for line in self.doc["items"] if line["part_id"]}
        self.ids.update(c for line in self.doc["items"] for c in line["candidates"] or [])
        self.registry = {part_id: copy.deepcopy(REGISTRY["electronic/bme280"])
                         for part_id in self.ids}

    def test_the_example_is_a_valid_version_1_file(self):
        self.assertEqual(validate.check_inventory(EXAMPLE_V1, self.ids), [])

    def test_the_example_is_valid_against_the_real_registry(self):
        parts = validate.ROOT.parent / "OpenPartsCore"
        if not (parts / "data").exists():
            self.skipTest("OpenPartsCore not checked out alongside this repo")
        ids, _ = validate.load_registry(parts)
        self.assertEqual(validate.check_inventory(EXAMPLE_V1, ids), [])

    def test_the_example_owns_exactly_what_the_version_0_example_owns(self):
        self.assertEqual(advisor.load_inventory(EXAMPLE_V1, self.registry),
                         advisor.load_inventory(EXAMPLE_V0, self.registry))

    def test_the_example_carries_no_evidence_and_no_history(self):
        # Nothing in the example was scanned, so it shows no scan.
        for line in self.doc["items"]:
            with self.subTest(item=line["item_id"]):
                self.assertIsNone(line["evidence"])
                self.assertIsNone(line["history"])
                self.assertIn(line["confidence"], ("confirmed_by_user", None))

    def test_the_example_shows_an_estimate_and_an_unnamed_thing(self):
        held = advisor.read_inventory(EXAMPLE_V1, self.registry)
        self.assertEqual({part: n for part, n in held["estimated"].items() if n},
                         {"electronic/r-0603": 100, "electronic/c-0603": 100})
        self.assertEqual([line["item_id"] for line in held["unidentified"]],
                         ["unmarked-breakout"])
        self.assertEqual(held["probably_have"], {})

    def test_a_new_store_starts_with_an_empty_version_1_inventory(self):
        # ADR-0018. Until then init wrote version 0, as ADR-0015 left it.
        import store
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store" / "inventory.json"
            store.init(path.parent)
            written = json.loads(path.read_text(encoding="utf-8"))
            problems = validate.check_inventory(path, set())
        self.assertEqual(written, {"schema_version": 1, "owner": None, "note": None,
                                   "items": None})
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
