"""The user's store: where it is found, how it is made, exported and restored.

ADR-0013. Every test works inside its own temporary folder. The archives that
try to write outside a folder are built from that temporary folder's own
drive and path, so that even with the check under test taken out, nothing
could land anywhere else.
"""
import contextlib
import hashlib
import importlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import advisor  # noqa: E402
import machines  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402

EXAMPLE_MACHINES = json.loads(
    (ROOT / "example" / "machines.json").read_text(encoding="utf-8"))["machines"]


def example_machine(machine_id: str) -> dict:
    record = next(m for m in EXAMPLE_MACHINES if m["machine_id"] == machine_id)
    return json.loads(json.dumps(record))


def measurement(value_mm: float) -> dict:
    return {"value_mm": value_mm,
            "how_measured": "Invented for a test: a graded gauge read with a caliper.",
            "measured_on": "2026-12-01", "valid_until": "2027-06-01"}


def machine_with_a_fit() -> dict:
    """A version 1 record with one fit entry: the shipped synthetic machine, plus
    numbers invented for this test."""
    record = example_machine("example-small-fdm")
    assert record["schema_version"] == 1 and record["fit"] is None
    record["fit"] = [{
        "material": "pla", "nozzle_diameter_mm": 0.4, "layer_height_mm": 0.2,
        "orientation": "xy",
        "outer_offset": measurement(0.05), "inner_offset": measurement(-0.12),
        "clearance": {"press": measurement(-0.02), "snug": measurement(0.0),
                      "sliding": measurement(0.15), "loose": None},
    }]
    return record


def machine_v0() -> dict:
    record = example_machine("example-bench-fdm")
    assert record["schema_version"] == 0
    return record


@contextlib.contextmanager
def environment(**values):
    """os.environ with the store's three variables unset, then `values` set."""
    with mock.patch.dict(os.environ):
        for name in (store.STORE_ENV, *store.FILE_ENV.values()):
            os.environ.pop(name, None)
        os.environ.update({name: str(value) for name, value in values.items()})
        yield


def files_under(folder: Path) -> dict:
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def new_store(self, name: str = "store") -> Path:
        folder = self.tmp / name
        store.init(folder)
        return folder

    def write_machines(self, folder: Path, *records) -> Path:
        path = folder / "machines.json"
        path.write_text(json.dumps({"schema_version": 0, "machines": list(records)}, indent=2)
                        + "\n", encoding="utf-8", newline="\n")
        return path

    def refused(self, fragment: str, call, *args):
        with self.assertRaises(store.StoreError) as caught:
            call(*args)
        self.assertIn(fragment, str(caught.exception))
        return str(caught.exception)


class ResolveTests(_Case):

    def test_with_nothing_configured_it_is_the_example_and_says_so(self):
        for kind in ("machines", "inventory"):
            with self.subTest(kind=kind):
                source = store.resolve(kind, env={})
                self.assertEqual((source.path, source.origin, source.example),
                                 (store.EXAMPLE[kind], "example", True))
        block = store.describe(store.resolve("inventory", env={}),
                               store.resolve("machines", env={}))
        self.assertTrue(block["example_data"])
        self.assertIn("not the user's records", block["note"])
        self.assertEqual(block["machines"],
                         {"path": str(store.EXAMPLE["machines"]), "origin": "example",
                          "example": True, "present": True})

    def test_the_example_paths_are_the_ones_the_tools_always_had(self):
        self.assertEqual(machines.DEFAULT_MACHINES, ROOT / "example" / "machines.json")
        self.assertEqual(advisor.DEFAULT_INVENTORY, ROOT / "example" / "inventory.json")

    def test_a_configured_store_gives_both_files_and_is_not_example_data(self):
        folder = self.new_store()
        env = {"OBC_STORE": str(folder)}
        inventory = store.resolve("inventory", env=env)
        declared = store.resolve("machines", env=env)
        self.assertEqual((inventory.path, inventory.origin, inventory.example),
                         (folder / "inventory.json", "store", False))
        self.assertEqual((declared.path, declared.origin), (folder / "machines.json", "store"))
        block = store.describe(inventory, declared)
        self.assertEqual((block["example_data"], block["note"]), (False, None))
        # A new store has no machines file: that is "none declared", and it shows.
        self.assertEqual((block["inventory"]["present"], block["machines"]["present"]),
                         (True, False))

    def test_the_store_and_a_one_file_variable_together_are_refused(self):
        folder = self.new_store()
        for kind, name in store.FILE_ENV.items():
            with self.subTest(kind=kind):
                env = {"OBC_STORE": str(folder), name: str(self.tmp / "other.json")}
                self.refused(f"OBC_STORE and {name} are both set", store.resolve, kind, None, env)
        # The other file is still found: only the doubled one is in question.
        env = {"OBC_STORE": str(folder), "OBC_MACHINES": str(self.tmp / "other.json")}
        self.assertEqual(store.resolve("inventory", env=env).origin, "store")

    def test_a_one_file_variable_alone_still_names_the_file(self):
        mine = self.tmp / "mine.json"
        source = store.resolve("machines", env={"OBC_MACHINES": str(mine)})
        self.assertEqual((source.path, source.origin, source.example), (mine, "variable", False))
        # The inventory was not named, so it is still the example.
        self.assertEqual(store.resolve("inventory", env={"OBC_MACHINES": str(mine)}).origin,
                         "example")

    def test_a_path_the_caller_gave_wins_over_the_store(self):
        folder = self.new_store()
        typed = self.tmp / "typed.json"
        source = store.resolve("machines", typed, env={"OBC_STORE": str(folder),
                                                       "OBC_MACHINES": "ignored.json"})
        self.assertEqual((source.path, source.origin), (typed, "argument"))

    def test_the_example_reached_another_way_is_still_called_the_example(self):
        by_variable = store.resolve(
            "machines", env={"OBC_MACHINES": str(store.EXAMPLE["machines"])})
        by_argument = store.resolve("inventory", store.EXAMPLE["inventory"], env={})
        self.assertEqual((by_variable.origin, by_variable.example), ("variable", True))
        self.assertEqual((by_argument.origin, by_argument.example), ("argument", True))

    def test_an_empty_variable_is_an_unset_one(self):
        source = store.resolve("machines", env={"OBC_STORE": "  ", "OBC_MACHINES": ""})
        self.assertEqual(source.origin, "example")

    def test_a_store_that_is_not_there_is_refused_not_replaced_by_the_example(self):
        self.refused("is not a full path", store.resolve, "machines", None,
                     {"OBC_STORE": "my-store"})
        self.refused("the folder does not exist", store.resolve, "machines", None,
                     {"OBC_STORE": str(self.tmp / "absent")})
        bare = self.tmp / "bare"
        bare.mkdir()
        self.refused("is not a store: it holds no store.json", store.resolve, "inventory", None,
                     {"OBC_STORE": str(bare)})

    def test_a_marker_this_code_cannot_read_is_refused(self):
        for text, fragment in (
                ('{"schema_version": 1, "kind": "openbuildcore-store"}', "is schema_version 1"),
                ('{"schema_version": true, "kind": "openbuildcore-store"}', "schema_version True"),
                ('{"schema_version": 0, "kind": "something-else"}', "does not say kind"),
                ("[]", "does not say kind"),
                ("{not json", "cannot be read as JSON")):
            with self.subTest(text=text):
                folder = self.new_store("s" + sha256(text.encode())[:8])
                (folder / "store.json").write_text(text, encoding="utf-8")
                self.refused(fragment, store.open_store, folder)


class InitTests(_Case):

    def test_it_makes_an_empty_valid_store_in_a_folder_that_is_not_there(self):
        folder = self.tmp / "deep" / "store"
        store.init(folder)
        self.assertEqual(sorted(files_under(folder)), ["inventory.json", "store.json"])
        self.assertEqual(json.loads((folder / "store.json").read_text(encoding="utf-8")),
                         {"schema_version": 0, "kind": "openbuildcore-store"})
        self.assertEqual(store.open_store(folder), folder)
        self.assertEqual(validate.check_inventory(folder / "inventory.json", set()), [])

    def test_it_copies_no_example_record_in(self):
        folder = self.new_store()
        self.assertEqual(json.loads((folder / "inventory.json").read_text(encoding="utf-8")),
                         {"schema_version": 1, "owner": None, "note": None, "items": None})
        self.assertEqual(advisor.load_inventory(folder / "inventory.json", {}), {})
        self.assertFalse((folder / "machines.json").exists())
        text = "".join(data.decode("utf-8") for data in files_under(folder).values())
        self.assertNotIn("example", text)

    def test_it_accepts_an_empty_folder_and_refuses_one_that_holds_anything(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        store.init(empty)
        taken = self.tmp / "taken"
        taken.mkdir()
        (taken / "notes.txt").write_text("mine", encoding="utf-8")
        self.refused("the folder is not empty", store.init, taken)
        self.assertEqual(files_under(taken), {"notes.txt": b"mine"})
        # A store is itself a non-empty folder: init never runs twice over one.
        self.refused("the folder is not empty", store.init, empty)
        a_file = self.tmp / "a-file"
        a_file.write_text("x", encoding="utf-8")
        self.refused("it is a file", store.init, a_file)


class CopyExampleMachineTests(_Case):

    def test_drop_leaves_every_measured_block_unmeasured_and_the_file_valid(self):
        for record in EXAMPLE_MACHINES:
            machine_id = record["machine_id"]
            with self.subTest(machine=machine_id):
                folder = self.new_store("drop-" + machine_id)
                target = store.copy_example_machine(folder, machine_id, "drop")
                self.assertEqual(validate.check_machines(target), [])
                [copied] = machines.load_machines(target)
                for block in store.MEASURED_BLOCKS:
                    self.assertIsNone(copied.get(block), block)
                kept = {k: v for k, v in record.items() if k not in store.MEASURED_BLOCKS}
                self.assertEqual({k: v for k, v in copied.items()
                                  if k not in store.MEASURED_BLOCKS}, kept)

    def test_the_shipped_example_does_hold_a_measurement_drop_removes(self):
        # Without this the test above could pass on an example with nothing measured.
        self.assertIsNotNone(example_machine("k2-plus")["axis_calibration"])

    def test_keep_copies_the_record_as_it_is_shipped(self):
        folder = self.new_store()
        target = store.copy_example_machine(folder, "k2-plus", "keep")
        self.assertEqual(machines.load_machines(target), [example_machine("k2-plus")])
        self.assertEqual(validate.check_machines(target), [])

    def test_a_second_machine_is_added_beside_the_first_and_nothing_else_changes(self):
        folder = self.new_store()
        before = (folder / "inventory.json").read_bytes()
        store.copy_example_machine(folder, "k2-plus", "drop")
        target = store.copy_example_machine(folder, "example-small-fdm", "drop")
        self.assertEqual([m["machine_id"] for m in machines.load_machines(target)],
                         ["k2-plus", "example-small-fdm"])
        self.assertEqual((folder / "inventory.json").read_bytes(), before)
        self.assertEqual(sorted(files_under(folder)),
                         ["inventory.json", "machines.json", "store.json"])

    def test_it_refuses_a_repeat_an_unknown_machine_and_a_folder_that_is_no_store(self):
        folder = self.new_store()
        target = store.copy_example_machine(folder, "k2-plus", "drop")
        before = target.read_bytes()
        self.refused("already has a machine 'k2-plus'", store.copy_example_machine,
                     folder, "k2-plus", "keep")
        self.refused("the example has no machine 'k3'", store.copy_example_machine,
                     folder, "k3", "drop")
        self.assertEqual(target.read_bytes(), before)
        bare = self.tmp / "bare"
        bare.mkdir()
        self.refused("is not a store", store.copy_example_machine, bare, "k2-plus", "drop")
        self.assertEqual(files_under(bare), {})

    def test_whether_the_measurements_are_kept_is_never_assumed(self):
        folder = self.new_store()
        self.refused("neither is assumed", store.copy_example_machine, folder, "k2-plus", "")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stopped:
            store.main(["copy-example-machine", "k2-plus", "--store", str(folder)])
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("--measurements", err.getvalue())
        self.assertFalse((folder / "machines.json").exists())


class RoundTripTests(_Case):

    def build(self) -> Path:
        folder = self.new_store()
        self.write_machines(folder, machine_with_a_fit(), machine_v0())
        (folder / "inventory.json").write_bytes(
            (ROOT / "example" / "inventory.json").read_bytes())
        # Not text, and in a folder of its own: the export is of the whole store.
        (folder / "evidence" / "scans").mkdir(parents=True)
        (folder / "evidence" / "scans" / "plate.bin").write_bytes(
            bytes(range(256)) + b"\r\n\x00\xff" * 100)
        return folder

    def test_what_is_exported_is_a_version_1_machines_file_with_a_fit_entry(self):
        folder = self.build()
        self.assertEqual(validate.check_machines(folder / "machines.json"), [])
        first = machines.load_machines(folder / "machines.json")[0]
        self.assertEqual((first["schema_version"], len(first["fit"])), (1, 1))
        self.assertEqual(first["fit"][0]["clearance"]["snug"]["value_mm"], 0.0)

    def test_every_file_comes_back_byte_for_byte(self):
        folder = self.build()
        original = files_under(folder)
        result = store.export(folder, self.tmp / "out" / ".." / "export.zip")
        archive = self.tmp / "export.zip"
        self.assertEqual(result["archive"], archive)
        self.assertEqual(files_under(folder), original)      # an export changes nothing

        restored = self.tmp / "elsewhere" / "store"
        entries = store.restore(archive, restored)
        self.assertEqual(files_under(restored), original)
        self.assertEqual(sorted(original), ["evidence/scans/plate.bin", "inventory.json",
                                            "machines.json", "store.json"])
        self.assertEqual({entry["path"] for entry in entries}, set(original))
        # The restored folder is a store the tools read.
        declared = store.resolve("machines", env={"OBC_STORE": str(restored)})
        self.assertEqual(machines.load_machines(declared.path),
                         machines.load_machines(folder / "machines.json"))

    def test_the_list_names_every_file_with_its_size_and_sha256(self):
        folder = self.build()
        result = store.export(folder, self.tmp / "export.zip")
        with zipfile.ZipFile(self.tmp / "export.zip") as archive:
            listing = json.loads(archive.read("export-list.json").decode("utf-8"))
            names = archive.namelist()
        self.assertEqual((listing["schema_version"], listing["kind"]),
                         (0, "openbuildcore-store-export"))
        self.assertEqual(listing["files"], result["files"])
        self.assertEqual(
            listing["files"],
            [{"path": name, "bytes": len(data), "sha256": sha256(data)}
             for name, data in sorted(files_under(folder).items())])
        self.assertEqual(names, [*sorted(files_under(folder)), "export-list.json"])
        self.assertEqual(result["archive_sha256"],
                         sha256((self.tmp / "export.zip").read_bytes()))

    def test_the_same_store_exports_to_the_same_bytes(self):
        folder = self.build()
        store.export(folder, self.tmp / "one.zip")
        os.utime(folder / "machines.json", (0, 86400 * 365 * 40))   # a new date, same bytes
        store.export(folder, self.tmp / "two.zip")
        self.assertEqual((self.tmp / "one.zip").read_bytes(), (self.tmp / "two.zip").read_bytes())
        restored = self.tmp / "restored"
        store.restore(self.tmp / "one.zip", restored)
        store.export(restored, self.tmp / "three.zip")
        self.assertEqual((self.tmp / "one.zip").read_bytes(),
                         (self.tmp / "three.zip").read_bytes())

    def test_a_schema_version_0_machines_file_still_loads_from_a_store(self):
        folder = self.new_store()
        self.write_machines(folder, machine_v0())
        with environment(OBC_STORE=folder):
            source = store.resolve("machines")
            self.assertEqual(source.origin, "store")
            self.assertEqual(validate.check_machines(source.path), [])
            self.assertEqual(machines.load_machines(source.path), [machine_v0()])
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", ["machines.py", "list", "--json"]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(machines.main(), 0)
        self.assertEqual(json.loads(out.getvalue()), [machine_v0()])
        self.assertEqual(err.getvalue(), "")
        # And after a trip through an export.
        store.export(folder, self.tmp / "v0.zip")
        store.restore(self.tmp / "v0.zip", self.tmp / "back")
        self.assertEqual(machines.load_machines(self.tmp / "back" / "machines.json"),
                         [machine_v0()])


MARKER = json.dumps({"schema_version": 0, "kind": "openbuildcore-store"}).encode()
INVENTORY = json.dumps({"schema_version": 0, "items": []}).encode()


def write_archive(path: Path, entries: dict, listed: dict | None = None,
                  listing: bytes | None = None, repeat: str | None = None) -> Path:
    """A hand-made export. `entries` is what the archive holds; `listed` is what
    its list claims (the truth about `entries` unless given); `listing` replaces
    the list file's bytes outright."""
    claims = entries if listed is None else listed
    if listing is None:
        listing = json.dumps({
            "schema_version": 0, "kind": "openbuildcore-store-export",
            "files": [{"path": name, "bytes": len(data), "sha256": sha256(data)}
                      for name, data in claims.items()]}).encode()
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in entries.items():
            archive.writestr(zipfile.ZipInfo(name), data)
        if repeat is not None:
            with mock.patch("warnings.warn"):      # zipfile remarks on a repeated name
                archive.writestr(zipfile.ZipInfo(repeat), b"second")
        archive.writestr(zipfile.ZipInfo("export-list.json"), listing)
    return path


class RestoreRefusalTests(_Case):
    """Each refusal names its reason, writes nothing, and leaves the target as it was."""

    def setUp(self):
        super().setUp()
        self.target = self.tmp / "target"
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        self.good = {"store.json": MARKER, "inventory.json": INVENTORY}

    def assert_nothing_written(self):
        self.assertFalse(self.target.exists(), "the target folder was created")
        self.assertEqual(files_under(self.outside), {}, "a file landed outside the target")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()),
                         ["bad.zip", "outside"])

    def refused_archive(self, fragment: str, entries: dict, **how) -> str:
        archive = write_archive(self.tmp / "bad.zip", entries, **how)
        message = self.refused(fragment, store.restore, archive, self.target)
        self.assert_nothing_written()
        return message

    def test_the_hand_made_archive_restores_when_nothing_is_wrong_with_it(self):
        # The control: every refusal below changes one thing about this archive.
        archive = write_archive(self.tmp / "good.zip", self.good)
        store.restore(archive, self.target)
        self.assertEqual(files_under(self.target), self.good)

    def test_a_folder_that_is_not_empty_is_refused(self):
        archive = write_archive(self.tmp / "good.zip", self.good)
        self.target.mkdir()
        (self.target / "mine.txt").write_text("keep me", encoding="utf-8")
        self.refused("the folder is not empty", store.restore, archive, self.target)
        self.assertEqual(files_under(self.target), {"mine.txt": b"keep me"})
        # A store that is already there is a non-empty folder like any other.
        existing = self.new_store("existing")
        before = files_under(existing)
        self.refused("the folder is not empty", store.restore, archive, existing)
        self.assertEqual(files_under(existing), before)

    def test_an_entry_with_an_absolute_path_is_refused(self):
        # The temporary folder's own path without its drive: /…/outside/abs.txt
        name = "/" + (self.outside / "abs.txt").relative_to(self.outside.anchor).as_posix()
        self.assertTrue(name.startswith("/") and ":" not in name)
        self.refused_archive("is an absolute path", {**self.good, name: b"escaped"})

    def test_an_entry_that_steps_out_with_dot_dot_is_refused(self):
        for name in ("../outside/up.txt", "evidence/../../outside/up.txt", ".."):
            with self.subTest(name=name):
                self.refused_archive("steps out of the folder with '..'",
                                     {**self.good, name: b"escaped"})

    def test_an_entry_with_a_drive_letter_is_refused(self):
        # This folder's own drive, so the entry points nowhere but here.
        drive = self.tmp.drive or "Z:"
        inside = (self.outside / "drive.txt").relative_to(self.outside.anchor).as_posix()
        for name in (f"{drive}/{inside}", f"{drive}drive.txt"):
            with self.subTest(name=name):
                self.refused_archive("holds a colon, which names a drive",
                                     {**self.good, name: b"escaped"})

    def test_a_file_that_does_not_match_its_hash_is_refused(self):
        # Same length, so the size agrees and only the hash can tell.
        claimed = {**self.good, "inventory.json": INVENTORY}
        held = {**self.good, "inventory.json": INVENTORY.replace(b"[]", b"[ ")}
        self.assertEqual(len(held["inventory.json"]), len(INVENTORY))
        message = self.refused_archive("does not match its hash in the list (list ",
                                       held, listed=claimed)
        self.assertIn(sha256(INVENTORY), message)
        self.assertIn(sha256(held["inventory.json"]), message)

    def test_a_file_the_list_does_not_name_is_refused(self):
        self.refused_archive("a file the list does not name: 'extra.txt'",
                             {**self.good, "extra.txt": b"unlisted"}, listed=self.good)

    def test_a_file_the_list_names_and_the_archive_lacks_is_refused(self):
        self.refused_archive("'machines.json', which the archive does not hold",
                             self.good, listed={**self.good, "machines.json": b"{}"})

    def test_a_size_that_differs_from_the_list_is_refused(self):
        self.refused_archive("bytes in the archive and", {**self.good, "notes.txt": b"longer"},
                             listed={**self.good, "notes.txt": b"long"})

    def test_two_entries_one_folder_cannot_hold_apart_are_refused(self):
        self.refused_archive("names 'inventory.json' twice", self.good, repeat="inventory.json")
        self.refused_archive("differ only by case",
                             {**self.good, "Notes.txt": b"a", "notes.txt": b"b"})

    def test_an_archive_that_is_not_a_store_export_is_refused(self):
        with zipfile.ZipFile(self.tmp / "bad.zip", "w") as archive:
            archive.writestr("store.json", MARKER)
        self.refused("holds no export-list.json", store.restore, self.tmp / "bad.zip", self.target)
        self.assert_nothing_written()
        self.refused_archive("holds no store.json", {"inventory.json": INVENTORY})
        self.refused_archive("does not say kind", self.good,
                             listing=b'{"schema_version": 0, "kind": "other", "files": []}')
        self.refused_archive("is schema_version 1", self.good, listing=json.dumps(
            {"schema_version": 1, "kind": "openbuildcore-store-export", "files": []}).encode())
        self.refused_archive("files must be a list of path, bytes and sha256", self.good,
                             listing=json.dumps({
                                 "schema_version": 0, "kind": "openbuildcore-store-export",
                                 "files": [{"path": "store.json"}]}).encode())
        (self.tmp / "bad.zip").write_bytes(b"not a zip at all")
        self.refused("cannot be read as a zip archive", store.restore,
                     self.tmp / "bad.zip", self.target)
        self.assert_nothing_written()

    def test_names_windows_cannot_hold_are_refused_wherever_the_archive_is_read(self):
        for name, fragment in (
                ("evidence\\..\\up.txt", "holds a backslash"),
                ("a/./b", "'.' step"), ("a//b", "empty step"), ("folder/", "empty step"),
                ("", "empty name"), ("a\nb", "control character"),
                ("nul", "Windows cannot hold"), ("logs/COM1.txt", "Windows cannot hold"),
                ("notes.", "Windows cannot hold"), ("notes ", "Windows cannot hold")):
            with self.subTest(name=name):
                self.assertIn(fragment, store.entry_problem(name) or "")
        for name in ("store.json", "evidence/scans/plate.bin", "a..b/c", "..a", "console.txt"):
            with self.subTest(name=name):
                self.assertIsNone(store.entry_problem(name))


class ExportRefusalTests(_Case):

    def test_it_never_exports_the_example_files_as_a_store(self):
        err = io.StringIO()
        with environment(), contextlib.redirect_stderr(err):
            code = store.main(["export", str(self.tmp / "export.zip")])
        self.assertEqual(code, 2)
        self.assertIn("no store named", err.getvalue())
        self.assertFalse((self.tmp / "export.zip").exists())
        self.refused("is not a store", store.export, ROOT / "example", self.tmp / "export.zip")
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_it_refuses_to_write_inside_the_store_or_over_a_file(self):
        folder = self.new_store()
        before = files_under(folder)
        self.refused("is inside the store", store.export, folder, folder / "backup.zip")
        self.refused("is inside the store", store.export, folder,
                     folder / "exports" / "backup.zip")
        there = self.tmp / "there.zip"
        there.write_bytes(b"an earlier export")
        self.refused("never written over another", store.export, folder, there)
        self.assertEqual(there.read_bytes(), b"an earlier export")
        self.assertEqual(files_under(folder), before)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["store", "there.zip"])

    def test_it_refuses_a_store_file_it_could_not_restore(self):
        folder = self.new_store()
        (folder / "export-list.json").write_text("{}", encoding="utf-8")
        self.refused("the name the export gives its own list", store.export, folder,
                     self.tmp / "export.zip")
        (folder / "export-list.json").unlink()
        with mock.patch.object(store, "_store_files",
                               return_value=[("nul", folder / "store.json")]):
            self.refused("rename it before exporting", store.export, folder,
                         self.tmp / "export.zip")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["store"])

    def test_it_refuses_a_link_in_the_store(self):
        folder = self.new_store()
        secret = self.tmp / "elsewhere.txt"
        secret.write_text("not part of the store", encoding="utf-8")
        try:
            os.symlink(secret, folder / "link.txt")
        except (OSError, NotImplementedError):
            self.skipTest("this account cannot create a symbolic link")
        self.refused("is a link", store.export, folder, self.tmp / "export.zip")
        self.assertFalse((self.tmp / "export.zip").exists())


class CommandLineTests(_Case):

    def run_store(self, *argv) -> tuple:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = store.main([str(arg) for arg in argv])
        return code, out.getvalue(), err.getvalue()

    def test_init_export_and_restore_from_the_command_line(self):
        folder, archive, back = self.tmp / "store", self.tmp / "export.zip", self.tmp / "back"
        with environment():
            code, out, err = self.run_store("init", folder)
            self.assertEqual((code, err), (0, ""))
            self.assertIn(f"OBC_STORE={folder}", out)
            self.assertEqual(self.run_store("init", folder)[0], 2)
            code, out, _ = self.run_store("copy-example-machine", "example-small-fdm",
                                          "--measurements", "drop", "--store", folder)
            self.assertEqual(code, 0)
            self.assertIn("every measured block left unmeasured", out)
        with environment(OBC_STORE=folder):                     # found from configuration
            code, out, err = self.run_store("export", archive)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("3 file(s)", out)
        self.assertIn("sha256 " + sha256(archive.read_bytes()), out)
        with environment():
            code, out, err = self.run_store("restore", archive, back)
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(files_under(back), files_under(folder))
            code, out, err = self.run_store("restore", archive, back)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("the folder is not empty", err)

    def test_the_machine_tool_says_on_stderr_when_it_read_the_example(self):
        out, err = io.StringIO(), io.StringIO()
        with environment(), mock.patch.object(sys, "argv", ["machines.py", "list", "--json"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(machines.main(), 0)
        self.assertEqual(json.loads(out.getvalue()), EXAMPLE_MACHINES)   # stdout is unchanged
        self.assertIn("reading example data, not a user's store", err.getvalue())
        self.assertIn("OBC_STORE", err.getvalue())

    def test_a_misconfigured_store_stops_each_tool_with_exit_2(self):
        absent = self.tmp / "absent"
        for module, argv in ((machines, ["machines.py", "list"]),
                             (advisor, ["advisor.py", "inventory"]),
                             (validate, ["validate.py"])):
            with self.subTest(tool=argv[0]):
                out, err = io.StringIO(), io.StringIO()
                with environment(OBC_STORE=absent), mock.patch.object(sys, "argv", argv), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(module.main(), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("the folder does not exist", err.getvalue())

    def registry(self) -> Path:
        """A registry of one part, so no test here needs OpenPartsCore."""
        data = self.tmp / "parts" / "data" / "boards"
        data.mkdir(parents=True)
        (data / "mcu.json").write_text(json.dumps(
            {"id": "boards/mcu", "name": "Test MCU",
             "attributes": {"capabilities": ["gpio"]}}), encoding="utf-8")
        return self.tmp / "parts"

    def test_the_advisor_and_the_validator_read_the_store(self):
        parts = self.registry()
        folder = self.new_store()
        (folder / "inventory.json").write_text(json.dumps(
            {"schema_version": 0, "items": [{"part_id": "boards/mcu", "qty": 2}]}),
            encoding="utf-8")
        self.write_machines(folder, machine_v0())
        out, err = io.StringIO(), io.StringIO()
        argv = ["advisor.py", "inventory", "--json", "--parts", str(parts)]
        with environment(OBC_STORE=folder), mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(advisor.main(), 0)
        self.assertEqual([(item["part_id"], item["qty"]) for item in json.loads(out.getvalue())],
                         [("boards/mcu", 2)])
        self.assertEqual(err.getvalue(), "")

        # The validator checks the store's files: break one and it says so.
        (folder / "inventory.json").write_text(json.dumps(
            {"schema_version": 0, "items": [{"part_id": "boards/absent", "qty": 1}]}),
            encoding="utf-8")
        out = io.StringIO()
        argv = ["validate.py", "--parts", str(parts)]
        with environment(OBC_STORE=folder), mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(validate.main(), 1)
        self.assertIn("boards/absent", out.getvalue())
        self.assertIn("plus 1 machine(s)", out.getvalue())


class _FakeToolError(Exception):
    """Stands in for the MCP SDK's ToolError, which is not a ValueError either."""


class _FakeServer:
    """Stands in for the MCP SDK's server, so the tools can be called as functions."""

    def __init__(self, name):
        self.name = name

    def tool(self):
        return lambda function: function


def load_server():
    """obc_mcp.server, imported against a stand-in SDK. CI installs no SDK, and the
    tools are plain functions once the decorator is out of the way."""
    sys.path.insert(0, str(ROOT))
    import obc_mcp
    missing = object()
    before = getattr(obc_mcp, "server", missing)
    fake = types.ModuleType("mcp.server")
    fake.MCPServer = _FakeServer
    exceptions = types.ModuleType("mcp.server.mcpserver.exceptions")
    exceptions.ToolError = _FakeToolError
    with mock.patch.dict(sys.modules, {
            "mcp": types.ModuleType("mcp"), "mcp.server": fake,
            "mcp.server.mcpserver": types.ModuleType("mcp.server.mcpserver"),
            "mcp.server.mcpserver.exceptions": exceptions}):
        sys.modules.pop("obc_mcp.server", None)
        module = importlib.import_module("obc_mcp.server")
    if before is missing:
        del obc_mcp.server
    else:
        obc_mcp.server = before
    return module


class ServerTests(_Case):

    @classmethod
    def setUpClass(cls):
        cls.server = load_server()

    def registry_for(self, inventory_path: Path) -> Path:
        """A registry holding exactly the parts an inventory names."""
        data = self.tmp / "parts" / "data"
        data.mkdir(parents=True)
        items = json.loads(inventory_path.read_text(encoding="utf-8"))["items"]
        for number, item in enumerate(items):
            (data / f"{number}.json").write_text(json.dumps(
                {"id": item["part_id"], "name": "Test part",
                 "attributes": {"capabilities": []}}), encoding="utf-8")
        return self.tmp / "parts"

    def test_with_nothing_configured_every_answer_says_it_is_example_data(self):
        server = self.server
        parts = self.registry_for(ROOT / "example" / "inventory.json")
        with environment(OPC_DIR=parts):
            answers = {
                "inventory": server.inventory(),
                "what_can_i_build": server.what_can_i_build(),
                "shopping_list": server.shopping_list(),
                "list_machines": server.list_machines(),
                "can_print": server.can_print("40x30x12"),
            }
        for tool, answer in answers.items():
            with self.subTest(tool=tool):
                self.assertTrue(answer["data_source"]["example_data"])
                self.assertIn("not the user's records", answer["data_source"]["note"])
        self.assertEqual(len(answers["inventory"]["items"]), 6)
        self.assertEqual(answers["list_machines"]["machines"], EXAMPLE_MACHINES)
        self.assertEqual(len(answers["can_print"]["machines"]), 3)
        self.assertEqual(set(answers["what_can_i_build"]),
                         {"data_source", "results", "ranking"})
        self.assertEqual(set(answers["inventory"]["data_source"]),
                         {"inventory", "example_data", "note"})
        self.assertEqual(set(answers["shopping_list"]["data_source"]),
                         {"inventory", "machines", "example_data", "note"})

    def test_a_version_1_inventory_comes_back_in_three_groups(self):
        # ADR-0015. Every value here is invented for the test.
        server = self.server
        folder = self.new_store()
        label_text = "{pm:INVENTED-0603,qty:40}"

        def line(item_id, part_id, confidence, count, method, evidence=None, candidates=None):
            return {"item_id": item_id, "part_id": part_id, "candidates": candidates,
                    "confidence": confidence, "bin": False,
                    "quantity": {"count": count, "method": method}, "location": None,
                    "evidence": evidence, "history": None, "note": None}

        def seen(kind):
            return [{"kind": kind, "image_sha256": "a" * 64, "scan_record": None,
                     "decoder": {"name": "invented-decoder", "version": "0.1"},
                     "raw_value": label_text}]

        (folder / "inventory.json").write_text(json.dumps({
            "schema_version": 1, "owner": None, "note": None, "items": [
                line("mine", "boards/mine", "confirmed_by_user", 3, "counted-by-user"),
                line("bag", "electronic/bag", "decoded_label", 40, "read-from-label",
                     seen("distributor-label")),
                line("guess", "electronic/guess", "inferred", 2, "counted-by-user",
                     seen("marking-ocr")),
                line("mystery", None, None, 1, "counted-by-user",
                     candidates=["electronic/guess"]),
            ]}), encoding="utf-8")
        data = self.tmp / "parts" / "data"
        data.mkdir(parents=True)
        for number, part_id in enumerate(("boards/mine", "electronic/bag", "electronic/guess")):
            (data / f"{number}.json").write_text(json.dumps(
                {"id": part_id, "name": "Test part", "attributes": {"capabilities": []}}),
                encoding="utf-8")
        with environment(OBC_STORE=folder, OPC_DIR=self.tmp / "parts"):
            answer = server.inventory()
            (folder / "inventory.json").write_text(json.dumps(
                {"schema_version": 1, "owner": None, "note": None,
                 "items": [line("mine", "boards/ghost", "confirmed_by_user", 3,
                                "counted-by-user")]}), encoding="utf-8")
            with self.assertRaises(server.ToolError) as refusal:
                server.inventory()
            with self.assertRaises(server.ToolError):
                server.what_can_i_build()
        self.assertEqual(answer["schema_version"], 1)
        self.assertEqual([(i["part_id"], i["qty"], i["qty_estimated"]) for i in answer["items"]],
                         [("boards/mine", 3, 0), ("electronic/bag", 40, 40)])
        self.assertEqual([(i["part_id"], i["qty"]) for i in answer["probably_have"]],
                         [("electronic/guess", 2)])
        self.assertEqual(answer["unidentified"],
                         [{"item_id": "mystery", "count": 1, "location": None,
                           "candidates": ["electronic/guess"]}])
        self.assertNotIn(label_text, json.dumps(answer))
        self.assertIn("not a valid version 1 file", str(refusal.exception))

    def test_a_version_0_inventory_does_not_say_what_was_estimated(self):
        server = self.server
        parts = self.registry_for(ROOT / "example" / "inventory.json")
        with environment(OPC_DIR=parts):
            answer = server.inventory()
        self.assertEqual(answer["schema_version"], 0)
        self.assertEqual({item["qty_estimated"] for item in answer["items"]}, {None})
        self.assertEqual((answer["probably_have"], answer["unidentified"]), ([], []))

    def test_with_a_store_the_answers_are_the_users_and_say_so(self):
        server = self.server
        folder = self.new_store()
        (folder / "inventory.json").write_text(json.dumps(
            {"schema_version": 0, "items": [{"part_id": "boards/mine", "qty": 3}]}),
            encoding="utf-8")
        self.write_machines(folder, machine_with_a_fit())
        parts = self.registry_for(folder / "inventory.json")
        with environment(OBC_STORE=folder, OPC_DIR=parts):
            owned = server.inventory()
            declared = server.list_machines()
            a_project = server.what_can_i_build()["results"][0]["project"]
            one = server.gaps(a_project)
        self.assertEqual([(i["part_id"], i["qty"]) for i in owned["items"]], [("boards/mine", 3)])
        self.assertEqual(owned["data_source"]["inventory"],
                         {"path": str(folder / "inventory.json"), "origin": "store",
                          "example": False, "present": True})
        self.assertEqual((owned["data_source"]["example_data"], owned["data_source"]["note"]),
                         (False, None))
        self.assertEqual(declared["machines"], [machine_with_a_fit()])
        self.assertEqual(declared["data_source"]["machines"]["origin"], "store")
        self.assertEqual(one["project"], a_project)
        self.assertFalse(one["data_source"]["example_data"])

    def test_a_new_store_declares_no_machines_and_that_is_an_answer(self):
        server = self.server
        folder = self.new_store()
        with environment(OBC_STORE=folder):
            declared = server.list_machines()
            verdicts = server.can_print("40x30x12")
        for answer in (declared, verdicts):
            self.assertEqual(answer["machines"], [])
            self.assertEqual(answer["data_source"]["machines"]["present"], False)
            self.assertFalse(answer["data_source"]["example_data"])

    def test_a_misconfigured_store_is_a_tool_error_and_not_the_example(self):
        server = self.server
        folder = self.new_store()
        cases = (({"OBC_STORE": self.tmp / "absent"}, "the folder does not exist"),
                 ({"OBC_STORE": folder, "OBC_MACHINES": self.tmp / "m.json"}, "are both set"))
        for values, fragment in cases:
            with self.subTest(fragment=fragment), environment(**values):
                # A ToolError reaches the caller with its text; SystemExit would end the server.
                with self.assertRaises(server.ToolError) as caught:
                    server.list_machines()
                self.assertIn(fragment, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
