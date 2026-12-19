"""Applying a confirmed inventory proposal, and undoing one (ADR-0017).

`scripts/apply_proposal.py` writes the inventory a proposal makes over the
store's, keeps the proposal and the inventory as it was, and puts that back on
an undo. These tests hold it to three things. A refusal leaves the store as it
found it: each one compares everything in the store, byte for byte, before
and after. Each check has a test that fails when the check is taken out. And
nothing is written but what it says, inside the store: an audit hook lists
every file opened to write and every other change to the file system.
"""

from __future__ import annotations

import builtins
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import advisor  # noqa: E402
import apply_proposal  # noqa: E402
import proposal as proposal_lib  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402
from test_inventory_proposal import (CHANGES_SOMETHING, OPENS_TO_WRITE, WATCH,  # noqa: E402
                                     add, change, proposal, remove)
from test_inventory_v1 import IDS, REGISTRY, inventory, item, labelled  # noqa: E402
from test_store import environment, sha256  # noqa: E402

AT = "2026-12-18T12:00:00Z"
# The proposal most tests apply: one line counted again, one given away, one found.
CHANGES = (change(item(quantity={"count": 4, "method": "counted-by-user"})),
           remove("bag-1"),
           add(item(item_id="line-2", part_id="electronic/bmp388")))
CONFIRM_SHAPE = ("the confirmation is not a SHA-256, which is 64 hexadecimal digits as the "
                 "preview prints them")
STRAY = "which is not a numbered folder an apply made"
NO_RECORD = "applied/1: has no record.json"


def _is_link(path: Path) -> bool:
    return os.path.islink(path) or getattr(os.path, "isjunction", lambda _: False)(path)


def tree(folder: Path) -> dict:
    """Everything under `folder`: a file's bytes, None for a folder, a link's target.

    A link is read, never followed, so what it points at is not taken for
    part of the store.
    """
    found = {}
    for top, folders, files in os.walk(folder):
        for name in folders + files:
            path = Path(top) / name
            key = path.relative_to(folder).as_posix()
            if _is_link(path):
                found[key] = ("link", os.readlink(path))
            elif path.is_dir():
                found[key] = None
            else:
                found[key] = path.read_bytes()
    return found


def watched_run(before=None, after=None):
    """A `_Run` whose writes a test can change on the way in, or follow with a step."""
    class Watched(apply_proposal._Run):
        def write(self, path, data, taken=None):
            if before is not None:
                data = before(path, data)
            problems = super().write(path, data, taken)
            if after is not None:
                after(path)
            return problems
    return Watched


def failing_open(name: str):
    """An `open` that refuses one file name, as a full disk or a locked file would."""
    def opener(path, *args, **kwargs):
        if Path(path).name == name:
            raise PermissionError(13, "refused by the test", str(path))
        return builtins.open(path, *args, **kwargs)
    return opener


def racing_open(name: str, data: bytes):
    """An `open` that first makes one file, as another run would between the look and the open."""
    def opener(path, *args, **kwargs):
        if Path(path).name == name and not os.path.lexists(path):
            Path(path).write_bytes(data)
        return builtins.open(path, *args, **kwargs)
    return opener


def refused_by_the_test(*args, **kwargs):
    raise PermissionError(13, "refused by the test")


def spoil_the_candidate(path: Path, data: bytes) -> bytes:
    return data + b" " if path.name == apply_proposal.CANDIDATE else data


class _Case(unittest.TestCase):
    """A store holding a version 1 inventory of two lines, and a proposal over it."""

    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.tmp = Path(made.name).resolve()
        self.folder = self.tmp / "store"
        store.init(self.folder)
        self.live = self.folder / "inventory.json"
        # Not the layout an apply writes, so a test sees which bytes are kept.
        self.base = json.dumps(inventory(item(), labelled())).encode("utf-8")
        self.live.write_bytes(self.base)
        self.other = json.dumps(inventory(item())).encode("utf-8")
        self.path = self.tmp / "proposal.json"
        self.sha = self.write_proposal(*CHANGES)

    def write_proposal(self, *changes, path: Path | None = None, **overrides) -> str:
        """Write a proposal over the inventory as it is now; returns its SHA-256."""
        doc = proposal(*changes, inventory_sha256=sha256(self.live.read_bytes()))
        doc.update(overrides)
        data = json.dumps(doc, indent=2).encode("utf-8")
        (path or self.path).write_bytes(data)
        return sha256(data)

    def apply(self, confirm: str | None = None, path: Path | None = None) -> dict:
        return apply_proposal.apply(self.folder, path or self.path,
                                    self.sha if confirm is None else confirm, IDS, AT)

    def undo(self, confirm: str | None = None) -> dict:
        return apply_proposal.undo(self.folder, IDS, confirm, AT)

    def live_sha(self) -> str:
        return sha256(self.live.read_bytes())

    def assertRefused(self, result: dict, *fragments: str) -> None:
        self.assertEqual(result["status"], "refused", result)
        self.assertTrue(any(all(fragment in problem for fragment in fragments)
                            for problem in result["problems"]),
                        f"no problem says {fragments!r}: {result['problems']}")

    def assertRefusedAsFound(self, act, *fragments: str) -> dict:
        before = tree(self.folder)
        result = act()
        self.assertRefused(result, *fragments)
        self.assertEqual(tree(self.folder), before)
        return result

    def assertAllRefused(self, *fragments: str) -> None:
        """An apply, an undo shown and an undo made are each refused, and write nothing."""
        confirm = self.live_sha()
        for name, act in (("apply", self.apply), ("undo shown", self.undo),
                          ("undo made", lambda: self.undo(confirm))):
            with self.subTest(name):
                self.assertRefusedAsFound(act, *fragments)

    def assertUndoRefused(self, *fragments: str) -> None:
        confirm = self.live_sha()
        for name, act in (("shown", self.undo), ("made", lambda: self.undo(confirm))):
            with self.subTest(name):
                self.assertRefusedAsFound(act, *fragments)

    def run_main(self, *argv, env: dict | None = None) -> tuple:
        env = {"OBC_STORE": str(self.folder)} if env is None else env
        out, err = io.StringIO(), io.StringIO()
        with environment(**env), \
                mock.patch.object(advisor, "load_registry", return_value=REGISTRY), \
                mock.patch.object(apply_proposal, "now", return_value=AT), \
                redirect_stdout(out), redirect_stderr(err):
            code = apply_proposal.main([str(arg) for arg in argv])
        return code, out.getvalue() + err.getvalue()

    def good_record(self) -> dict:
        return {"schema_version": 0, "proposal_id": "proposal-1", "proposal_sha256": "a" * 64,
                "inventory_before_sha256": "b" * 64, "inventory_after_sha256": self.live_sha(),
                "applied_at": AT}

    def write_record(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        (folder / "record.json").write_bytes(apply_proposal._json_bytes(self.good_record()))

    def link(self, target: Path, path: Path, folder: bool = True) -> None:
        try:
            os.symlink(target, path, target_is_directory=folder)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"no link can be made here ({type(exc).__name__})")


class StoreChoiceTest(_Case):
    """An apply writes the inventory in a store, never the example or a lone file."""

    def test_nothing_named_is_refused(self):
        with self.assertRaisesRegex(store.StoreError, "no store named"):
            apply_proposal.store_folder({})

    def test_the_example_is_never_written_however_it_is_reached(self):
        example = store.Source("inventory", store.EXAMPLE["inventory"], "store")
        with mock.patch.object(store, "resolve", return_value=example), \
                self.assertRaisesRegex(store.StoreError, "is never written"):
            apply_proposal.store_folder({})

    def test_a_file_reached_any_other_way_than_a_store_is_refused(self):
        # Not the example, and not named by OBC_STORE: the store is the only route.
        given = store.Source("inventory", self.live, "argument")
        with mock.patch.object(store, "resolve", return_value=given), \
                self.assertRaisesRegex(store.StoreError, "no store named"):
            apply_proposal.store_folder({})

    def test_a_lone_inventory_file_is_refused(self):
        with self.assertRaisesRegex(store.StoreError, "names one inventory file, not a store"):
            apply_proposal.store_folder({"OBC_INVENTORY": str(self.live)})

    def test_a_store_and_a_lone_file_together_are_refused(self):
        with self.assertRaisesRegex(store.StoreError, "are both set"):
            apply_proposal.store_folder({"OBC_STORE": str(self.folder),
                                         "OBC_INVENTORY": str(self.live)})

    def test_the_store_named_is_the_one_written(self):
        found = apply_proposal.store_folder({"OBC_STORE": str(self.folder)})
        self.assertEqual(found.resolve(), self.folder)

    def test_the_command_stops_without_a_store(self):
        example = store.EXAMPLE["inventory"].read_bytes()
        code, output = self.run_main("apply", self.path, "--confirm", self.sha, env={})
        self.assertEqual(code, 2)
        self.assertIn("no store named", output)
        self.assertEqual(store.EXAMPLE["inventory"].read_bytes(), example)

    def test_the_command_stops_at_a_folder_that_is_not_a_store(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        code, output = self.run_main("undo", env={"OBC_STORE": str(empty)})
        self.assertEqual(code, 2)
        self.assertIn("is not a store", output)
        self.assertEqual(tree(empty), {})


class ConfirmationTest(_Case):
    """An apply is made only on the hash of the very file that was previewed."""

    def test_a_confirmation_that_is_not_a_hash_is_refused_and_not_repeated(self):
        for confirm in ("abc", "g" * 64, self.sha[:63], " " + self.sha, self.sha + "\n",
                        self.sha + "0", ""):
            with self.subTest(confirm=confirm):
                result = self.assertRefusedAsFound(lambda: self.apply(confirm), CONFIRM_SHAPE)
                self.assertEqual(result["problems"], [CONFIRM_SHAPE])

    def test_the_hash_may_be_written_in_capitals(self):
        self.assertEqual(self.apply(self.sha.upper())["status"], "applied")

    def test_the_hash_of_the_file_before_it_was_made_again_is_refused(self):
        earlier = self.sha
        now = self.write_proposal(*CHANGES, note="made again")
        result = self.assertRefusedAsFound(
            lambda: self.apply(earlier),
            "proposal.json: the confirmation is not this file's SHA-256")
        # The hash it should have been is not shown: a confirmation is copied
        # from the preview, which shows what it confirms.
        self.assertNotIn(now, json.dumps(result))
        self.assertNotIn(now, apply_proposal.render(result))


class ProposalTest(_Case):
    """A proposal the preview refuses is refused here too, before anything is written."""

    def test_a_proposal_that_does_not_fit_the_inventory_is_refused(self):
        self.sha = self.write_proposal(add(item()))
        self.assertRefusedAsFound(self.apply, "and the inventory holds a line")

    def test_a_proposal_made_against_another_inventory_is_refused(self):
        self.sha = self.write_proposal(*CHANGES, inventory_sha256="d" * 64)
        self.assertRefusedAsFound(self.apply, "make the proposal again")

    def test_a_version_0_inventory_is_refused(self):
        # As in a store made before init wrote version 1 (ADR-0018).
        self.folder = self.tmp / "version-0"
        store.init(self.folder)
        (self.folder / "inventory.json").write_bytes(
            json.dumps({"schema_version": 0, "items": []}).encode("utf-8"))
        self.assertRefusedAsFound(self.apply, "inventory.json: is a version 0 inventory")


class RaceTest(_Case):
    """What changes between the check and the write is caught, and nothing is left behind."""

    def test_an_inventory_changed_and_changed_back_is_refused(self):
        # The copy kept for an undo must be the inventory the proposal was
        # checked against. Changed after the check and changed back before the
        # replace, the inventory would pass the last look but not the copy.
        lay, applied = proposal_lib.lay, apply_proposal._applied

        def lay_then_change(*args):
            laid = lay(*args)
            self.live.write_bytes(self.other)
            return laid

        def change_back_then_list(folder):
            self.live.write_bytes(self.base)
            return applied(folder)

        expected = {**tree(self.folder), "inventory.json": self.other}
        with mock.patch.object(proposal_lib, "lay", lay_then_change), \
                mock.patch.object(apply_proposal, "_applied", change_back_then_list):
            result = self.apply()
        self.assertRefused(result, "inventory.json: has changed since the proposal was "
                                   "checked against it")
        self.assertEqual(tree(self.folder), expected)

    def test_an_inventory_changed_while_the_copies_are_written_is_refused(self):
        def change_live(path):
            if path.name == apply_proposal.KEPT_INVENTORY:
                self.live.write_bytes(self.other)

        expected = {**tree(self.folder), "inventory.json": self.other}
        with mock.patch.object(apply_proposal, "_Run", watched_run(after=change_live)):
            result = self.apply()
        self.assertRefused(result, "inventory.json: has changed since the proposal was "
                                   "checked against it")
        self.assertEqual(tree(self.folder), expected)

    def test_a_proposal_changed_after_its_check_is_refused(self):
        lay = proposal_lib.lay

        def lay_then_change(*args):
            laid = lay(*args)
            self.path.write_bytes(self.path.read_bytes() + b" ")
            return laid

        with mock.patch.object(proposal_lib, "lay", lay_then_change):
            self.assertRefusedAsFound(
                self.apply, "proposal.json: has changed since it was checked; preview it again")

    def test_a_file_in_the_way_is_left_as_it_is(self):
        (self.folder / apply_proposal.CANDIDATE).write_bytes(b"left by a run that stopped")
        result = self.assertRefusedAsFound(self.apply, apply_proposal.IN_THE_WAY)
        self.assertEqual(result["problems"], [apply_proposal.IN_THE_WAY])

    def test_a_link_to_nothing_in_the_way_is_left_as_it_is(self):
        # On Windows the open alone would follow it and make its target, outside the store.
        outside = self.tmp / "outside.json"
        self.link(outside, self.folder / apply_proposal.CANDIDATE, folder=False)
        result = self.assertRefusedAsFound(self.apply, apply_proposal.IN_THE_WAY)
        self.assertEqual(result["problems"], [apply_proposal.IN_THE_WAY])
        self.assertFalse(os.path.lexists(outside))

    def test_a_file_made_between_the_look_and_the_open_is_not_written_over(self):
        made = b"made by another run"
        with mock.patch.object(apply_proposal, "open",
                               racing_open(apply_proposal.CANDIDATE, made), create=True):
            result = self.apply()
        self.assertEqual(result["problems"], [apply_proposal.IN_THE_WAY])
        self.assertEqual((self.folder / apply_proposal.CANDIDATE).read_bytes(), made)
        self.assertEqual(self.live.read_bytes(), self.base)

    def test_a_candidate_that_reads_back_wrong_is_refused(self):
        with mock.patch.object(apply_proposal, "_Run", watched_run(before=spoil_the_candidate)):
            self.assertRefusedAsFound(
                self.apply, "inventory.json.new: what was read back is not what was written")

    def test_an_inventory_that_cannot_be_replaced_is_left_as_it_was(self):
        with mock.patch.object(os, "replace", side_effect=refused_by_the_test):
            self.assertRefusedAsFound(self.apply,
                                      "inventory.json: cannot be replaced (PermissionError)")

    def test_what_cannot_be_taken_back_is_listed_first(self):
        with mock.patch.object(os, "replace", side_effect=refused_by_the_test), \
                mock.patch.object(Path, "unlink", refused_by_the_test), \
                mock.patch.object(Path, "rmdir", refused_by_the_test):
            result = self.apply()
        left = ["applied/1/inventory.before.json", "applied/1/proposal.json", "applied/1",
                "applied", "inventory.json.new"]
        self.assertEqual(result["problems"],
                         [f"{name}: was made by this run and cannot be removed "
                          "(PermissionError); remove it by hand" for name in left]
                         + ["inventory.json: cannot be replaced (PermissionError)"])
        self.assertEqual(result["problem_count"], 6)


class AppliedFolderTest(_Case):
    """applied/ holds only the numbered folders an apply made; anything else stops every run."""

    def setUp(self):
        super().setUp()
        self.applied = self.folder / "applied"

    def test_a_folder_without_its_record_stops_everything(self):
        (self.applied / "1").mkdir(parents=True)
        self.assertAllRefused(NO_RECORD, "nothing applies or undoes until then")

    def test_anything_but_a_numbered_folder_stops_everything(self):
        for name in ("01", "0", "x", "-1", "café"):
            with self.subTest(folder=name):
                self.write_record(self.applied / name)
                self.assertAllRefused("applied: holds " + validate._shown(name), STRAY)
                shutil.rmtree(self.applied)
        for name in ("1.json", "2"):
            with self.subTest(file=name):
                self.applied.mkdir()
                (self.applied / name).write_bytes(apply_proposal._json_bytes(self.good_record()))
                self.assertAllRefused("applied: holds " + validate._shown(name), STRAY)
                shutil.rmtree(self.applied)

    def test_applied_as_a_file_stops_everything(self):
        self.applied.write_bytes(b"not a folder")
        self.assertAllRefused("applied: is not a folder (it is a file or a link)")

    def test_applied_as_a_link_stops_everything(self):
        outside = self.tmp / "outside"
        self.write_record(outside / "1")
        self.link(outside, self.applied)
        self.assertAllRefused("applied: is not a folder (it is a file or a link)")

    def test_applied_as_a_link_to_nothing_stops_everything(self):
        self.link(self.tmp / "outside", self.applied)
        self.assertAllRefused("applied: is not a folder (it is a file or a link)")

    def test_a_numbered_link_stops_everything(self):
        outside = self.tmp / "outside"
        self.write_record(outside)
        self.applied.mkdir()
        self.link(outside, self.applied / "1")
        self.assertAllRefused('applied: holds "1"', STRAY)


class RecordTest(_Case):
    """A record that is not one an apply wrote stops the next apply and every undo."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.apply()["status"], "applied")
        self.record = self.folder / "applied" / "1" / "record.json"
        self.good = json.loads(self.record.read_bytes())
        self.second_path = self.tmp / "second.json"
        self.second = self.write_proposal(remove("line-2"), path=self.second_path,
                                          proposal_id="proposal-2")

    def written(self, **changes) -> bytes:
        return apply_proposal._json_bytes({**self.good, **changes})

    def assertRecordRefused(self, data: bytes, *fragments: str) -> None:
        self.record.write_bytes(data)
        confirm = self.live_sha()
        for name, act in (("apply", lambda: self.apply(self.second, self.second_path)),
                          ("undo shown", self.undo), ("undo made", lambda: self.undo(confirm))):
            with self.subTest(name):
                self.assertRefusedAsFound(act, *fragments)

    def test_the_record_an_apply_writes_is_read_back(self):
        self.assertEqual(apply_proposal._read_record(self.folder, 1), (self.good, []))

    def test_a_record_with_other_keys_is_refused(self):
        extra = {**self.good, "approved_by": "someone"}
        missing = {key: value for key, value in self.good.items() if key != "applied_at"}
        for doc in (extra, missing):
            with self.subTest(keys=sorted(doc)):
                self.assertRecordRefused(apply_proposal._json_bytes(doc),
                                         "applied/1/record.json: does not hold exactly the keys")

    def test_a_record_of_another_version_is_refused(self):
        for version in (1, "0", False, 0.0, None):
            with self.subTest(version=version):
                self.assertRecordRefused(
                    self.written(schema_version=version),
                    "applied/1/record.json: schema_version " + validate._shown(version),
                    "is not a version this code reads (0)")

    def test_a_record_hash_that_is_not_one_is_refused(self):
        for key in apply_proposal.RECORD_HASHES:
            for value in ("A" * 64, "a" * 63, None):
                with self.subTest(key=key, value=value):
                    self.assertRecordRefused(
                        self.written(**{key: value}),
                        f"applied/1/record.json: {key} is not a SHA-256 in lowercase hex")

    def test_a_record_proposal_id_that_is_not_one_is_refused(self):
        for value in ("Proposal-1", 7):
            with self.subTest(value=value):
                self.assertRecordRefused(self.written(proposal_id=value),
                                         "applied/1/record.json: proposal_id is not a proposal id")

    def test_a_record_moment_that_is_not_one_is_refused(self):
        # strptime alone takes "2026-12-8T12:00:00Z"; the pattern does not.
        for value in ("2026-13-01T00:00:00Z", "2026-02-30T00:00:00Z", "2026-12-18 12:00:00",
                      "2026-12-8T12:00:00Z", 0):
            with self.subTest(value=value):
                self.assertRecordRefused(
                    self.written(applied_at=value),
                    "applied/1/record.json: applied_at is not a moment written as "
                    "YYYY-MM-DDTHH:MM:SSZ")

    def test_a_record_that_says_two_things_is_refused(self):
        text = self.written().decode("utf-8")
        doubled = text.replace('"schema_version": 0,', '"schema_version": 0, "schema_version": 0,')
        self.assertNotEqual(doubled, text)
        self.assertRecordRefused(doubled.encode("utf-8"),
                                 'applied/1/record.json: the key "schema_version" appears twice')

    def test_a_record_that_is_not_an_object_is_refused(self):
        self.assertRecordRefused(b"{", "applied/1/record.json: invalid JSON")
        self.assertRecordRefused(b"[]", "applied/1/record.json: the top level is an array, "
                                        "not an object")


class ApplyTest(_Case):
    """An apply writes what the preview showed, and keeps what an undo needs."""

    def test_an_apply_writes_what_the_preview_showed(self):
        shown = proposal_lib.preview(self.path, self.live, REGISTRY)
        laid, problems = proposal_lib.lay(self.path, self.live, IDS)
        self.assertEqual(problems, [])
        before = tree(self.folder)
        result = self.apply()

        self.assertEqual(result["status"], "applied")
        self.assertEqual({key: value for key, value in result.items()
                          if key not in ("status", "record")},
                         {key: value for key, value in shown.items() if key != "status"})
        written = apply_proposal._json_bytes(laid.result)
        self.assertEqual({line["item_id"]: line["quantity"]["count"]
                          for line in json.loads(written)["items"]},
                         {"line-1": 4, "line-2": 1})
        record = {"schema_version": 0, "proposal_id": "proposal-1", "proposal_sha256": self.sha,
                  "inventory_before_sha256": sha256(self.base),
                  "inventory_after_sha256": sha256(written), "applied_at": AT}
        self.assertEqual(result["record"], {"folder": "applied/1", **record})
        self.assertEqual(tree(self.folder), {
            **before,
            "inventory.json": written,
            "applied": None,
            "applied/1": None,
            "applied/1/proposal.json": self.path.read_bytes(),
            "applied/1/inventory.before.json": self.base,
            "applied/1/record.json": apply_proposal._json_bytes(record),
        })

    def test_the_same_proposal_twice_is_refused_the_second_time(self):
        self.assertEqual(self.apply()["status"], "applied")
        self.assertRefusedAsFound(self.apply, "make the proposal again")
        self.assertFalse((self.folder / "applied" / "2").exists())

    def test_text_beyond_ascii_is_written_as_utf8(self):
        self.sha = self.write_proposal(change(item(note="Grüße aus 東京")))
        self.assertEqual(self.apply()["status"], "applied")
        self.assertIn("Grüße aus 東京".encode("utf-8"), self.live.read_bytes())


class UndoTest(_Case):
    """An undo puts back the inventory as it was, and only when nothing has changed since."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.apply()["status"], "applied")
        self.after = self.live.read_bytes()
        self.kept = self.folder / "applied" / "1" / "inventory.before.json"

    def set_record(self, **changes) -> None:
        path = self.folder / "applied" / "1" / "record.json"
        path.write_bytes(apply_proposal._json_bytes({**json.loads(path.read_bytes()),
                                                     **changes}))

    def test_an_undo_is_shown_before_it_is_made(self):
        before = tree(self.folder)
        result = self.undo()
        self.assertEqual(tree(self.folder), before)
        self.assertEqual(result["status"], "undo")
        self.assertEqual(result["inventory"]["sha256"], sha256(self.after))
        self.assertEqual(result["inventory"]["restored_sha256"], sha256(self.base))
        self.assertEqual(apply_proposal.render(result).splitlines()[-1],
                         "  python scripts/apply_proposal.py undo --confirm " + sha256(self.after))

    def test_an_undo_puts_back_the_inventory_as_it_was(self):
        before = tree(self.folder)
        result = self.undo(sha256(self.after))
        self.assertEqual(result["status"], "undone")
        undone = {"schema_version": 0, "undone_at": AT,
                  "inventory_replaced_sha256": sha256(self.after),
                  "inventory_restored_sha256": sha256(self.base)}
        self.assertEqual(result["undone"], undone)
        self.assertEqual(tree(self.folder),
                         {**before, "inventory.json": self.base,
                          "applied/1/undone.json": apply_proposal._json_bytes(undone)})
        self.assertRefusedAsFound(self.undo, "nothing to undo: every proposal applied in this "
                                             "store has been undone")

    def test_nothing_applied_is_nothing_to_undo(self):
        self.folder = self.tmp / "new"
        store.init(self.folder)
        self.assertRefusedAsFound(self.undo, "nothing to undo: no proposal has been applied "
                                             "in this store")

    def test_the_confirmation_is_the_inventory_as_it_is_now(self):
        self.assertRefusedAsFound(lambda: self.undo("0" * 64),
                                  "inventory.json: the confirmation is not the SHA-256 of the "
                                  "inventory as it is now")
        result = self.assertRefusedAsFound(lambda: self.undo("abc"), CONFIRM_SHAPE)
        self.assertEqual(result["problems"], [CONFIRM_SHAPE])

    def test_the_hash_may_be_written_in_capitals(self):
        self.assertEqual(self.undo(sha256(self.after).upper())["status"], "undone")
        self.assertEqual(self.live.read_bytes(), self.base)

    def test_an_inventory_changed_since_the_apply_is_not_undone(self):
        self.live.write_bytes(self.other)
        self.assertUndoRefused("inventory.json: has changed since applied/1 was applied")

    def test_an_inventory_the_validator_now_refuses_is_not_undone(self):
        # Its bytes still match the record; the part a line names has left the registry.
        ids = {part for part in IDS if part != "electronic/bmp388"}
        expected = validate.read_inventory_hashed(self.live, ids)[1]
        self.assertTrue(expected)
        for confirm in (None, sha256(self.after)):
            with self.subTest(confirm=confirm):
                before = tree(self.folder)
                result = apply_proposal.undo(self.folder, ids, confirm, AT)
                self.assertEqual(result, proposal_lib.refused(expected))
                self.assertEqual(tree(self.folder), before)

    def test_an_undo_does_not_pass_a_folder_it_cannot_read(self):
        # applied/2 is undone and has lost its record; applied/1 below it is not undone.
        second_path = self.tmp / "second.json"
        second = self.write_proposal(remove("line-2"), path=second_path,
                                     proposal_id="proposal-2")
        self.assertEqual(self.apply(second, second_path)["status"], "applied")
        self.assertEqual(self.undo(self.live_sha())["status"], "undone")
        (self.folder / "applied" / "2" / "record.json").unlink()
        self.assertUndoRefused("applied/2: has no record.json")

    def test_a_kept_copy_that_is_not_the_one_kept_is_refused(self):
        self.kept.write_bytes(self.other)
        self.assertUndoRefused("applied/1/inventory.before.json: is not the inventory that "
                               "was kept")
        self.kept.unlink()
        self.assertUndoRefused("applied/1/inventory.before.json: cannot be opened "
                               "(FileNotFoundError)")

    def test_a_version_0_inventory_on_either_side_is_refused(self):
        version_0 = json.dumps({"schema_version": 0, "items": []}).encode("utf-8")
        self.kept.write_bytes(version_0)
        self.set_record(inventory_before_sha256=sha256(version_0))
        self.assertUndoRefused("applied/1/inventory.before.json: is a version 0 inventory",
                               "so applied/1 was not made by an apply")
        self.kept.write_bytes(self.base)
        self.set_record(inventory_before_sha256=sha256(self.base))
        self.live.write_bytes(version_0)
        self.set_record(inventory_after_sha256=sha256(version_0))
        self.assertUndoRefused("inventory.json: is a version 0 inventory",
                               "so applied/1 was not made by an apply")

    def test_a_file_in_the_way_is_left_as_it_is(self):
        (self.folder / apply_proposal.CANDIDATE).write_bytes(b"left by a run that stopped")
        self.assertRefusedAsFound(lambda: self.undo(sha256(self.after)),
                                  apply_proposal.IN_THE_WAY)

    def test_a_link_to_nothing_in_the_way_is_left_as_it_is(self):
        outside = self.tmp / "outside.json"
        self.link(outside, self.folder / apply_proposal.CANDIDATE, folder=False)
        self.assertRefusedAsFound(lambda: self.undo(sha256(self.after)),
                                  apply_proposal.IN_THE_WAY)
        self.assertFalse(os.path.lexists(outside))

    def test_a_mark_that_is_a_link_to_nothing_still_marks_the_apply(self):
        self.link(self.tmp / "outside.json", self.folder / "applied" / "1" / "undone.json",
                  folder=False)
        self.assertUndoRefused("nothing to undo: every proposal applied in this store "
                               "has been undone")

    def test_an_inventory_that_cannot_be_replaced_is_left_as_it_was(self):
        with mock.patch.object(os, "replace", side_effect=refused_by_the_test):
            self.assertRefusedAsFound(lambda: self.undo(sha256(self.after)),
                                      "inventory.json: cannot be replaced (PermissionError)")

    def test_an_inventory_changed_during_the_undo_is_refused(self):
        def change_live(path):
            if path.name == apply_proposal.CANDIDATE:
                self.live.write_bytes(self.other)

        expected = {**tree(self.folder), "inventory.json": self.other}
        with mock.patch.object(apply_proposal, "_Run", watched_run(after=change_live)):
            result = self.undo(sha256(self.after))
        self.assertRefused(result, "inventory.json: has changed since the undo was checked; "
                                   "show the undo again")
        self.assertEqual(tree(self.folder), expected)

    def test_a_kept_copy_changed_during_the_undo_is_refused(self):
        plan = apply_proposal._undo_plan

        def plan_then_change(*args):
            found = plan(*args)
            self.kept.write_bytes(self.base + b" ")
            return found

        expected = {**tree(self.folder), "applied/1/inventory.before.json": self.base + b" "}
        with mock.patch.object(apply_proposal, "_undo_plan", plan_then_change):
            result = self.undo(sha256(self.after))
        self.assertRefused(result, "applied/1/inventory.before.json: has changed since the "
                                   "undo was checked; show it again")
        self.assertEqual(tree(self.folder), expected)

    def test_a_candidate_that_reads_back_wrong_is_refused(self):
        with mock.patch.object(apply_proposal, "_Run", watched_run(before=spoil_the_candidate)):
            self.assertRefusedAsFound(
                lambda: self.undo(sha256(self.after)),
                "inventory.json.new: what was read back is not what was written")

    def test_an_undo_whose_mark_cannot_be_written_is_said_loudly(self):
        with mock.patch.object(apply_proposal, "open", failing_open("undone.json"), create=True), \
                self.assertRaises(store.StoreError) as caught:
            self.undo(sha256(self.after))
        message = str(caught.exception)
        self.assertIn("inventory.json was put back as it was before applied/1", message)
        # One problem, and nothing taken back: the run's candidate is the inventory now.
        self.assertIn("could not be written: applied/1/undone.json: cannot be made "
                      "(PermissionError). Until a person writes", message)
        self.assertEqual(self.live.read_bytes(), self.base)
        self.assertUndoRefused("inventory.json: has changed since applied/1 was applied")


class RecordFailureTest(_Case):
    """An inventory replaced without its record is said loudly, and stops every later run."""

    def test_a_record_that_cannot_be_written_is_said_loudly(self):
        laid, _ = proposal_lib.lay(self.path, self.live, IDS)
        with mock.patch.object(apply_proposal, "open", failing_open("record.json"), create=True), \
                self.assertRaises(store.StoreError) as caught:
            self.apply()
        message = str(caught.exception)
        self.assertIn("inventory.json was replaced", message)
        # One problem, and nothing taken back: what the run made is the only copy now.
        self.assertIn("could not be written: applied/1/record.json: cannot be made "
                      "(PermissionError). Nothing applies or undoes until", message)
        self.assertEqual(self.live.read_bytes(), apply_proposal._json_bytes(laid.result))
        self.assertEqual((self.folder / "applied" / "1" / "inventory.before.json").read_bytes(),
                         self.base)
        self.assertFalse((self.folder / "applied" / "1" / "record.json").exists())

        second_path = self.tmp / "second.json"
        second = self.write_proposal(remove("line-2"), path=second_path,
                                     proposal_id="proposal-2")
        self.assertRefusedAsFound(lambda: self.apply(second, second_path), NO_RECORD)
        self.assertRefusedAsFound(self.undo, NO_RECORD)

    def test_the_command_says_it_and_stops(self):
        with mock.patch.object(apply_proposal, "open", failing_open("record.json"), create=True):
            code, output = self.run_main("apply", self.path, "--confirm", self.sha)
        self.assertEqual(code, 2)
        self.assertIn("inventory.json was replaced", output)


class StackTest(_Case):
    """Applies stack, and undoes take them off newest first."""

    def test_undoes_go_back_one_apply_at_a_time(self):
        first = self.write_proposal(change(item(quantity={"count": 2,
                                                          "method": "counted-by-user"})))
        self.assertEqual(self.apply(first)["record"]["folder"], "applied/1")
        after_first = self.live.read_bytes()
        second_path = self.tmp / "second.json"
        second = self.write_proposal(remove("line-1"), remove("bag-1"), path=second_path,
                                     proposal_id="proposal-2")
        self.assertEqual(self.apply(second, second_path)["record"]["folder"], "applied/2")
        self.assertIsNone(json.loads(self.live.read_bytes())["items"])

        result = self.undo(self.live_sha())
        self.assertEqual((result["status"], result["record"]["folder"]), ("undone", "applied/2"))
        self.assertEqual(self.live.read_bytes(), after_first)
        result = self.undo(self.live_sha())
        self.assertEqual((result["status"], result["record"]["folder"]), ("undone", "applied/1"))
        self.assertEqual(self.live.read_bytes(), self.base)
        self.assertRefused(self.undo(), "every proposal applied in this store has been undone")

        # The first proposal fits the inventory again, and applies as a new folder.
        self.assertEqual(self.apply(first)["record"]["folder"], "applied/3")
        self.assertEqual(self.live.read_bytes(), after_first)

    def test_a_new_folder_goes_past_the_highest_number_present(self):
        # An older folder moved out of the store leaves a gap, and the next goes past it.
        self.assertEqual(self.apply()["record"]["folder"], "applied/1")
        second_path = self.tmp / "second.json"
        second = self.write_proposal(remove("line-2"), path=second_path,
                                     proposal_id="proposal-2")
        self.assertEqual(self.apply(second, second_path)["record"]["folder"], "applied/2")
        (self.folder / "applied" / "1").rename(self.tmp / "moved-out")
        third_path = self.tmp / "third.json"
        third = self.write_proposal(remove("line-1"), path=third_path,
                                    proposal_id="proposal-3")
        self.assertEqual(self.apply(third, third_path)["record"]["folder"], "applied/3")


class ExportTest(_Case):
    """What an apply keeps travels with the store, and an undo works after a restore."""

    def test_a_restored_store_can_still_be_undone(self):
        self.assertEqual(self.apply()["status"], "applied")
        confirm = self.live_sha()
        archive = self.tmp / "store.zip"
        store.export(self.folder, archive)
        restored = self.tmp / "restored"
        store.restore(archive, restored)
        self.assertEqual(tree(restored), tree(self.folder))
        self.folder = restored
        self.assertEqual(self.undo(confirm)["status"], "undone")


class CommandTest(_Case):
    """The command line: what it prints, and what it returns."""

    def test_apply_then_undo(self):
        code, output = self.run_main("apply", self.path, "--confirm", self.sha)
        self.assertEqual(code, 0, output)
        self.assertIn("Applied proposal proposal-1 to inventory.json in the store: 1 added, "
                      "1 changed, 1 removed.", output)
        self.assertIn("Kept in applied/1: the proposal as it was confirmed, the inventory as it "
                      "was, and the record.", output)

        code, output = self.run_main("undo", "--json")
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["status"], "undo")

        code, output = self.run_main("undo", "--confirm", "0" * 64)
        self.assertEqual(code, 1, output)
        self.assertIn("The inventory was not changed.", output)

        code, output = self.run_main("undo", "--confirm", self.live_sha())
        self.assertEqual(code, 0, output)
        self.assertIn(f"Undid applied/1: proposal proposal-1 (sha256 {self.sha}), applied {AT}.",
                      output)
        self.assertEqual(self.live.read_bytes(), self.base)

    def test_a_refusal_returns_1(self):
        code, output = self.run_main("apply", self.path, "--confirm", "abc")
        self.assertEqual(code, 1)
        self.assertIn(CONFIRM_SHAPE, output)

    def test_the_preview_prints_the_command_that_applies_it(self):
        text = proposal_lib.render(proposal_lib.preview(self.path, self.live, REGISTRY))
        self.assertEqual(text.splitlines()[-1],
                         "  python scripts/apply_proposal.py apply <proposal file> --confirm "
                         + self.sha)


class NewStoreTest(unittest.TestCase):
    """A store exactly as `store.py init` leaves it takes a proposal (ADR-0018).

    No other test applies a proposal to the inventory init made: the ones that
    apply write their own over it first.
    """

    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.tmp = Path(made.name).resolve()
        self.folder = self.tmp / "store"
        store.init(self.folder)
        self.live = self.folder / "inventory.json"
        self.new = self.live.read_bytes()

    def write_proposal(self, name: str, *changes) -> tuple:
        """A proposal over the inventory as it is now: its path and its SHA-256."""
        doc = proposal(*changes, inventory_sha256=sha256(self.live.read_bytes()))
        data = json.dumps(doc, indent=2).encode("utf-8")
        path = self.tmp / name
        path.write_bytes(data)
        return path, sha256(data)

    def test_a_proposal_is_previewed_applied_and_undone(self):
        path, sha = self.write_proposal("add.json", add())
        shown = proposal_lib.preview(path, self.live, REGISTRY)
        self.assertEqual(shown["status"], "preview", shown)
        self.assertEqual(proposal_lib.render(shown).splitlines()[-1],
                         "  python scripts/apply_proposal.py apply <proposal file> --confirm "
                         + sha)
        applied = apply_proposal.apply(self.folder, path, sha, IDS, AT)
        self.assertEqual(applied["status"], "applied", applied)
        self.assertEqual(json.loads(self.live.read_bytes())["items"], [item()])
        undone = apply_proposal.undo(self.folder, IDS, sha256(self.live.read_bytes()), AT)
        self.assertEqual(undone["status"], "undone", undone)
        self.assertEqual(self.live.read_bytes(), self.new)

    def test_taking_out_the_last_line_leaves_the_bytes_init_wrote(self):
        # An apply writes no lines as null, in the layout init writes.
        for name, made in (("add.json", add()), ("remove.json", remove())):
            path, sha = self.write_proposal(name, made)
            result = apply_proposal.apply(self.folder, path, sha, IDS, AT)
            self.assertEqual(result["status"], "applied", result)
        self.assertEqual(self.live.read_bytes(), self.new)


class WritesTest(_Case):
    """Everything an apply and an undo write, and every other change they make, is listed."""

    def sequence(self, folder: Path) -> list:
        """Apply, show the undo, make it, then an apply refused once its candidate is made."""
        live = folder / "inventory.json"
        results = [apply_proposal.apply(folder, self.path, self.sha, IDS, AT),
                   apply_proposal.undo(folder, IDS, None, AT)]
        results.append(apply_proposal.undo(folder, IDS, sha256(live.read_bytes()), AT))
        watching, WATCH["on"] = WATCH["on"], False
        (folder / "applied" / "stray.txt").write_bytes(b"left here by a person")
        WATCH["on"] = watching
        results.append(apply_proposal.apply(folder, self.path, self.sha, IDS, AT))
        return [result["status"] for result in results]

    def test_only_the_files_it_names_are_written_and_only_in_the_store(self):
        # A first pass in another store, so that nothing imported on first use
        # (and the cache file an import may write) is counted below.
        warm = self.tmp / "warm"
        store.init(warm)
        (warm / "inventory.json").write_bytes(self.base)
        self.assertEqual(self.sequence(warm), ["applied", "undo", "undone", "refused"])

        WATCH["seen"].clear()
        WATCH["on"] = True
        try:
            statuses = self.sequence(self.folder)
        finally:
            WATCH["on"] = False
        seen = list(WATCH["seen"])
        WATCH["seen"].clear()
        self.assertEqual(statuses, ["applied", "undo", "undone", "refused"])

        def place(value) -> Path:
            return Path(os.fsdecode(os.fspath(value)))

        written = [place(args[0]) for name, args in seen
                   if name == "open" and not isinstance(args[0], int)
                   and isinstance(args[2], int) and args[2] & OPENS_TO_WRITE]
        self.assertTrue(all(path.is_relative_to(self.folder) for path in written), written)
        self.assertEqual([path.relative_to(self.folder).as_posix() for path in written],
                         ["inventory.json.new", "applied/1/proposal.json",
                          "applied/1/inventory.before.json", "applied/1/record.json",
                          "inventory.json.new", "applied/1/undone.json",
                          "inventory.json.new"])
        changed = [(name, args) for name, args in seen if name.startswith(CHANGES_SOMETHING)]
        self.assertEqual([name for name, _ in changed],
                         ["os.mkdir", "os.mkdir", "os.rename", "os.rename", "os.remove"])
        for name, args in changed:
            paths = args[:2] if name == "os.rename" else args[:1]
            for path in paths:
                self.assertTrue(place(path).is_relative_to(self.folder), (name, path))


if __name__ == "__main__":
    unittest.main()
