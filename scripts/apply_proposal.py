#!/usr/bin/env python3
"""apply_proposal: write a confirmed inventory proposal into the store, or undo one.

    python scripts/apply_proposal.py apply <proposal.json> --confirm <sha256> [--parts DIR] [--json]
    python scripts/apply_proposal.py undo [--confirm <sha256>] [--parts DIR] [--json]

`apply` writes the inventory a proposal makes over the inventory in the store
OBC_STORE names (ADR-0017). It writes only when `--confirm` is the SHA-256 of
the proposal file, which `scripts/proposal.py` prints at the end of its
preview, so what is confirmed is the very file that was read. A proposal is
applied whole. To leave one change out, the proposal is made again and
previewed again, and the new file has a new hash.

Before anything is written, the preview's check is made again by the same code
(`proposal.lay`) and the inventory is read again: a proposal made against
another inventory, or an inventory that changed after the check, is refused.
The new inventory is written beside the old one as `inventory.json.new`, read
back and checked, and then moved over it, so the file is at every moment the
old inventory or the new one. That file is the lock as well: while it is
there, no other apply or undo starts.

Each apply keeps, in a new numbered folder under `applied/`, the proposal file
as it was confirmed, the inventory as it was, and last `record.json`, which
names both by their hashes. A folder without its record belongs to an apply
that did not finish, and nothing applies or undoes until a person has looked
at it.

`undo` puts back the inventory as it was before the latest apply that has not
been undone. Without `--confirm` it shows what it would do and writes nothing.
With `--confirm`, the SHA-256 of the inventory as it is now, it writes the kept
copy back by the same route and marks the folder with `undone.json`. An undo
is refused when the inventory has changed since that apply, so it never
throws away a change made after it.

Nothing here writes the example inventory shipped with OpenBuildCore, a file
named by OBC_INVENTORY, or a version 0 inventory, and nothing turns a version 0
inventory into a version 1 one.

The exit code is 0 when a proposal was applied, an undo was made or an undo
was shown; 1 when it was refused, which changes nothing; 2 when no store is
named, or when the inventory was replaced and its record could not be written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import advisor  # noqa: E402
import proposal  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402

INVENTORY = store.STORE_FILE["inventory"]
CANDIDATE = INVENTORY + ".new"
APPLIED = "applied"
KEPT_PROPOSAL = "proposal.json"
KEPT_INVENTORY = "inventory.before.json"
RECORD = "record.json"
UNDONE = "undone.json"

RECORD_VERSIONS = (0,)
RECORD_KEYS = ("schema_version", "proposal_id", "proposal_sha256",
               "inventory_before_sha256", "inventory_after_sha256", "applied_at")
RECORD_HASHES = ("proposal_sha256", "inventory_before_sha256", "inventory_after_sha256")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# A confirmation is typed or pasted, so either case of hex is taken.
CONFIRM_RE = re.compile(r"[0-9A-Fa-f]{64}")
# 1, 2, 3...: no sign and no leading zero, so one number has one name.
FOLDER_RE = re.compile(r"[1-9][0-9]*")

IN_THE_WAY = (f"{CANDIDATE}: is in the way. An apply or an undo that stopped before it "
              "finished left it, or one is running now. If none is running, look at it and "
              "remove it.")


def store_folder(env=None) -> Path:
    """The folder of the store OBC_STORE names: the one place this writes.

    Raises store.StoreError when no store is named. The example inventory and
    a file OBC_INVENTORY names are read by other tools and written by none.
    """
    source = store.resolve("inventory", None, env)
    if source.origin == "variable":
        raise store.StoreError(
            f"{store.FILE_ENV['inventory']} names one inventory file, not a store, and a "
            f"proposal is applied only to the inventory in a store: set {store.STORE_ENV} to "
            f"the store's folder and unset {store.FILE_ENV['inventory']}.")
    if source.origin != "store" or source.example:
        raise store.StoreError(
            f"no store named: set {store.STORE_ENV} to the store's folder. The example "
            "inventory shipped with OpenBuildCore is never written.")
    return source.path.parent


def now() -> str:
    """This moment in UTC, to the second, as a record writes it."""
    return datetime.now(timezone.utc).strftime(TIME_FORMAT)


def _json_bytes(doc: dict) -> bytes:
    """A document as the store writes its files: two-space JSON in UTF-8, one newline at the end."""
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _confirm_problem(confirm: str) -> str | None:
    """Why `confirm` cannot be a confirmation, or None. The value is not repeated back."""
    if CONFIRM_RE.fullmatch(confirm):
        return None
    return ("the confirmation is not a SHA-256, which is 64 hexadecimal digits as the "
            "preview prints them")


def _is_instant(value) -> bool:
    """Whether `value` is a moment written as a record writes one."""
    if not (isinstance(value, str) and validate.INVENTORY_V1_RE["instant"].fullmatch(value)):
        return False
    try:
        datetime.strptime(value, TIME_FORMAT)
    except ValueError:
        return False
    return True


def _bytes_hashed(path: Path, name: str, sha256: str, changed: str) -> tuple:
    """A file's bytes, read again, when they still hash to `sha256`: (bytes, problem).

    `changed` says what it means when they do not.
    """
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, f"{name}: cannot be read ({type(exc).__name__})"
    if hashlib.sha256(data).hexdigest() != sha256:
        return None, f"{name}: {changed}"
    return data, None


class _Run:
    """The files and folders one apply or undo has made, so that a refusal takes them away."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.made = []

    def name(self, path: Path) -> str:
        return path.relative_to(self.folder).as_posix()

    def write(self, path: Path, data: bytes, taken: str | None = None) -> list:
        """Write a file that is not there yet. Returns the problems, or none.

        Mode "x" does not open a file that is already there, so nothing is
        ever written over, and `taken` says what it means when one is. The
        name is looked for first, and a link counts as there even when it
        points at nothing: on Windows mode "x" follows such a link and makes
        the file it points at, which can be outside the store. Mode "x" then
        stops one that appears between the look and the open.
        """
        there = [taken or f"{self.name(path)}: is there already, and is not written over"]
        if os.path.lexists(path):
            return there
        try:
            handle = open(path, "xb")
        except FileExistsError:
            return there
        except OSError as exc:
            return [f"{self.name(path)}: cannot be made ({type(exc).__name__})"]
        self.made.append((path, False))
        try:
            with handle:
                handle.write(data)
        except OSError as exc:
            return [f"{self.name(path)}: cannot be written ({type(exc).__name__})"]
        return []

    def make_folder(self, path: Path) -> list:
        """Make a folder that is not there yet. Returns the problems, or none."""
        try:
            path.mkdir()
        except OSError as exc:
            return [f"{self.name(path)}: cannot be made ({type(exc).__name__})"]
        self.made.append((path, True))
        return []

    def keep(self) -> None:
        """What this run made stays: the inventory has been replaced."""
        self.made = []

    def take_back(self) -> list:
        """Remove what this run made, last made first. Returns what could not be removed."""
        left = []
        for path, folder in reversed(self.made):
            try:
                if folder:
                    path.rmdir()
                else:
                    path.unlink()
            except OSError as exc:
                left.append(f"{self.name(path)}: was made by this run and cannot be removed "
                            f"({type(exc).__name__}); remove it by hand")
        self.made = []
        return left

    def refused(self, problems: list) -> dict:
        """A refusal, once what this run made is gone again.

        What could not be removed is listed first, so a long list of problems
        cannot push it out of sight.
        """
        return proposal.refused(self.take_back() + problems)


def _applied(folder: Path) -> tuple:
    """The numbers of the folders under applied/, lowest first: (numbers, problems).

    Anything else there is refused rather than passed over. A name this code
    did not write means a person or another program has been in the folder,
    and which apply was the latest is then not a thing to guess.
    """
    applied = folder / APPLIED
    if not os.path.lexists(applied):
        return [], []
    if store._is_link(str(applied)) or not applied.is_dir():
        return [], [f"{APPLIED}: is not a folder (it is a file or a link); look at it and move "
                    "it out of the store"]
    try:
        names = sorted(os.listdir(applied))
    except OSError as exc:
        return [], [f"{APPLIED}: cannot be listed ({type(exc).__name__})"]
    numbers, problems = [], []
    for name in names:
        path = applied / name
        if FOLDER_RE.fullmatch(name) and not store._is_link(str(path)) and path.is_dir():
            numbers.append(int(name))
        else:
            problems.append(f"{APPLIED}: holds {validate._shown(name)}, which is not a numbered "
                            f"folder an apply made; look at it and move it out of {APPLIED}")
    return sorted(numbers), problems


def _read_record(folder: Path, number: int) -> tuple:
    """The record of one apply, read and checked: (record, problems)."""
    where = f"{APPLIED}/{number}"
    path = folder / APPLIED / str(number) / RECORD
    if not path.is_file():
        return None, [
            f"{where}: has no {RECORD}. An apply that stopped before it finished left it, or "
            "one is running now. It may hold the only copy of the inventory as it was, and "
            f"{INVENTORY} may already have been replaced. If nothing is running, look at it, "
            f"then move it out of {APPLIED}; nothing applies or undoes until then."]
    doc, problems, _ = validate._read_object(path)
    if doc is None:
        return None, [f"{where}/{problem}" for problem in problems]
    wrong = []
    if sorted(doc) != sorted(RECORD_KEYS):
        wrong.append("does not hold exactly the keys " + ", ".join(RECORD_KEYS))
    else:
        version = doc["schema_version"]
        if type(version) is not int or version not in RECORD_VERSIONS:
            wrong.append(f"schema_version {validate._shown(version)} is not a version this "
                         f"code reads ({', '.join(map(str, RECORD_VERSIONS))})")
        for key in RECORD_HASHES:
            if not (isinstance(doc[key], str)
                    and validate.INVENTORY_V1_RE["sha256"].fullmatch(doc[key])):
                wrong.append(f"{key} is not a SHA-256 in lowercase hex")
        if not (isinstance(doc["proposal_id"], str)
                and validate.INVENTORY_V1_RE["id"].fullmatch(doc["proposal_id"])):
            wrong.append("proposal_id is not a proposal id")
        if not _is_instant(doc["applied_at"]):
            wrong.append("applied_at is not a moment written as YYYY-MM-DDTHH:MM:SSZ")
    if wrong:
        return None, [f"{where}/{RECORD}: {text}" for text in wrong]
    return doc, []


def apply(folder: Path, proposal_path: Path, confirm: str, ids: set, at: str) -> dict:
    """Write the inventory the proposal at `proposal_path` makes over the store's.

    `confirm` is the SHA-256 of the proposal file, as its preview printed it,
    and `at` the moment the record gives. The answer's `status` is `applied`
    or `refused`, and a refusal leaves the store as it found it. Raises
    store.StoreError only when the inventory has been replaced and its record
    could not be written.
    """
    problem = _confirm_problem(confirm)
    if problem:
        return proposal.refused([problem])
    live = folder / INVENTORY
    laid, problems = proposal.lay(proposal_path, live, ids)
    if laid is None:
        return proposal.refused(problems)
    if confirm.lower() != laid.proposal_sha256:
        # The hash it should have been is not shown. A confirmation is copied
        # from the preview, which shows what it confirms, and never from here.
        return proposal.refused([
            f"{proposal_path.name}: the confirmation is not this file's SHA-256. The file is "
            "not the one that was previewed, or the hash was copied wrongly; preview it again "
            "and confirm the hash it prints."])
    stale = "has changed since the proposal was checked against it; preview the proposal again"
    before, problem = _bytes_hashed(live, INVENTORY, laid.inventory_sha256, stale)
    if problem:
        return proposal.refused([problem])
    # `lay` had the validator accept this document, and it refuses any text
    # UTF-8 cannot hold, such as half of a surrogate pair, so this encodes.
    data = _json_bytes(laid.result)
    after = hashlib.sha256(data).hexdigest()

    # The candidate is made first: it is the lock, so from here no other run
    # is between this point and the replace, and the folders below are as
    # this run sees them.
    run = _Run(folder)
    candidate = folder / CANDIDATE
    problems = run.write(candidate, data, IN_THE_WAY)
    if problems:
        return run.refused(problems)
    numbers, problems = _applied(folder)
    if not problems and numbers:
        problems = _read_record(folder, numbers[-1])[1]
    if problems:
        return run.refused(problems)
    _, problems, digest = validate.read_inventory_hashed(candidate, ids)
    if problems or digest != after:
        return run.refused(problems or [f"{CANDIDATE}: what was read back is not what was "
                                        "written"])

    number = numbers[-1] + 1 if numbers else 1
    kept = folder / APPLIED / str(number)
    problems = [] if (folder / APPLIED).is_dir() else run.make_folder(folder / APPLIED)
    problems = problems or run.make_folder(kept)
    if problems:
        return run.refused(problems)
    confirmed, problem = _bytes_hashed(proposal_path, proposal_path.name, laid.proposal_sha256,
                                       "has changed since it was checked; preview it again")
    if problem:
        return run.refused([problem])
    problems = (run.write(kept / KEPT_PROPOSAL, confirmed)
                or run.write(kept / KEPT_INVENTORY, before))
    if problems:
        return run.refused(problems)
    _, problem = _bytes_hashed(live, INVENTORY, laid.inventory_sha256, stale)
    if problem:
        return run.refused([problem])
    try:
        os.replace(candidate, live)
    except OSError as exc:
        return run.refused([f"{INVENTORY}: cannot be replaced ({type(exc).__name__})"])
    run.keep()

    record = {"schema_version": 0, "proposal_id": laid.proposal["proposal_id"],
              "proposal_sha256": laid.proposal_sha256,
              "inventory_before_sha256": laid.inventory_sha256,
              "inventory_after_sha256": after, "applied_at": at}
    problems = run.write(kept / RECORD, _json_bytes(record))
    if problems:
        where = f"{APPLIED}/{number}"
        raise store.StoreError(
            f"{INVENTORY} was replaced: it is now the inventory proposal "
            f"{laid.proposal['proposal_id']} makes (sha256 {after}), and the inventory as it "
            f"was is kept in {where}/{KEPT_INVENTORY}. But the record of the apply could not "
            "be written: " + "; ".join(problems + run.take_back()) + ". Nothing applies or "
            f"undoes until a person writes {where}/{RECORD} or moves {where} out of {APPLIED}.")
    return {**proposal.preview_of(laid, INVENTORY), "status": "applied",
            "record": {"folder": f"{APPLIED}/{number}", **record}}


def _undo_plan(folder: Path, ids: set) -> tuple:
    """What an undo would put back, read and checked: (plan, problems)."""
    numbers, problems = _applied(folder)
    if problems:
        return None, problems
    if not numbers:
        return None, ["nothing to undo: no proposal has been applied in this store"]
    # The latest folder is checked even when it has been undone: a folder
    # without its record is an apply that may not have finished.
    problems = _read_record(folder, numbers[-1])[1]
    if problems:
        return None, problems
    open_numbers = [number for number in numbers
                    if not os.path.lexists(folder / APPLIED / str(number) / UNDONE)]
    if not open_numbers:
        return None, ["nothing to undo: every proposal applied in this store has been undone"]
    number = open_numbers[-1]
    where = f"{APPLIED}/{number}"
    record, problems = _read_record(folder, number)
    if record is None:
        return None, problems

    current, problems, current_sha256 = validate.read_inventory_hashed(folder / INVENTORY, ids)
    if current is None or problems:
        return None, problems
    if current_sha256 != record["inventory_after_sha256"]:
        return None, [f"{INVENTORY}: has changed since {where} was applied. An undo puts back "
                      "the inventory as it was before that apply and would throw away every "
                      "change made since, so it is refused."]
    kept_path = folder / APPLIED / str(number) / KEPT_INVENTORY
    before, problems, before_sha256 = validate.read_inventory_hashed(kept_path, ids)
    if before is None or problems:
        return None, [f"{where}/{problem}" for problem in problems]
    if before_sha256 != record["inventory_before_sha256"]:
        return None, [f"{where}/{KEPT_INVENTORY}: is not the inventory that was kept; its "
                      f"SHA-256 is not the one {RECORD} gives"]
    # An apply reads and writes only version 1 inventories, so a version 0 one
    # on either side means the folder is not one an apply made.
    for name, doc in ((INVENTORY, current), (f"{where}/{KEPT_INVENTORY}", before)):
        if doc["schema_version"] != 1:
            return None, [f"{name}: is a version 0 inventory, and an apply reads and writes "
                          f"only version 1 ones, so {where} was not made by an apply"]

    held_after = advisor.held_in_v1(before)
    shown = {
        "record": {"folder": where, **record},
        "inventory": {"file": INVENTORY, "sha256": current_sha256,
                      "restored_sha256": before_sha256,
                      "lines_now": len(current["items"] or []),
                      "lines_after": len(before["items"] or [])},
        "holdings_changed": proposal.holdings_changed(advisor.held_in_v1(current), held_after),
        "held_after": held_after,
    }
    return {"record": record, "kept": folder / APPLIED / str(number), "shown": shown}, []


def undo(folder: Path, ids: set, confirm: str | None, at: str) -> dict:
    """Put back the inventory as it was before the latest apply not yet undone.

    Without `confirm`, the answer shows what would be put back (`status`
    `undo`) and nothing is written. With it, `confirm` must be the SHA-256 of
    the inventory as it is now, `at` is the moment `undone.json` gives, and
    the answer's `status` is `undone`. A refusal leaves the store as it found
    it. Raises store.StoreError only when the inventory has been put back and
    `undone.json` could not be written.
    """
    if confirm is not None:
        problem = _confirm_problem(confirm)
        if problem:
            return proposal.refused([problem])
    plan, problems = _undo_plan(folder, ids)
    if plan is None:
        return proposal.refused(problems)
    if confirm is None:
        return {"status": "undo", **plan["shown"]}
    record, kept = plan["record"], plan["kept"]
    where = plan["shown"]["record"]["folder"]
    if confirm.lower() != record["inventory_after_sha256"]:
        return proposal.refused([
            f"{INVENTORY}: the confirmation is not the SHA-256 of the inventory as it is now. "
            "Show the undo again and confirm the hash it prints."])
    restored, problem = _bytes_hashed(kept / KEPT_INVENTORY, f"{where}/{KEPT_INVENTORY}",
                                      record["inventory_before_sha256"],
                                      "has changed since the undo was checked; show it again")
    if problem:
        return proposal.refused([problem])

    run = _Run(folder)
    candidate, live = folder / CANDIDATE, folder / INVENTORY
    problems = run.write(candidate, restored, IN_THE_WAY)
    if problems:
        return run.refused(problems)
    _, problem = _bytes_hashed(candidate, CANDIDATE, record["inventory_before_sha256"],
                               "what was read back is not what was written")
    if problem:
        return run.refused([problem])
    _, problem = _bytes_hashed(live, INVENTORY, record["inventory_after_sha256"],
                               "has changed since the undo was checked; show the undo again")
    if problem:
        return run.refused([problem])
    try:
        os.replace(candidate, live)
    except OSError as exc:
        return run.refused([f"{INVENTORY}: cannot be replaced ({type(exc).__name__})"])
    run.keep()

    undone = {"schema_version": 0, "undone_at": at,
              "inventory_replaced_sha256": record["inventory_after_sha256"],
              "inventory_restored_sha256": record["inventory_before_sha256"]}
    problems = run.write(kept / UNDONE, _json_bytes(undone))
    if problems:
        raise store.StoreError(
            f"{INVENTORY} was put back as it was before {where} (sha256 "
            f"{record['inventory_before_sha256']}), but {where}/{UNDONE} could not be "
            "written: " + "; ".join(problems + run.take_back()) + ". Until a person writes "
            f"it, an undo takes {where} for one not yet undone, and refuses it because "
            f"{INVENTORY} no longer matches its record.")
    return {"status": "undone", **plan["shown"], "undone": undone}


def render(result: dict) -> str:
    status = result["status"]
    if status == "refused":
        return proposal.refusal_text(result, f"Refused: {result['problem_count']} problem(s). "
                                             "The inventory was not changed.")
    record, inventory = result["record"], result["inventory"]
    if status == "applied":
        count = proposal.op_counts(result)
        out = [f"Applied proposal {record['proposal_id']} to {inventory['file']} in the store: "
               f"{count['add']} added, {count['change']} changed, {count['remove']} removed.",
               f"{inventory['lines_before']} line(s) before, {inventory['lines_after']} now."]
        out.extend(proposal.holdings_text(result["holdings_changed"]))
        out.extend([f"\nThe inventory before: sha256 {record['inventory_before_sha256']}",
                    f"The inventory now:    sha256 {record['inventory_after_sha256']}",
                    f"Kept in {record['folder']}: the proposal as it was confirmed, the inventory "
                    "as it was, and the record.",
                    "To see what an undo would put back: python scripts/apply_proposal.py undo"])
        return "\n".join(out)

    about = (f"{record['folder']}: proposal {record['proposal_id']} (sha256 "
             f"{record['proposal_sha256']}), applied {record['applied_at']}")
    if status == "undo":
        out = [f"Undo of {about}.",
               f"It puts back {inventory['file']} as it was before that apply: "
               f"{inventory['lines_now']} line(s) now, {inventory['lines_after']} after."]
        out.extend(proposal.holdings_text(result["holdings_changed"]))
        out.append("\nThis shows an undo. Nothing was written. To make it, confirm it by the "
                   "SHA-256 of the inventory as it is now:")
        out.append(f"  python scripts/apply_proposal.py undo --confirm {inventory['sha256']}")
        return "\n".join(out)

    out = [f"Undid {about}.",
           f"{inventory['file']} is as it was before that apply: {inventory['lines_now']} "
           f"line(s) before the undo, {inventory['lines_after']} now."]
    out.extend(proposal.holdings_text(result["holdings_changed"]))
    out.extend([f"\nThe inventory before the undo: sha256 {inventory['sha256']}",
                f"The inventory now:             sha256 {inventory['restored_sha256']}",
                f"{record['folder']} is marked undone."])
    return "\n".join(out)


def main(argv: list | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--parts", type=Path, default=advisor.DEFAULT_PARTS)
    common.add_argument("--json", action="store_true", help="the answer as data")
    parser = argparse.ArgumentParser(
        description="Apply a confirmed inventory proposal to the inventory in the store, or "
                    "undo the latest one applied (ADR-0017).")
    commands = parser.add_subparsers(dest="command", required=True)
    put = commands.add_parser("apply", parents=[common],
                              help="write what a proposal makes over the store's inventory")
    put.add_argument("proposal", type=Path, help="the proposal file")
    put.add_argument("--confirm", required=True,
                     help="the SHA-256 of the proposal file, as its preview printed it")
    back = commands.add_parser(
        "undo", parents=[common],
        help="put back the inventory as it was before the latest apply not yet undone")
    back.add_argument("--confirm", default=None,
                      help="the SHA-256 of the inventory as it is now, as the shown undo "
                           "printed it; left out, the undo is shown and nothing is written")
    args = parser.parse_args(argv)

    try:
        folder = store_folder()
        ids = set(advisor.load_registry(args.parts))
        if args.command == "apply":
            result = apply(folder, args.proposal, args.confirm, ids, now())
        else:
            result = undo(folder, ids, args.confirm, now())
    except store.StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        # A note may be in any script, and a console may not have the letters.
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")
        print(render(result))
    return 1 if result["status"] == "refused" else 0


if __name__ == "__main__":
    sys.exit(main())
