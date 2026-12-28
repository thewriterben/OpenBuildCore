"""Schema version 1 of the project manifest: the version switch, the fixture, hostile samples.

The fixture, tests/fixtures/env-monitor-modules.json, is shaped like the studio
plan's env-monitor-modules illustration (section 7, C1). It stays a test fixture
until A2 puts the real project in data/projects/ (ADR-0008). Every hostile
sample is the fixture with one thing changed, and the fixture on its own is
accepted, so each refusal comes from that change.

Row A1's hostile samples, each refused by name: a script link, a G-code
attachment, a path that climbs out, a string with shell metacharacters in a
field that can reach a command line (SEC-12's "; calc"), mains wiring in a
guided-tier project, and a missing refusal-category declaration on an imported
project.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import validate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "env-monitor-modules.json"
SHA = "0" * 64
# The projects data/projects held before version 1 existed. They are not
# rewritten: a version 0 file stays a version 0 file (ADR-0008).
SHIPPED_AS_VERSION_0 = {
    "bird-feeder-cam", "camera-trap", "desk-air-quality", "env-monitor",
    "lora-relay", "macro-keypad", "soil-moisture-nodes", "two-node-mesh",
}

# A stand-in registry. The fixture's parts are placeholders, so it is checked
# against their ids rather than against the shipped registry.
IDS = {
    "boards/placeholder-development-board",
    "electronic/placeholder-climate-sensor-breakout",
    "electronic/placeholder-pin-compatible-breakout",
    "electronic/placeholder-four-way-lead",
    "electronic/placeholder-display",
}
CAPS = {"gpio", "sensor_read"}
# What each fixture part provides, as validate.load_provides gives it.
PROVIDES = {
    "boards/placeholder-development-board": frozenset({"gpio"}),
    "electronic/placeholder-climate-sensor-breakout": frozenset({"sensor_read"}),
    "electronic/placeholder-pin-compatible-breakout": frozenset({"sensor_read"}),
    "electronic/placeholder-four-way-lead": frozenset(),
    "electronic/placeholder-display": frozenset(),
}
# Each fixture part whose record lists its pins, as validate.load_pins gives
# it. The board and the lead list none, so their wire ends are unchecked.
PINS = {
    "electronic/placeholder-climate-sensor-breakout": ("VIN", "GND", "SDA", "SCL"),
    "electronic/placeholder-display": ("VCC", "GND", "SDA", "SCL"),
}

DELETE = object()


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def changed(*changes) -> dict:
    """The fixture with each (path, value) applied; a path is keys and indexes, DELETE removes."""
    document = fixture()
    for path, value in changes:
        target = document
        for key in path[:-1]:
            target = target[key]
        if value is DELETE:
            del target[path[-1]]
        else:
            target[path[-1]] = value
    return document


def location(path) -> str:
    """Where the validator reports a field: bom[0].ref, firmware.core.name."""
    text = ""
    for key in path:
        if isinstance(key, int):
            text += f"[{key}]"
        else:
            text += f".{key}" if text else key
    return text


def source(url: str) -> dict:
    return {"source": {"url": url, "sha256": SHA}, "derived_from": None}


class _Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def check(self, document, name="env-monitor-modules") -> list:
        """Write a document (parsed, JSON text or raw bytes) as name.json and check it."""
        if not isinstance(document, (str, bytes)):
            document = json.dumps(document)
        if isinstance(document, str):
            document = document.encode("utf-8")
        path = self.folder / f"{name}.json"
        path.write_bytes(document)
        return validate.check_project(path, IDS, CAPS, PROVIDES, PINS)

    def assertRefused(self, errors, *fragments):
        """One error carries every fragment."""
        if not any(all(fragment in error for fragment in fragments) for error in errors):
            self.fail(f"no error carries all of {fragments!r}; the errors were:\n  "
                      + "\n  ".join(errors or ["(none)"]))

    def assertAccepted(self, errors):
        self.assertEqual(errors, [], "\n".join(errors))

    def refuses(self, *cases):
        """Each case is (label, document, fragment, ...): the document is refused with them."""
        for label, document, *fragments in cases:
            with self.subTest(label):
                self.assertRefused(self.check(document), *fragments)


class VersionSwitchTests(_Case):
    """Version 0 files get version 0's rules, version 1 files version 1's, and others neither."""

    def test_the_fixture_validates_as_schema_version_1(self):
        document = fixture()
        self.assertEqual(document["schema_version"], 1)
        # env-monitor stays the custom-board project; the build from modules
        # is a project of its own (CMP-06).
        self.assertEqual(document["id"], "env-monitor-modules")
        self.assertAccepted(self.check(document))

    def test_version_0_files_are_checked_by_version_0_rules(self):
        # An empty related_designs list is valid in version 0, where two
        # shipped projects write it, and refused in version 1. The same field
        # under each version shows which rules ran.
        version_0 = {"schema_version": 0, "id": "thing", "name": "Thing",
                     "description": "A thing.", "requires": [{"capability": "gpio", "qty": 1}],
                     "related_designs": []}
        self.assertAccepted(self.check(version_0, name="thing"))
        self.assertRefused(self.check(changed((("related_designs",), []))),
                           ": related_designs: ", "is an empty array")

    def test_a_file_without_a_version_is_a_version_0_file(self):
        self.assertRefused(self.check(changed((("schema_version",), DELETE))),
                           "missing required field 'schema_version'")

    def test_the_shipped_projects_reach_the_rules_of_their_version(self):
        # The full check against the registry is CI's validate step. This one
        # needs no registry: it asks only which rules each file reaches. The
        # eight projects that shipped before version 1 stay version 0 files;
        # every later one (env-monitor-modules is the first, studio plan row
        # A2) is version 1. With an empty registry a version 1 file's parts
        # are all unknown, and only the version 1 rules look at the bom. A
        # version 1 project with no bom (webcam-stand) has no parts to be
        # unknown, so it is asked the other thing only version 1 does: a copy
        # with one field nothing defines is refused as a closed object.
        projects = sorted((ROOT / "data" / "projects").glob("*.json"))
        self.assertLessEqual(SHIPPED_AS_VERSION_0, {path.stem for path in projects})
        self.assertLessEqual({"env-monitor-modules", "webcam-stand", "scan-bench"},
                             {path.stem for path in projects})
        for path in projects:
            with self.subTest(project=path.name):
                document = json.loads(path.read_text(encoding="utf-8"))
                version = document["schema_version"]
                errors = validate.check_project(path, set(), set(), {}, {})
                self.assertEqual([e for e in errors if "version" in e], [])
                if path.stem in SHIPPED_AS_VERSION_0:
                    self.assertEqual(version, 0)
                    self.assertEqual([e for e in errors if ": bom[" in e], [])
                elif document["bom"] is not None:
                    self.assertEqual(version, 1)
                    self.assertTrue(any(": bom[" in e for e in errors), errors)
                else:
                    self.assertEqual(version, 1)
                    self.assertAccepted(errors)
                    self.assertRefused(self.check(dict(document, colour="red"), name=path.stem),
                                       'unknown field "colour"', "version 1 objects are closed")

    def test_an_unknown_version_fails_loudly_and_names_the_version(self):
        for version in (2, 7, -1, 10**30):
            with self.subTest(version=version):
                errors = self.check(changed((("schema_version",), version)))
                self.assertEqual(len(errors), 1, errors)
                self.assertRefused(
                    errors, f"schema_version {version} is not a version this validator knows")

    def test_a_version_that_is_not_an_integer_is_refused(self):
        # In Python True == 1 and 0.0 == 0, so a switch written as
        # `version == 1` would read these as versions. JSON does not.
        for version in (True, False, 1.0, 0.0, "1", None, [1]):
            with self.subTest(version=version):
                errors = self.check(changed((("schema_version",), version)))
                self.assertEqual(len(errors), 1, errors)
                self.assertRefused(errors, "not an integer")

    def test_a_version_written_twice_is_refused(self):
        text = json.dumps(fixture()).replace(
            '"schema_version": 1', '"schema_version": 0, "schema_version": 1', 1)
        self.assertRefused(self.check(text), "schema_version appears twice")


class HostileSampleTests(_Case):
    """Row A1's hostile samples, and SEC-12's "; calc", each refused by name."""

    def test_a_script_link_is_refused(self):
        for url in ("https://example.org/tools/install.sh",
                    "https://example.org/tools/Setup.PS1",
                    "https://example.org/tools/run.bat"):
            with self.subTest(source=url):
                self.assertRefused(self.check(changed((("provenance",), source(url)))),
                                   ": provenance.source.url: ", "which marks a script")
        self.refuses(
            ("javascript", changed((("steps", 0, "text"), "Then open javascript:alert(1)")),
             ": steps[0].text: ", "holds a link"),
            ("script tag", changed((("steps", 0, "text"), "Paste <script>run()</script> in")),
             ": steps[0].text: ", "holds a script tag"),
            ("spaced tag", changed((("deploy", "mounting"), "Paste < SCRIPT src=run> in")),
             ": deploy.mounting: ", "holds a script tag"))

    def test_any_other_link_is_refused(self):
        text = ("steps", 0, "text")
        self.refuses(*(
            (sample, changed((text, sample)), ": steps[0].text: ", "holds a link")
            for sample in ("Read https://example.org/guide first.", "See www.example.org.",
                           "Write to mailto:someone", "Load data:text/html,hi", "file:///C:/x")))
        self.refuses(*(
            (url, changed((("provenance",), source(url))), ": provenance.source.url: ", refusal)
            for url, refusal in (
                ("http://example.org/case.3mf", "is plain http"),
                ("ftp://example.org/case.3mf", "is not an https link"),
                ("https://example.org/case.3mf?v=2", "has a query or a fragment"),
                ("https://example.org/case.3mf#top", "has a query or a fragment"),
                ("https://user@example.org/case.3mf", "carries user information"),
                ("https://example.org/%2e%2e/case.3mf", "is percent-encoded"),
                ("https://127.0.0.1/case.3mf", "names its host by number"),
                ("https://0x7f.1/case.3mf", "names its host by number"),
                ("https://[::1]/case.3mf", "names its host by number"),
                ("https://example.org/a/../case.3mf", "has a '.' or '..' segment"))))
        # The one link a manifest may hold: https, one file, pinned by its hash.
        self.assertAccepted(self.check(changed(
            (("provenance",), source("https://example.org/designs/env-monitor/case.3mf")))))

    def test_a_gcode_attachment_is_refused(self):
        for path in ("models/case.gcode", "models/case.gcode.3mf", "models/case.bgcode",
                     "models/CASE.GCO"):
            part = dict(fixture()["printed_parts"][0], model=None, params=None,
                        file={"path": path, "sha256": SHA})
            with self.subTest(file=path):
                self.assertRefused(self.check(changed((("printed_parts", 0), part))),
                                   ": printed_parts[0].file.path: ", "which marks G-code")
        self.refuses(
            ("source", changed((("provenance",), source("https://example.org/plate.gcode.3mf"))),
             ": provenance.source.url: ", "which marks G-code"),
            ("inline move", changed((("deploy", "mounting"), "Send G1 X10 Y10 E5 first.")),
             ": deploy.mounting: ", "holds G-code"),
            ("inline heat", changed((("steps", 0, "text"), "Start with M104 S200.")),
             ": steps[0].text: ", "holds G-code"))
        # The same file as a model is accepted: the refusal is the G-code's.
        part = dict(fixture()["printed_parts"][0], model=None, params=None,
                    file={"path": "models/case.3mf", "sha256": SHA})
        self.assertAccepted(self.check(changed((("printed_parts", 0), part))))

    def test_a_binary_is_refused(self):
        self.refuses(*(
            (sketch, changed((("firmware", "sketch"), sketch)), ": firmware.sketch: ",
             "which marks an executable or a firmware image")
            for sketch in ("firmware/blink.bin", "firmware/blink.uf2", "firmware/blink.hex")))
        self.refuses(("encoded run", changed((("description",), "QUJD" * 40)),
                      ": description: ", "holds a long encoded run"))

    def test_a_path_that_climbs_out_is_refused(self):
        part = dict(fixture()["printed_parts"][0], model=None, params=None,
                    file={"path": "../case.stl", "sha256": SHA})
        self.refuses(
            *((f"{location(path)} {value}", changed((path, value)), f": {location(path)}: ",
               "climbs out of the project folder", "(T2)")
              for path, extension in ((("steps", 2, "pictures", 0, "path"), "png"),
                                      (("firmware", "sketch"), "ino"))
              for value in (f"../secret.{extension}", f"pictures/../../secret.{extension}",
                            f"a/b/../../../secret.{extension}")),
            ("printed file", changed((("printed_parts", 0), part)),
             ": printed_parts[0].file.path: ", "climbs out of the project folder"))

    def test_a_path_that_leaves_the_project_another_way_is_refused(self):
        picture = ("steps", 2, "pictures", 0, "path")
        self.refuses(*(
            (value, changed((picture, value)), ": steps[2].pictures[0].path: ", refusal)
            for value, refusal in (
                ("/etc/passwd.png", "is absolute"),
                ("C:/Windows/win.png", "is absolute"),
                ("C:win.png", "is absolute"),
                ("//server/share/x.png", "is absolute"),
                ("\\\\server\\share\\x.png", "is absolute"),
                ("~/x.png", "is absolute"),
                ("pictures\\..\\x.png", "uses a backslash"),
                ("./x.png", "an empty or '.' segment"),
                ("pictures//x.png", "an empty or '.' segment"),
                ("pictures/x.png/", "an empty or '.' segment"),
                ("%2e%2e/x.png", "(SEC-12)"),
                ("\uff0e\uff0e/x.png", "path segment pattern"),
                ("pictures/CON.png", "a Windows device name"),
                ("pictures/lpt1.webp", "a Windows device name"),
                ("pictures/step.svg", "is not allowed here"))))

    def test_shell_metacharacters_are_refused_in_fields_that_can_reach_a_command_line(self):
        # SEC-12: arguments go to a program as a list, never through a shell.
        # These fields are refused anyway, so a slip in that rule is not an
        # injection.
        fields = (
            ("id",), ("name",), ("tools", 0), ("skills", 0),
            ("requires", 0, "part_id"), ("requires", 3, "make"), ("requires", 3, "material"),
            ("bom", 0, "ref"), ("bom", 0, "part_id"), ("bom", 0, "role"),
            ("bom", 1, "alternates", 0), ("bom", 1, "distributor_hints", 0, "source"),
            ("bom", 1, "distributor_hints", 0, "value"),
            ("printed_parts", 0, "ref"), ("printed_parts", 0, "model"),
            ("printed_parts", 0, "params", "board"), ("printed_parts", 0, "material"),
            ("printed_parts", 0, "fit_critical", 0),
            ("wiring", 0, "net"), ("wiring", 0, "from"),
            ("steps", 0, "parts", 0), ("steps", 2, "check", "against"),
            ("steps", 2, "pictures", 0, "path"),
            ("firmware", "board"), ("firmware", "sketch"), ("firmware", "core", "name"),
            ("firmware", "core", "version"), ("firmware", "libraries", 0, "name"),
            ("firmware", "libraries", 0, "version"),
        )
        self.refuses(*(
            (location(path), changed((path, "x; calc")), f": {location(path)}: ", "(SEC-12)")
            for path in fields))
        self.refuses(
            ("policy category", changed((("policy_categories",), ["weapons.firearms; calc"])),
             "(SEC-12)"),
            ("secret name", changed((("firmware", "secrets"), ["WIFI_PASSWORD; calc"])),
             "(SEC-12)"),
            ("parameter name", changed((("printed_parts", 0, "params"), {"board; calc": "U1"})),
             "(SEC-12)"))

    def test_every_shell_form_is_refused(self):
        library = ("firmware", "libraries", 0, "name")
        self.refuses(*(
            (repr(value), changed((library, value)), ": firmware.libraries[0].name: ", "(SEC-12)")
            for value in ("$(calc)", "`calc`", "x && calc", "x || calc", "x | calc", "x & calc",
                          "x > out", "x < in", "x\ncalc", "x\rcalc", "%COMSPEC%", "!calc",
                          "x'calc", 'x"calc', "x\\calc", "x#calc", "~calc", "x*", "x?")))
        self.refuses(
            ("option", changed((library, "-rf")), "starts with '-'"),
            ("long option", changed((library, "--output=calc")), "starts with '-'"),
            ("option segment", changed((("firmware", "sketch"), "firmware/-rf.ino")),
             "starts with '-'"))

    def test_mains_wiring_in_a_guided_tier_project_is_refused(self):
        samples = [
            ("mains supply at rung 1", changed((("power", "supply"), "mains"))),
            ("mains step hazard at rung 1",
             changed((("steps", 3, "hazards"), [{"kind": "mains", "level": "high"}]))),
            ("mains safety hazard at rung 2", changed(
                (("rung",), 2), (("safety",), {"level": "high", "hazards": [
                    {"kind": "electrical", "level": "low"}, {"kind": "mains", "level": "high"}]}))),
            ("rung that cannot be read", changed((("rung",), "1"), (("power", "supply"), "mains"))),
        ]
        for net in ("MAINS_L", "mains_in", "230VAC", "AC_N", "LIVE", "Neutral"):
            for rung in (1, 2):
                document = changed((("rung",), rung))
                document["wiring"].append({"net": net, "from": "U1.VIN", "to": "U3.VIN"})
                samples.append((f"net {net} at rung {rung}", document))
        self.refuses(*((label, document, ": safety: ",
                        "the guided tiers contain no mains wiring at all")
                       for label, document in samples))
        self.assertRefused(self.check(samples[3][1]),
                           "cannot be read, so it is held to the guided rule")

    def test_mains_at_rungs_3_and_4_is_allowed_and_declared(self):
        for rung in (3, 4):
            with self.subTest(rung=rung):
                document = changed((("rung",), rung), (("power", "supply"), "mains"),
                                   (("power", "voltage_v"), 230))
                self.assertRefused(self.check(document), ": safety.hazards: ",
                                   "declares no mains hazard here")
                document["safety"] = {"level": "high", "hazards": [
                    {"kind": "electrical", "level": "low"}, {"kind": "mains", "level": "high"}]}
                self.assertAccepted(self.check(document))

    def test_an_imported_project_without_a_refusal_category_declaration_is_refused(self):
        declaration = "needs a person's refusal-category declaration"
        self.refuses(
            ("imported, null", changed((("trust",), "imported")),
             ": policy_categories: ", f"an imported project {declaration}"),
            ("user-defined, null", changed((("trust",), "user-defined")),
             ": policy_categories: ", f"a user-defined project {declaration}"),
            ("unreadable trust, null", changed((("trust",), "official")),
             ": policy_categories: ", f"a project not marked catalogue {declaration}"))
        errors = self.check(changed((("trust",), "imported"), (("policy_categories",), DELETE)))
        self.assertRefused(errors, 'missing field "policy_categories"')
        self.assertRefused(errors, f"an imported project {declaration}")

    def test_a_declaration_a_person_made_is_accepted(self):
        for trust in ("imported", "user-defined"):
            for declared in (["none"], ["weapons.firearms"], ["regulated.rf", "covert.surveillance"]):
                with self.subTest(trust=trust, declared=declared):
                    self.assertAccepted(self.check(changed(
                        (("trust",), trust), (("policy_categories",), declared))))
        # A catalogue project's null is the catalogue's own "none" (PD-5).
        self.assertIsNone(fixture()["policy_categories"])
        self.assertAccepted(self.check(fixture()))

    def test_a_declaration_that_contradicts_itself_is_refused(self):
        self.refuses(*(
            (str(declared), changed((("trust",), "imported"), (("policy_categories",), declared)),
             ": policy_categories: ", refusal)
            for declared, refusal in ((["none", "weapons.firearms"], "alongside"),
                                      (["regulated.rf", "regulated.rf"], "repeats"),
                                      ([], "is an empty array"))))

    def test_a_price_or_a_flash_setting_is_refused(self):
        self.refuses(*(
            (location(path), changed((path, 4)), f'unknown field "{path[-1]}"',
             "a manifest never stores a price (C1)")
            for path in (("bom", 0, "unit_price"), ("bom", 0, "currency"),
                         ("requires", 0, "price"), ("cost",))))
        self.refuses(*(
            (key, changed((("firmware", key), "COM3")), f'unknown field "{key}"', "(SEC-12)")
            for key in ("port", "fqbn", "upload_command", "build_properties")))


class StructureTests(_Case):
    """Version 1's own rules, one sample each."""

    def test_objects_are_closed_and_written_out(self):
        self.refuses(
            ("unknown field", changed((("colour",), "red")), 'unknown field "colour"'),
            ("missing field", changed((("deploy",), DELETE)), 'missing field "deploy"'),
            ("null", changed((("description",), None)), ": description: ", "must not be null"),
            ("empty list", changed((("tools",), [])), ": tools: ",
             "write null when there is nothing to list"),
            ("empty requires", changed((("requires",), [])), ": requires: ",
             "it needs at least one entry"))

    def test_a_requirement_keeps_the_version_0_shape(self):
        # Version 0 notes run to 314 characters; a requirement holds only the
        # keys that apply to it.
        note = ("Any board with this pin order works; check it against the picture first. " * 5)
        self.assertAccepted(self.check(changed((("requires", 0, "note"), note[:314]))))
        self.refuses(
            ("two kinds", changed((("requires", 0, "capability"), "gpio")),
             "needs exactly one of part_id, capability or make"),
            ("unknown part", changed((("requires", 0, "part_id"), "boards/not-a-part")),
             "is not in the registry"),
            ("unknown capability", changed((("requires", 0), {"capability": "teleport", "qty": 1})),
             "is provided by no registry part"))

    def test_scalars(self):
        hint = ("bom", 1, "distributor_hints", 0)
        self.refuses(
            ("blank", changed((("description",), "   ")), ": description: ", "is blank"),
            ("too long", changed((("description",), "x" * 2001)), "the limit is 2000"),
            ("NaN", changed((("power", "voltage_v"), float("nan"))), "not a finite number"),
            ("infinity", changed((("power", "voltage_v"), float("inf"))), "not a finite number"),
            ("fraction", changed((("bom", 0, "qty"), 1.0)), ": bom[0].qty: ",
             "write a whole number, without a fraction"),
            ("boolean", changed((("bom", 0, "qty"), True)), ": bom[0].qty: "),
            ("enum", changed((("difficulty",), "expert")), "is not one of"),
            ("date", changed((hint + ("checked_on",), "2026-02-30")),
             "is not a date on the calendar"))

    def test_a_key_written_twice_is_refused_wherever_it_is(self):
        text = json.dumps(fixture()).replace('"supply": "usb"', '"supply": "mains", "supply": "usb"')
        self.assertRefused(self.check(text), "the key \"supply\" appears twice in one object")

    def test_an_invisible_or_control_character_is_refused(self):
        self.refuses(*(
            (code, changed((("description",), f"Plain text{character}hidden")),
             ": description: ", f"the invisible or control character {code}")
            for character, code in (("\u202e", "U+202E"), ("\x00", "U+0000"),
                                    ("\U000e0041", "U+E0041"), ("\u200b", "U+200B"),
                                    ("\ud800", "U+D800"))))

    def test_parts_and_refs(self):
        own = fixture()["bom"][1]["part_id"]
        self.refuses(
            ("repeated ref", changed((("bom", 1, "ref"), "U1")), "is already the ref of"),
            ("printed ref", changed((("printed_parts", 0, "ref"), "U1")), "is already the ref of"),
            ("unknown part", changed((("bom", 0, "part_id"), "boards/not-a-part")),
             "is not in the registry"),
            ("own alternate", changed((("bom", 1, "alternates"), [own])), "is the line's own part"),
            ("model and file", changed((("printed_parts", 0, "file"),
                                        {"path": "models/case.stl", "sha256": SHA})),
             "needs exactly one of model (generated from params) and file"),
            ("params on a file", changed((("printed_parts", 0, "model"), None),
                                         (("printed_parts", 0, "file"),
                                          {"path": "models/case.stl", "sha256": SHA})),
             "parameters belong to a generated model"))

    def test_a_generated_model_is_named_by_its_opendesigncore_id(self):
        # ADR-0010: the field holds the id as OpenDesignCore's list_models
        # returns it, name/version, so the two strings are compared whole.
        for model in ("webcam-stand/0.1", "camera-mount/0.3", "a/0.0", "case/12.345"):
            with self.subTest(accepted=model):
                self.assertAccepted(self.check(changed((("printed_parts", 0, "model"), model))))
        # The first is the form ADR-0010 ruled out: a name that leaves the
        # version to be guessed. The rest are near misses of the id.
        self.refuses(*(
            (label, changed((("printed_parts", 0, "model"), model)),
             ": printed_parts[0].model: ", "does not match the model_id pattern")
            for label, model in (
                ("a name without a version", "webcam-stand"),
                ("a name and a slash", "webcam-stand/"),
                ("a version without a name", "/0.1"),
                ("one number", "webcam-stand/1"),
                ("three numbers", "webcam-stand/0.1.2"),
                ("a leading zero in the minor number", "webcam-stand/0.01"),
                ("a leading zero in the major number", "webcam-stand/01.1"),
                ("a number too long to be a version", "webcam-stand/0.1234567"),
                ("a v before the version", "webcam-stand/v0.1"),
                ("another separator", "webcam-stand@0.1"),
                ("upper case", "Webcam-Stand/0.1"),
                ("a second slash", "webcam-stand/0.1/extra"),
                ("a climb", "../webcam-stand/0.1"),
                ("a space at the end", "webcam-stand/0.1 "))))

    def test_the_slash_belongs_to_the_model_field_alone(self):
        # Widening one field must not widen the token the others share.
        self.refuses(*(
            (location(path), changed((path, "webcam-stand/0.1")), f": {location(path)}: ",
             "does not match the id pattern")
            for path in (("id",), ("tools", 0), ("skills", 0), ("requires", 3, "make"),
                         ("requires", 3, "material"), ("printed_parts", 0, "material"),
                         ("printed_parts", 0, "fit_critical", 0))))

    def test_the_webcam_stand_is_accepted_as_shipped(self):
        # Studio plan row A2's second project. It cites no part, so it is
        # complete against an empty registry. It names the model and the one
        # fit, and holds no parameters: the webcam's measurements are inputs
        # to the model run, not part of the catalogue entry.
        path = ROOT / "data" / "projects" / "webcam-stand.json"
        self.assertAccepted(validate.check_project(path, set(), set(), {}, {}))
        stand = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsNone(stand["bom"])
        self.assertIsNone(stand["wiring"])
        self.assertIsNone(stand["firmware"])
        self.assertEqual([line.get("make") for line in stand["requires"]], ["webcam-stand"])
        (part,) = stand["printed_parts"]
        self.assertEqual(part["model"], "webcam-stand/0.1")
        self.assertIsNone(part["params"])
        self.assertIsNone(part["file"])
        self.assertEqual(part["fit_critical"], ["clip-notch"])

    def test_the_scan_bench_is_shipped_as_a_partial_entry(self):
        # The bench's design names more parts than the registry holds, so the
        # entry is partial and says so. Two things keep that honest. The need
        # list and the bill of materials name the same parts at the same
        # counts: the advisor reads only `requires` (ADR-0009), so a line in
        # the bill alone would be a part its answer never asks for. And the
        # fields that would say the build is described stay null until it is.
        path = ROOT / "data" / "projects" / "scan-bench.json"
        bench = json.loads(path.read_text(encoding="utf-8"))
        needs = [(line["part_id"], line["qty"]) for line in bench["requires"]]
        lines = [(line["part_id"], line["qty"]) for line in bench["bom"]]
        self.assertEqual(needs, lines)
        self.assertEqual(len({part_id for part_id, _ in needs}), len(needs))
        self.assertFalse(any(line["optional"] or line["alternates"] for line in bench["bom"]))
        self.assertEqual(
            {part["model"] for part in bench["printed_parts"]},
            {"scan-bench-camera-plate/0.1", "scan-bench-pi-plate/0.1",
             "scan-bench-foot/0.1", "scan-bench-washer/0.1"})
        for field in ("steps", "wiring", "firmware", "power", "safety", "deploy"):
            with self.subTest(field=field):
                self.assertIsNone(bench[field])
        self.assertIn("NOT THE WHOLE PARTS LIST", bench["description"])

    def test_wiring(self):
        def wired(wire):
            document = fixture()
            document["wiring"].append(wire)
            return document

        self.refuses(
            ("short", wired({"net": "SCL", "from": "U1.SDA", "to": "U3.SCL"}),
             "a pin belongs to one net, so this wiring is a short"),
            ("printed part", wired({"net": "GND", "from": "U1.GND", "to": "CASE.GND"}),
             "a printed part, which has no pins"),
            ("unknown ref", wired({"net": "GND", "from": "U1.GND", "to": "U9.GND"}),
             "names no bom line; a wire runs between pins"),
            ("to itself", wired({"net": "GND", "from": "U1.GND", "to": "U1.GND"}), "to itself"),
            ("repeated", wired({"net": "GND", "from": "U1.GND", "to": "U2.GND"}),
             "repeats the wire"))

    def test_steps_and_readings(self):
        reading = {"quantity": "current", "unit": "mA", "min": 20, "max": 120}
        self.refuses(
            ("numbering", changed((("steps", 1, "n"), 3)), "steps are numbered from 1, in order"),
            ("unknown part", changed((("steps", 0, "parts"), ["U9"])),
             "names no bom line or printed part"),
            ("unknown tool", changed((("steps", 3, "tools"), ["oscilloscope"])),
             "is not in the project's tools"),
            ("hazard twice", changed((("steps", 3, "hazards"), [
                {"kind": "electrical", "level": "low"}, {"kind": "electrical", "level": "medium"}])),
             "more than once; give each kind once"),
            ("reading missing", changed((("steps", 3, "reading"), None)),
             "a reading check needs its reading"),
            ("reading confirmed", changed((("steps", 3, "check", "pass"), "user-confirms")),
             "a reading check passes when the reading is in range (in-range)"),
            ("presence in range", changed((("steps", 0, "check", "pass"), "in-range")),
             "passes when the user confirms it (user-confirms)"),
            ("reading on presence", changed((("steps", 0, "reading"), reading)),
             "check takes no reading; write null"),
            ("unit", changed((("steps", 3, "reading", "unit"), "V")), "is not the unit for"),
            ("range", changed((("steps", 3, "reading", "min"), 200)), "is above max"))

    def test_safety(self):
        self.refuses(
            ("level below a hazard", changed((("safety", "level"), "none")),
             "below the low hazard at"),
            ("no safety section", changed((("safety",), None)),
             "is null, but the project has steps"))

    def test_firmware(self):
        library = fixture()["firmware"]["libraries"][0]
        self.refuses(
            ("unknown board", changed((("firmware", "board"), "U9")),
             "names no bom line; the firmware runs on a board"),
            ("not a board", changed((("firmware", "board"), "U2")),
             "which is not a board (a boards/ part)"),
            ("library twice", changed((("firmware", "libraries"), [
                library, dict(library, name=library["name"].lower())])),
             "more than once (ignoring case)"))

    def test_with_no_source_the_sketch_is_a_name_and_a_path_is_refused(self):
        # The name is looked up in Accelerapp, so a path would lead nowhere (ADR-0039).
        self.assertIsNone(fixture()["firmware"]["source"])
        paths = ("firmware/env_monitor_modules", "env_monitor_modules.ino",
                 "env_monitor_modules/env_monitor_modules.ino")
        for sketch in paths:
            with self.subTest("no source", sketch=sketch):
                errors = self.check(changed((("firmware", "sketch"), sketch)))
                self.assertEqual(len(errors), 1, errors)
                self.assertRefused(errors, f': firmware.sketch: "{sketch}" is not a bare name',
                                   "looked up by name", "(ADR-0039)")
        # An error elsewhere in the block does not hide this one.
        errors = self.check(changed((("firmware", "board"), "U9"),
                                    (("firmware", "sketch"), paths[0])))
        self.assertEqual([e.split(": ")[1] for e in errors], ["firmware.board", "firmware.sketch"])
        # With a source it stays a path, and a name is a path of one segment.
        given = {"url": "https://example.org/sketches", "sha256": SHA}
        for sketch in (*paths, "env_monitor_modules"):
            with self.subTest("a source", sketch=sketch):
                self.assertAccepted(self.check(changed(
                    (("firmware", "source"), given), (("firmware", "sketch"), sketch))))

    def test_a_sketch_that_another_rule_refuses_has_one_error(self):
        for sketch, refusal in (
                ("../env_monitor_modules", "climbs out of the project folder"),
                ("/etc/env_monitor_modules", "is absolute"),
                ("firmware/a sketch", "does not match the path segment pattern"),
                ("firmware/nul", "a Windows device name"),
                ("firmware/blink.bin", "which marks an executable or a firmware image"),
                ("firmware/notes.txt", "is not allowed here")):
            with self.subTest(sketch):
                errors = self.check(changed((("firmware", "sketch"), sketch)))
                self.assertEqual(len(errors), 1, errors)
                self.assertRefused(errors, ": firmware.sketch: ", refusal)
        # One that is not text has one error too: there is no '/' to look for in it.
        for sketch in (5, None, ["env_monitor_modules"]):
            with self.subTest(sketch):
                errors = self.check(changed((("firmware", "sketch"), sketch)))
                self.assertEqual(len(errors), 1, errors)
                self.assertRefused(errors, ": firmware.sketch: ")
        # A missing source is a missing key, and says nothing of the sketch.
        errors = self.check(changed((("firmware", "source"), DELETE),
                                    (("firmware", "sketch"), "firmware/env_monitor_modules")))
        self.assertEqual(len(errors), 1, errors)
        self.assertNotIn("sketch", errors[0])

    def test_env_monitor_modules_is_shipped_with_its_firmware(self):
        # Accelerapp looks the sketch up by this name, so a new name on either
        # side alone stops the project's build. The whole entry is checked
        # against the registry by CI's validate step.
        path = ROOT / "data" / "projects" / "env-monitor-modules.json"
        errors = validate.check_project(path, set(), set(), {}, {})
        self.assertEqual([e for e in errors if ": firmware" in e], [])
        entry = json.loads(path.read_text(encoding="utf-8"))
        firmware = entry["firmware"]
        self.assertIsNone(firmware["source"])
        self.assertEqual(firmware["sketch"], "env_monitor_modules")
        self.assertEqual(firmware["core"], {"name": "esp32:esp32", "version": "4.0.0"})
        self.assertEqual({line["ref"]: line["part_id"] for line in entry["bom"]}[firmware["board"]],
                         "boards/adafruit-qtpy-esp32s3")
        self.assertEqual([test["kind"] for test in firmware["tests"]], ["bus-scan", "reading"])

    def test_a_file_that_cannot_be_read_is_refused_without_a_crash(self):
        head = '{"schema_version": 1, "name": '
        self.refuses(
            ("array", "[1, 2]", "not an object"),
            ("not UTF-8", b'{"schema_version": 1, "name": "\xff"}', "is not UTF-8 text"),
            ("cut short", '{"schema_version": 1,', "invalid JSON"),
            ("deep arrays", head + "[" * 50_000 + "]" * 50_000 + "}", "nests"),
            ("deep objects", head + '{"a": ' * 50_000 + "1" + "}" * 50_000 + "}", "nests"),
            ("parsed, then too deep", head + "[" * 100 + "]" * 100 + "}",
             "nests more than 32 levels deep"))


class BomNeedTests(_Case):
    """A bom line that is not optional is named in requires (ADR-0021).

    The fixture's requires lists U1, U2 and W1 by part. requires[0] to [2]
    are those three; requires[3] is the case. U3, the display, is optional.
    """

    def test_a_required_line_that_requires_leaves_out_is_refused(self):
        # Without W1's lead in requires, the answer would never count it.
        document = changed((("requires",), fixture()["requires"][:2] + fixture()["requires"][3:]))
        errors = self.check(document)
        self.assertRefused(errors, ": bom[2]: ", '"W1"', '"electronic/placeholder-four-way-lead"',
                           "requires names neither the part nor a capability it provides")
        self.assertEqual(len(errors), 1, errors)

    def test_an_optional_line_need_not_be_named(self):
        document = fixture()
        self.assertIs(document["bom"][3]["optional"], True)
        self.assertNotIn(document["bom"][3]["part_id"],
                         {line.get("part_id") for line in document["requires"]})
        self.assertAccepted(self.check(document))

    def test_an_optional_line_named_in_requires_is_refused_by_its_count(self):
        # ADR-0009: if requires names it, it is a need. This rule accepts it,
        # but ADR-0022 counts only lines that are not optional, so a need met
        # by nothing but an optional line is refused there.
        document = fixture()
        document["requires"].append({"part_id": document["bom"][3]["part_id"], "qty": 1})
        errors = self.check(document)
        self.assertRefused(errors, ": requires[4]: ", "asks for 1", "hold 0")
        self.assertEqual(len(errors), 1, errors)

    def test_a_capability_the_part_provides_names_the_line(self):
        # requires asks for any part that reads a sensor; U2's part is one.
        self.assertAccepted(self.check(changed((("requires", 1), {"capability": "sensor_read",
                                                                  "qty": 1}))))

    def test_a_capability_the_part_does_not_provide_does_not_name_it(self):
        # gpio is a capability, and U1's board provides it, so requires[2]
        # becomes a real need; W1's lead provides nothing, so it is unnamed.
        errors = self.check(changed((("requires", 2), {"capability": "gpio", "qty": 1})))
        self.assertRefused(errors, ": bom[2]: ", '"W1"')
        self.assertEqual(len(errors), 1, errors)

    def test_an_alternate_in_requires_does_not_name_the_line(self):
        # requires naming U2's alternate is a need for the alternate; U2's own
        # part is then a line no need covers, and the alternate has no line of
        # its own (ADR-0022).
        alternate = fixture()["bom"][1]["alternates"][0]
        errors = self.check(changed((("requires", 1, "part_id"), alternate)))
        self.assertRefused(errors, ": bom[1]: ", '"U2"')
        self.assertRefused(errors, ": requires[1]: ", "the bom has no line for it")
        self.assertEqual(len(errors), 2, errors)

    def test_an_unknown_part_is_reported_once(self):
        # Its own error says it is not in the registry; this rule adds nothing.
        errors = self.check(changed((("bom", 2, "part_id"), "electronic/not-a-part")))
        self.assertRefused(errors, ": bom[2].part_id: ", "is not in the registry")
        self.assertEqual(len(errors), 1, errors)

    def test_a_requirement_field_of_the_wrong_type_is_refused_without_a_crash(self):
        # The structure check refuses the field; this rule must not raise on it.
        for field in ("part_id", "capability"):
            for value in (["gpio"], {"a": 1}):
                with self.subTest(field=field, value=value):
                    document = fixture()
                    document["requires"][0] = {field: value, "qty": 1}
                    self.assertRefused(self.check(document), f": requires[0].{field}: ")

    def test_a_version_1_manifest_is_not_checked_without_provides(self):
        path = self.folder / "env-monitor-modules.json"
        path.write_text(json.dumps(fixture()), encoding="utf-8")
        with self.assertRaises(ValueError):
            validate.check_project(path, IDS, CAPS)


class WirePinTests(_Case):
    """A wire end on a part whose record lists its pins names one of them (ADR-0023).

    A part whose record lists no pins cannot be checked; its ends are counted
    as unchecked, not refused and not guessed at.
    """

    def tally(self, document, pins=PINS) -> tuple:
        path = self.folder / "env-monitor-modules.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        counts = {}
        errors = validate.check_project(path, IDS, CAPS, PROVIDES, pins, counts)
        return errors, counts

    def test_the_fixture_has_eight_ends_checked_and_eight_unchecked(self):
        # The eight ends on U2 and U3 are on parts with pin lists; the eight
        # on U1, the board, are not.
        errors, counts = self.tally(fixture())
        self.assertAccepted(errors)
        self.assertEqual(counts, {"checked": 8, "unchecked": 8, "unlisted": 0})

    def test_a_pin_the_part_does_not_list_is_refused_with_its_pins(self):
        self.refuses(
            ("not a pin", changed((("wiring", 0, "to"), "U2.VCC")),
             "wiring[0].to: ", '"U2.VCC"',
             '"electronic/placeholder-climate-sensor-breakout" has no pin "VCC"',
             'its pins are "VIN", "GND", "SDA", "SCL"'),
            ("from side", changed((("wiring", 4, "from"), "U3.VIN"), (("wiring", 4, "to"), "U1.3V3")),
             "wiring[4].from: ", 'has no pin "VIN"', 'its pins are "VCC", "GND", "SDA", "SCL"'))

    def test_a_pin_named_in_another_case_is_refused_and_named(self):
        # Pin names are unique without regard to case (OpenPartsCore ADR-0010),
        # so the one it differs from is named; the manifest still says it.
        self.refuses(
            ("lower case", changed((("wiring", 0, "to"), "U2.vin")),
             'has no pin "vin"', 'pin names match exactly; "VIN" differs only in case'))
        errors = self.check(changed((("wiring", 0, "to"), "U2.VIX")))
        self.assertFalse(any("differs only in case" in error for error in errors), errors)

    def test_an_end_on_a_part_without_a_pin_list_is_counted_not_refused(self):
        errors, counts = self.tally(changed((("wiring", 0, "from"), "U1.NOT_A_PIN"),
                                            (("wiring", 4, "from"), "U1.NOT_A_PIN")))
        self.assertAccepted(errors)
        self.assertEqual(counts, {"checked": 8, "unchecked": 8, "unlisted": 0})

    def test_with_no_part_listing_pins_every_end_is_unchecked(self):
        errors, counts = self.tally(fixture(), pins={})
        self.assertAccepted(errors)
        self.assertEqual(counts, {"checked": 0, "unchecked": 16, "unlisted": 0})

    def test_a_refused_end_is_counted_as_checked(self):
        errors, counts = self.tally(changed((("wiring", 0, "to"), "U2.VCC")))
        self.assertRefused(errors, 'has no pin "VCC"')
        self.assertEqual(counts, {"checked": 8, "unchecked": 8, "unlisted": 0})

    def test_ends_that_name_no_bom_line_are_not_counted(self):
        document = fixture()
        document["wiring"].append({"net": "GND", "from": "U1.GND", "to": "U9.GND"})
        document["wiring"].append({"net": "SDA", "from": "U2.SDA", "to": "CASE.SDA"})
        errors, counts = self.tally(document)
        self.assertRefused(errors, "names no bom line")
        self.assertRefused(errors, "a printed part, which has no pins")
        self.assertEqual(counts, {"checked": 9, "unchecked": 9, "unlisted": 0})

    def test_a_version_1_manifest_is_not_checked_without_pins(self):
        path = self.folder / "env-monitor-modules.json"
        path.write_text(json.dumps(fixture()), encoding="utf-8")
        with self.assertRaises(ValueError):
            validate.check_project(path, IDS, CAPS, PROVIDES)

    def test_pins_of_reads_a_record_in_its_order(self):
        record = {"id": "electronic/x", "module": {"pins": [
            {"name": "VIN", "functions": ["power_in"]}, {"name": "GND", "functions": ["ground"]}]}}
        self.assertEqual(validate.pins_of(record), ("VIN", "GND"))
        self.assertIsNone(validate.pins_of({"id": "boards/x"}))
        self.assertIsNone(validate.pins_of({"id": "electronic/x", "module": None}))


BOARD = "boards/placeholder-development-board"


def board_record(names, complete=True, **pinout) -> dict:
    """A board record with a pad list, in the shape OpenPartsCore ADR-0012 gives one.
    A fixture, not a real board: the names are the ones the test wants."""
    return {"id": BOARD, "pinout": {
        "source": "a test fixture", "complete": complete, "domains": [],
        "pins": [{"name": name, "functions": ["gpio"]} for name in names], **pinout}}


class BoardPadTests(_Case):
    """A wire end on a board whose record lists its pads (ADR-0042).

    The fixture wires U1, the board, by 3V3, GND, SDA and SCL, each twice. A
    complete list holds every one of those ends; a list that says it leaves
    pads out holds the ones it names and refuses no other.
    """

    def tally(self, document, names, complete) -> tuple:
        path = self.folder / "env-monitor-modules.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        pins = {**PINS, BOARD: validate.pins_of(board_record(names, complete))}
        counts = {}
        errors = validate.check_project(path, IDS, CAPS, PROVIDES, pins, counts)
        return errors, counts

    def test_pins_of_reads_a_boards_pads_in_their_order(self):
        names = validate.pins_of(board_record(["3V3", "GND", "D4"]))
        self.assertEqual(names, ("3V3", "GND", "D4"))
        self.assertIs(names.complete, True)
        self.assertIs(validate.pins_of(board_record(["3V3"], complete=False)).complete, False)

    def test_a_list_is_complete_only_where_the_record_says_true(self):
        # Anything but true reads as partial, the reading that refuses less.
        for value in (False, None, "true", 1, "yes"):
            with self.subTest(value=value):
                self.assertIs(validate.pins_of(board_record(["3V3"], complete=value)).complete,
                              False)
        record = board_record(["3V3"])
        del record["pinout"]["complete"]
        self.assertIs(validate.pins_of(record).complete, False)

    def test_a_board_without_pads_lists_none(self):
        self.assertIsNone(validate.pins_of({"id": BOARD}))
        self.assertIsNone(validate.pins_of({"id": BOARD, "pinout": None}))
        self.assertIsNone(validate.pins_of(board_record([])))

    def test_a_modules_list_is_complete(self):
        record = {"id": "electronic/x", "module": {"pins": [{"name": "VIN"}]}}
        self.assertIs(validate.pins_of(record).complete, True)

    def test_a_boards_pads_are_not_read_as_a_modules_pins(self):
        # pin_functions_of and pin_domains_of stay with module records
        # (ADR-0042), so a board is in no alternate pin map and on no I2C bus.
        # The net voltage check reads a pad's voltage through pin_voltages_of
        # (ADR-0043).
        record = board_record(["5V"], domains=[{"name": "usb_5v", "nominal_v": 5}])
        record["pinout"]["pins"][0]["domain"] = "usb_5v"
        self.assertEqual(validate.pins_of(record), ("5V",))
        self.assertIsNone(validate.pin_functions_of(record))
        self.assertIsNone(validate.pin_domains_of(record))
        self.assertEqual(validate.pin_voltages_of(record), {"5V": (validate.CARRIES, 5)})

    def test_a_plain_tuple_of_names_is_read_as_complete(self):
        self.assertEqual(validate.wire_end_count("D9", ("3V3", "GND")), "checked")
        self.assertEqual(validate.wire_end_count("3V3", ("3V3", "GND")), "checked")
        self.assertEqual(validate.wire_end_count("3V3", None), "unchecked")

    def test_a_complete_list_holds_every_end_on_the_board(self):
        errors, counts = self.tally(fixture(), ["3V3", "GND", "SDA", "SCL", "D4"], True)
        self.assertAccepted(errors)
        self.assertEqual(counts, {"checked": 16, "unchecked": 0, "unlisted": 0})

    def test_a_complete_list_refuses_a_pad_it_does_not_name(self):
        errors, counts = self.tally(changed((("wiring", 2, "from"), "U1.D9")),
                                    ["3V3", "GND", "SDA", "SCL"], True)
        self.assertRefused(errors, "wiring[2].from: ", f'"{BOARD}" has no pin "D9"',
                           'its pins are "3V3", "GND", "SDA", "SCL"')
        self.assertEqual(len(errors), 1, errors)
        self.assertEqual(counts, {"checked": 16, "unchecked": 0, "unlisted": 0})

    def test_a_complete_list_names_a_pad_that_differs_only_in_case(self):
        errors, counts = self.tally(changed((("wiring", 2, "from"), "U1.sda")),
                                    ["3V3", "GND", "SDA", "SCL"], True)
        self.assertRefused(errors, "wiring[2].from: ", f'"{BOARD}" has no pin "sda"',
                           'pin names match exactly; "SDA" differs only in case')
        self.assertEqual(len(errors), 1, errors)
        self.assertEqual(counts, {"checked": 16, "unchecked": 0, "unlisted": 0})

    def test_a_partial_list_refuses_no_pad_it_does_not_name(self):
        # 3V3 and GND are named and held; SDA and SCL, twice each, are not
        # named, and a list that leaves pads out cannot say they are wrong.
        errors, counts = self.tally(fixture(), ["3V3", "GND"], False)
        self.assertAccepted(errors)
        self.assertEqual(counts, {"checked": 12, "unchecked": 0, "unlisted": 4})

    def test_a_partial_list_does_not_refuse_a_name_like_none_of_its_pads(self):
        errors, counts = self.tally(changed((("wiring", 2, "from"), "U1.NOT_A_PAD")),
                                    ["3V3", "GND"], False)
        self.assertAccepted(errors)
        self.assertEqual(counts, {"checked": 12, "unchecked": 0, "unlisted": 4})

    def test_a_partial_list_refuses_a_name_that_differs_only_in_case(self):
        # No two pins of a record differ only in case (OpenPartsCore ADR-0010),
        # so "gnd" is not a pad the list left out: it is "GND" in another case
        # (Benji's choice, ADR-0042). The refused end is counted as checked.
        errors, counts = self.tally(changed((("wiring", 2, "from"), "U1.gnd")),
                                    ["3V3", "GND"], False)
        self.assertRefused(errors, "wiring[2].from: ", f'"{BOARD}" has no pin "gnd"',
                           'its record names only some of its pins: "3V3", "GND"',
                           'pin names match exactly; "GND" differs only in case, and no '
                           'two pins of a part differ only in case')
        self.assertEqual(len(errors), 1, errors)
        self.assertEqual(counts, {"checked": 13, "unchecked": 0, "unlisted": 3})

    def test_on_a_partial_list_only_a_case_difference_is_refused(self):
        names = validate.pins_of(board_record(["3V3", "GND", "D4"], False))
        for pin, counted, refused in (("GND", "checked", False), ("gnd", "checked", True),
                                      ("d4", "checked", True), ("3v3", "checked", True),
                                      ("D5", "unlisted", False), ("GND1", "unlisted", False),
                                      ("GN", "unlisted", False), ("D-4", "unlisted", False),
                                      ("XGND", "unlisted", False), ("_GND", "unlisted", False),
                                      ("GND_", "unlisted", False), ("D4+", "unlisted", False)):
            with self.subTest(pin=pin):
                self.assertEqual(validate.wire_end_count(pin, names), counted)
                self.assertEqual(pin not in names
                                 and validate.refused_on_partial_list(pin, names), refused)

    def test_a_complete_list_closes_its_case_note_without_the_partial_lists_reason(self):
        errors, _ = self.tally(changed((("wiring", 2, "from"), "U1.gnd")),
                               ["3V3", "GND", "SDA", "SCL"], True)
        self.assertRefused(errors, '"GND" differs only in case)')
        self.assertFalse(any("no two pins" in error for error in errors), errors)

    def test_every_end_is_in_one_count(self):
        for names, complete in ((["3V3", "GND"], False), (["3V3", "GND", "SDA", "SCL"], True),
                                (["SDA"], False), (["3v3", "gnd"], False)):
            with self.subTest(names=names, complete=complete):
                _, counts = self.tally(fixture(), names, complete)
                self.assertEqual(set(counts), set(validate.WIRE_END_COUNTS))
                self.assertEqual(sum(counts.values()), 16)


class BomCountTests(_Case):
    """A part requires names has bom lines holding the count it asks (ADR-0022).

    The fixture asks for one each of U1, U2 and W1's parts, each on one line
    of qty 1 that is not optional; U3, the display, is optional and not asked for.
    """

    def test_equal_counts_are_accepted(self):
        self.assertAccepted(self.check(fixture()))

    def test_a_bom_holding_more_than_requires_asks_is_refused(self):
        errors = self.check(changed((("bom", 2, "qty"), 2)))
        self.assertRefused(errors, ": requires[2]: ", '"electronic/placeholder-four-way-lead"',
                           "asks for 1", "hold 2")
        self.assertEqual(len(errors), 1, errors)

    def test_a_bom_holding_fewer_than_requires_asks_is_refused(self):
        errors = self.check(changed((("requires", 2, "qty"), 3)))
        self.assertRefused(errors, ": requires[2]: ", "asks for 3", "hold 1")
        self.assertEqual(len(errors), 1, errors)

    def test_a_spare_on_an_optional_line_is_accepted(self):
        document = fixture()
        document["bom"].append({**document["bom"][2], "ref": "W9", "role": "spare-lead",
                                "optional": True})
        self.assertAccepted(self.check(document))

    def test_lines_and_requirements_of_one_part_are_summed(self):
        document = fixture()
        document["bom"].append({**document["bom"][2], "ref": "W9", "role": "second-lead"})
        with self.subTest("two lines against one requirement of 2"):
            document["requires"][2]["qty"] = 2
            self.assertAccepted(self.check(document))
        with self.subTest("two lines against two requirements of 1"):
            document["requires"][2]["qty"] = 1
            document["requires"].append({"part_id": document["bom"][2]["part_id"], "qty": 1})
            self.assertAccepted(self.check(document))
        with self.subTest("the report names the first requirement"):
            document["requires"][-1]["qty"] = 2
            errors = self.check(document)
            self.assertRefused(errors, ": requires[2]: ", "asks for 3", "hold 2")
            self.assertEqual(len(errors), 1, errors)

    def test_a_requirement_without_qty_counts_one(self):
        self.assertAccepted(self.check(changed((("requires", 2, "qty"), DELETE))))
        errors = self.check(changed((("requires", 2, "qty"), DELETE), (("bom", 2, "qty"), 2)))
        self.assertRefused(errors, ": requires[2]: ", "asks for 1", "hold 2")

    def test_a_part_requires_names_with_no_line_is_refused(self):
        document = fixture()
        document["requires"].append({"part_id": document["bom"][1]["alternates"][0], "qty": 1})
        errors = self.check(document)
        self.assertRefused(errors, ": requires[4]: ", "the bom has no line for it")
        self.assertEqual(len(errors), 1, errors)

    def test_a_capability_requirement_is_not_counted(self):
        self.assertAccepted(self.check(changed((("requires", 1), {"capability": "sensor_read",
                                                                  "qty": 5}))))

    def test_a_manifest_without_a_bom_is_not_compared(self):
        for value in (None, []):
            with self.subTest(bom=value):
                document = fixture()
                document["bom"] = value
                errors = self.check(document)
                self.assertFalse([e for e in errors
                                  if "the bom has no line" in e or "asks for" in e], errors)

    def test_a_bom_line_that_is_not_an_object_stops_the_comparison(self):
        # Without it the other lines would be compared, and W1's need would read 0.
        errors = self.check(changed((("bom", 2), "W1")))
        self.assertFalse([e for e in errors
                          if "the bom has no line" in e or "asks for" in e], errors)

    def test_a_malformed_optional_is_refused_once(self):
        for value in (DELETE, None, "no"):
            with self.subTest(value=value):
                errors = self.check(changed((("bom", 2, "optional"), value)))
                self.assertRefused(errors, ": bom[2]")
                self.assertEqual(len(errors), 1, errors)

    def test_a_part_requirement_with_another_kind_s_field_is_refused_once(self):
        # requirement_rules refuses it; the count (3 against 1) is not compared.
        for key, value in (("capability", "sensor_read"), ("make", "x"),
                           ("size_mm", {"x": 1, "y": 1, "z": 1}), ("material", "pla"),
                           ("min_feature_mm", 1)):
            with self.subTest(key=key):
                errors = self.check(changed((("requires", 2, "qty"), 3),
                                            (("requires", 2, key), value)))
                self.assertRefused(errors, ": requires[2]: ")
                self.assertFalse([e for e in errors if "asks for" in e], errors)

    def test_a_malformed_count_is_refused_once_without_a_crash(self):
        for path, value in ((("bom", 2, "qty"), True), (("bom", 2, "qty"), 0),
                            (("requires", 2, "qty"), True), (("requires", 2, "qty"), "1"),
                            (("requires", 2, "qty"), 0)):
            with self.subTest(path=path, value=value):
                errors = self.check(changed((path, value)))
                where = ".".join([path[0] + f"[{path[1]}]", path[2]])
                self.assertRefused(errors, f": {where}: ")
                self.assertEqual(len(errors), 1, errors)


class SchemaTests(unittest.TestCase):
    def test_the_version_1_schema_file_is_generated_from_the_validator(self):
        on_disk = (ROOT / "schema" / "project.v1.schema.json").read_bytes().decode("utf-8")
        self.assertTrue(on_disk == validate.schema_v1_text(),
                        "schema/project.v1.schema.json is out of date with the tables in "
                        "scripts/validate.py: run python scripts/validate.py --write-v1-schema")

    def test_the_version_0_schema_still_names_version_0(self):
        schema = json.loads((ROOT / "schema" / "project.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["$id"], "openbuildcore/project.schema.json")
        self.assertEqual(schema["properties"]["schema_version"], {"const": 0})

    def test_no_schema_reuses_the_obc_project_identifier(self):
        # obc-project already names OBCSlicer's 3MF project record (studio
        # plan, section 7).
        for path in sorted((ROOT / "schema").glob("*.json")):
            with self.subTest(schema=path.name):
                identifier = json.loads(path.read_text(encoding="utf-8"))["$id"]
                self.assertNotIn("obc-project", identifier)


if __name__ == "__main__":
    unittest.main()
