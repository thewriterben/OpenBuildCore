"""The lists and patterns this repository shares with OpenPartsCore stay equal.

OpenPartsCore is the one catalogue of parts. This repository reads its records
live and keeps no copy of them, but it does keep copies of three things that
say what a part reference looks like, and nothing held those copies equal:

- the namespace list (boards, electronic, mechanical, material), written inside
  every part id pattern here and as a list in OpenPartsCore's schema;
- the part id pattern, in its version 0 and its bounded version 1 form;
- the pin name pattern: OpenPartsCore's is the pin half of this repository's
  version 1 endpoint pattern, "<ref>.<pin name>".

What is read from OpenPartsCore is its schema file alone. Its own tests hold
that file equal to its validator (scripts/test_module_record.py there), and
schema/project.v1.schema.json here is generated from the tables in
scripts/validate.py and held to them by test_manifest_v1.py, so the tables are
what is compared for version 1.

The comparison is `disagreements`, a function of the two sets of copies, so the
tests can hand it an edited copy and see it object. A check that never objects
reads as coverage and provides none.
"""
import copy
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import validate  # noqa: E402

ROOT = validate.ROOT
PARTS = ROOT.parent / "OpenPartsCore"

# "(a|b|c)/slug" or "(?:a|b|c)/slug": the group kind is spelling, not meaning.
_PART_ID_SHAPE = re.compile(r"\((?:\?:)?(?P<names>[a-z]+(?:\|[a-z]+)*)\)/(?P<slug>.+)")


def unanchored(pattern: str) -> str:
    """A pattern without the ^ and $ a schema file writes around it."""
    if pattern.startswith("^"):
        pattern = pattern[1:]
    if pattern.endswith("$"):
        pattern = pattern[:-1]
    return pattern


def split_part_id(pattern: str):
    """A part id pattern as (namespace names, slug pattern), or None when the
    pattern is not written as a group of names, a slash and a slug."""
    match = _PART_ID_SHAPE.fullmatch(unanchored(pattern))
    if match is None:
        return None
    return match["names"].split("|"), match["slug"]


def _schema(name: str) -> dict:
    return json.loads((ROOT / "schema" / name).read_text(encoding="utf-8"))


def ours() -> dict:
    """This repository's copies, each with the place it was read from."""
    inventory = _schema("inventory.schema.json")
    project = _schema("project.schema.json")
    return {
        "id_v0": [
            ("OpenBuildCore scripts/validate.py ID_RE", validate.ID_RE.pattern),
            ("OpenBuildCore schema/inventory.schema.json part_id",
             inventory["properties"]["items"]["items"]["properties"]["part_id"]["pattern"]),
            ("OpenBuildCore schema/project.schema.json part_id",
             project["properties"]["requires"]["items"]["properties"]["part_id"]["pattern"]),
        ],
        "id_v1": [
            ("OpenBuildCore scripts/validate.py V1_PATTERNS['part_id']",
             validate.V1_PATTERNS["part_id"]),
        ],
        "ref": validate.V1_PATTERNS["ref"],
        "endpoint": validate.V1_PATTERNS["endpoint"],
    }


def theirs(schema: dict) -> dict:
    """OpenPartsCore's copies, read from its schema/part.schema.json."""
    bounded = [rule["else"]["properties"]["id"]["pattern"] for rule in schema["allOf"]
               if "id" in rule.get("else", {}).get("properties", {})]
    if len(bounded) != 1:
        raise AssertionError(
            "OpenPartsCore schema/part.schema.json: expected one version 1 bound on the id "
            f"under allOf, found {len(bounded)}")
    pin = schema["$defs"]["module"]["properties"]["pins"]["items"]["properties"]["name"]
    return {
        "namespaces": schema["properties"]["namespace"]["enum"],
        "id_v0": schema["properties"]["id"]["pattern"],
        "id_v1": bounded[0],
        "pin_name": pin["pattern"],
    }


def mirror(local: dict) -> dict:
    """What OpenPartsCore's copies would be if they agreed with this
    repository's validator: the starting point for the hand-edit tests."""
    names, _ = split_part_id(local["id_v0"][0][1])
    pin = local["endpoint"][len(local["ref"] + r"\."):]
    return {
        "namespaces": list(names),
        "id_v0": local["id_v0"][0][1],
        "id_v1": "^" + local["id_v1"][0][1] + "$",
        "pin_name": "^" + pin + "$",
    }


def disagreements(local: dict, parts: dict) -> list:
    """Every place the two repositories' copies differ, as one line each."""
    found = []
    names = sorted(parts["namespaces"])
    for version, label in (("id_v0", "version 0"), ("id_v1", "version 1")):
        their_where = f"OpenPartsCore schema/part.schema.json {label} id"
        their_split = split_part_id(parts[version])
        if their_split is None:
            found.append(f"{their_where}: not a part id pattern: {parts[version]!r}")
        for where, pattern in [(their_where, parts[version])] + local[version]:
            split = split_part_id(pattern)
            if split is None:
                if where != their_where:
                    found.append(f"{where}: not a part id pattern: {pattern!r}")
                continue
            if sorted(split[0]) != names:
                found.append(f"{where}: names the namespaces {sorted(split[0])}, "
                             f"OpenPartsCore's list is {names}")
            if their_split is not None and split[1] != their_split[1]:
                found.append(f"{where}: the {label} slug is {split[1]!r}, "
                             f"OpenPartsCore's is {their_split[1]!r}")
    prefix = local["ref"] + r"\."
    if not local["endpoint"].startswith(prefix):
        found.append("OpenBuildCore scripts/validate.py V1_PATTERNS['endpoint']: does not "
                     "start with the ref pattern and a dot, so its pin half cannot be read")
    else:
        pin = local["endpoint"][len(prefix):]
        if pin != unanchored(parts["pin_name"]):
            found.append("OpenBuildCore scripts/validate.py V1_PATTERNS['endpoint']: the pin "
                         f"half is {pin!r}, OpenPartsCore's pin name pattern is "
                         f"{unanchored(parts['pin_name'])!r}")
    return found


def when_parts_missing(environ) -> str:
    """What the comparison with OpenPartsCore does when that repository is not
    checked out beside this one: "skip" or "fail".

    On a person's machine it skips, as the other tests that read OpenPartsCore
    do. On a CI runner (GitHub Actions sets CI) it fails: a skip there would
    report the agreement as checked when nothing was compared. The workflow's
    own guard step fails first today; this holds if that step is ever moved."""
    return "fail" if environ.get("CI") else "skip"


class ThisRepositoryTests(unittest.TestCase):
    """Runs with no OpenPartsCore beside it: this repository's own copies."""

    def test_this_repositorys_copies_agree_with_each_other(self):
        local = ours()
        self.assertEqual(disagreements(local, mirror(local)), [])


class HandEditTests(unittest.TestCase):
    """Each kind of drift is objected to, and names the place."""

    def setUp(self):
        self.local = ours()
        self.parts = mirror(self.local)
        self.assertEqual(disagreements(self.local, self.parts), [])

    def found(self) -> list:
        return disagreements(self.local, self.parts)

    def test_a_namespace_added_to_openpartscores_list(self):
        self.parts["namespaces"].append("optical")
        found = self.found()
        # Every pattern in both repositories now names too few.
        self.assertEqual(len(found), 6, found)
        self.assertTrue(all("OpenPartsCore's list is" in line for line in found), found)

    def test_the_order_of_the_list_is_not_a_difference(self):
        self.parts["namespaces"].reverse()
        self.assertEqual(self.found(), [])

    def test_a_namespace_dropped_from_one_schema_file_here(self):
        where, pattern = self.local["id_v0"][1]
        self.local["id_v0"][1] = (where, pattern.replace("|material", ""))
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("schema/inventory.schema.json", found[0])
        self.assertIn("names the namespaces", found[0])

    def test_a_namespace_added_to_openpartscores_pattern_only(self):
        self.parts["id_v1"] = self.parts["id_v1"].replace("|material", "|material|optical")
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("OpenPartsCore schema/part.schema.json version 1 id", found[0])

    def test_a_namespace_written_twice(self):
        where, pattern = self.local["id_v0"][2]
        self.local["id_v0"][2] = (where, pattern.replace("(boards|", "(boards|boards|"))
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("schema/project.schema.json", found[0])

    def test_the_version_0_slug_changed_here(self):
        where, pattern = self.local["id_v0"][0]
        self.local["id_v0"][0] = (where, pattern.replace("[a-z0-9._-]*", "[a-z0-9._-]+"))
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("ID_RE", found[0])
        self.assertIn("version 0 slug", found[0])

    def test_the_version_1_bound_changed_in_openpartscore(self):
        self.parts["id_v1"] = self.parts["id_v1"].replace("{0,63}", "{0,64}")
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("V1_PATTERNS['part_id']", found[0])
        self.assertIn("version 1 slug", found[0])

    def test_the_version_1_bound_changed_here(self):
        where, pattern = self.local["id_v1"][0]
        self.local["id_v1"][0] = (where, pattern.replace("{0,63}", "{0,31}"))
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("version 1 slug", found[0])

    def test_the_group_kind_is_not_a_difference(self):
        self.parts["id_v1"] = self.parts["id_v1"].replace("(?:", "(")
        self.assertNotIn("(?:", self.parts["id_v1"])
        self.assertEqual(self.found(), [])

    def test_a_pattern_that_is_no_longer_a_part_id_pattern(self):
        self.parts["id_v0"] = "^[a-z]+/[a-z0-9]+$"
        found = self.found()
        self.assertTrue(any("not a part id pattern" in line for line in found), found)
        where, _ = self.local["id_v0"][1]
        self.parts = mirror(ours())
        self.local["id_v0"][1] = (where, "^.*$")
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("schema/inventory.schema.json", found[0])
        self.assertIn("not a part id pattern", found[0])

    def test_the_pin_name_length_changed_in_openpartscore(self):
        self.parts["pin_name"] = self.parts["pin_name"].replace("{0,23}", "{0,24}")
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("pin half", found[0])

    def test_the_pin_half_changed_here(self):
        self.local["endpoint"] = self.local["endpoint"].replace("[A-Za-z0-9+]", "[A-Za-z0-9]")
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("pin half", found[0])

    def test_an_endpoint_that_no_longer_starts_with_the_ref(self):
        self.local["ref"] = "[A-Z]" + self.local["ref"]
        found = self.found()
        self.assertEqual(len(found), 1, found)
        self.assertIn("cannot be read", found[0])

    def test_the_schema_reader_refuses_a_schema_with_no_version_1_bound(self):
        schema = {"allOf": [{"if": {}, "then": {}}]}
        with self.assertRaises(AssertionError) as caught:
            theirs(schema)
        self.assertIn("expected one version 1 bound", str(caught.exception))


class MissingCheckoutTests(unittest.TestCase):
    """With no OpenPartsCore beside this repository: a skip on a person's
    machine, a failure on a CI runner."""

    def test_the_rule(self):
        self.assertEqual(when_parts_missing({}), "skip")
        self.assertEqual(when_parts_missing({"CI": ""}), "skip")
        self.assertEqual(when_parts_missing({"CI": "true"}), "fail")

    def outcome(self, ci):
        """What the comparison's set-up raises when the checkout is absent."""
        here = sys.modules[__name__]
        with mock.patch.object(here, "PARTS", ROOT / "no-such-folder"), \
                mock.patch.dict(os.environ):
            os.environ.pop("CI", None)
            if ci is not None:
                os.environ["CI"] = ci
            try:
                OpenPartsCoreTests.setUpClass()
            except (unittest.SkipTest, AssertionError) as raised:
                return type(raised)
        return None

    def test_a_missing_checkout_is_a_skip_off_ci(self):
        self.assertIs(self.outcome(None), unittest.SkipTest)

    def test_a_missing_checkout_is_a_failure_on_ci(self):
        self.assertIs(self.outcome("true"), AssertionError)


class OpenPartsCoreTests(unittest.TestCase):
    """The comparison itself, against the checkout beside this repository."""

    @classmethod
    def setUpClass(cls):
        path = PARTS / "schema" / "part.schema.json"
        if not path.exists():
            message = "OpenPartsCore not checked out alongside this repo"
            if when_parts_missing(os.environ) == "fail":
                raise AssertionError(message)
            raise unittest.SkipTest(message)
        cls.schema = json.loads(path.read_text(encoding="utf-8"))

    def test_the_two_repositories_agree(self):
        self.assertEqual(disagreements(ours(), theirs(self.schema)), [])

    def test_the_reader_finds_all_four_of_openpartscores_copies(self):
        parts = theirs(copy.deepcopy(self.schema))
        self.assertEqual(sorted(parts), ["id_v0", "id_v1", "namespaces", "pin_name"])
        self.assertTrue(all(parts.values()), parts)


if __name__ == "__main__":
    unittest.main()
