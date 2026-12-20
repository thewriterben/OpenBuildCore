#!/usr/bin/env python3
"""swap-part: a manifest with one bom line's part replaced by one of its alternates.

    python scripts/swap_part.py <project-id> REF ALTERNATE [--parts DIR]
    python scripts/swap_part.py --manifest FILE REF ALTERNATE [--parts DIR]

The swapped manifest is printed as JSON (ADR-0025). Nothing is written: to keep
it, redirect the output to a file. The line named by REF takes the alternate as
its part, and its old part takes the alternate's place among its alternates,
so swapping back undoes it. The line's distributor hints are dropped, since
they were for the old part. Its count moves in `requires` from the old part to
the alternate. Each wire end on REF moves to the alternate's pin that shares a
function with it (ADR-0024). A moved pin whose voltage range on the
alternate does not hold its range on the old part is noted on stderr, with
the range to check the supply against (ADR-0032); it refuses nothing.

The swap is refused, with every reason listed and nothing printed, when the
manifest does not pass the validator, REF or the alternate is not on the
bom, any wired pin of REF does not map to exactly one pin of the alternate,
or the swapped manifest does not pass the validator.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plan_build  # noqa: E402
import validate  # noqa: E402


class SwapRefused(Exception):
    """The swap was refused; reasons lists why, one line each."""

    def __init__(self, reasons: list):
        super().__init__("\n".join(reasons))
        self.reasons = reasons


def swap(project: dict, ref: str, alternate: str, functions: dict) -> dict:
    """The manifest with bom line ref's part replaced by alternate; project is not changed.

    project is a version 1 manifest the validator has accepted, and functions
    is what validate.load_pin_functions gives. Raises SwapRefused when ref or
    alternate is not on the bom, or a wired pin of ref does not map.
    """
    name = str(project.get("id"))
    if project.get("schema_version") != 1:
        raise SwapRefused([f"{name}: is not a version 1 manifest, and only version 1 has "
                           "a bom to swap a part on"])
    lines = [line for line in validate._as_list(project.get("bom")) if isinstance(line, dict)]
    line = next((line for line in lines if line.get("ref") == ref), None)
    if line is None:
        raise SwapRefused([f"{name}: no bom line has the ref {validate._shown(ref)}; its "
                           f"refs are {validate._listed(entry.get('ref') for entry in lines)}"])
    alternates = validate._as_list(line.get("alternates"))
    if not alternates:
        raise SwapRefused([f"{name}: {ref} ({line.get('part_id')}) lists no alternates"])
    if alternate not in alternates:
        raise SwapRefused([f"{name}: {validate._shown(alternate)} is not an alternate of "
                           f"{ref}; its alternates are {validate._listed(alternates)}"])

    rows = [row for row in validate.alternate_pin_map(project, functions)
            if row["ref"] == ref and row["alternate"] == alternate]
    by_hand = [validate.alternate_line(name, row) for row in rows if row["outcome"] != "mapped"]
    if by_hand:
        raise SwapRefused([f"{name}: {ref} is not swapped for {alternate}: each wired pin "
                           "must map to one pin of it, and these do not", *by_hand])
    moved = {f"{ref}.{row['pin']}": f"{ref}.{row['to']}" for row in rows}

    swapped = copy.deepcopy(project)
    old = line["part_id"]
    for entry in swapped["bom"]:
        if isinstance(entry, dict) and entry.get("ref") == ref:
            entry["part_id"] = alternate
            at = entry["alternates"].index(alternate)
            entry["alternates"][at] = old
            entry["distributor_hints"] = None
    for wire in validate._as_list(swapped.get("wiring")):
        if isinstance(wire, dict):
            for side in ("from", "to"):
                if wire.get(side) in moved:
                    wire[side] = moved[wire[side]]
    if line.get("optional") is False and isinstance(swapped.get("requires"), list):
        # The alternate's own lines elsewhere on the bom, which a requirement by
        # capability may have counted until now: a requirement made for the
        # alternate must hold them too. lines is the bom before the swap, where
        # the swapped line still names the old part.
        others = sum(entry["qty"] for entry in lines
                     if entry.get("part_id") == alternate and entry.get("optional") is False)
        swapped["requires"] = _move_count(swapped["requires"], old, alternate, line["qty"],
                                          others)
    return swapped


def _names(requirement, part: str) -> bool:
    return isinstance(requirement, dict) and requirement.get("part_id") == part


def _move_count(requires: list, old: str, new: str, qty: int, others: int = 0) -> list:
    """requires with qty taken from the old part's requirements and given to the new part's.

    The count of a part's requirements equals its lines that are not optional
    (ADR-0022), so a line that changes part moves its count with it. It is
    taken from the old part's requirements in order, a requirement without
    qty counting 1. The first one emptied is renamed to the new part, unless
    the new part already has a requirement, which then takes the count.
    others is the new part's count on its other lines that are not optional:
    with no requirement of its own, a requirement made for it holds those too.
    """
    taken, left, emptied = [], qty, None
    for requirement in requires:
        if _names(requirement, old) and left:
            held = requirement.get("qty", 1)
            used = min(held, left)
            left -= used
            if used == held:
                if emptied is None:
                    emptied = (len(taken), requirement)
                taken.append(None)
                continue
            requirement = dict(requirement, qty=held - used)
        taken.append(requirement)
    joined = next((i for i, req in enumerate(taken) if _names(req, new)), None)
    if joined is not None:
        taken[joined] = dict(taken[joined], qty=taken[joined].get("qty", 1) + qty)
    elif emptied is not None:
        at, requirement = emptied
        taken[at] = dict(requirement, part_id=new, qty=qty + others)
    elif left < qty:
        last = max(i for i, req in enumerate(taken) if _names(req, old))
        taken.insert(last + 1, {"part_id": new, "qty": qty + others})
    return [requirement for requirement in taken if requirement is not None]


def swap_text(path: Path, text: str, ref: str, alternate: str, parts_dir: Path) -> str:
    """The swapped manifest as JSON text, both it and text checked by the validator.

    text is checked under path's name, as if it were that file's contents;
    nothing is read from path or written to it. Raises SwapRefused.
    """
    provides = validate.load_provides(parts_dir)
    ids, capabilities = set(provides), set().union(*provides.values())
    pins = validate.load_pins(parts_dir)

    def check(candidate: str) -> list:
        return validate.check_project(path, ids, capabilities, provides, pins, text=candidate)

    errors = check(text)
    if errors:
        raise SwapRefused([f"{path.name} does not pass the validator, so it is not swapped",
                           *errors])
    swapped = swap(json.loads(text), ref, alternate, validate.load_pin_functions(parts_dir))
    # ASCII, as the validator's messages are: a printed manifest cannot carry
    # the invisible or reordering characters a hostile file might hold.
    out = json.dumps(swapped, indent=2) + "\n"
    errors = check(out)
    if errors:
        raise SwapRefused(["the swapped manifest does not pass the validator, so it is not "
                           "printed", *errors])
    return out


def narrower_notes(project: dict, ref: str, alternate: str, parts_dir: Path) -> list:
    """One note for each wired pin of ref whose range on alternate is narrower (ADR-0032).

    project is the manifest before the swap. Rows are as
    validate.alternate_pin_map gives them, so this is called after a swap
    has succeeded, when each is mapped.
    """
    functions = validate.load_pin_functions(parts_dir)
    domains = validate.load_pin_domains(parts_dir)
    notes = []
    for row in validate.alternate_pin_map(project, functions):
        if row["ref"] == ref and row["alternate"] == alternate:
            row = {**row, **validate.swap_voltage(row, domains)}
            if row["voltage"] == "narrower":
                notes.append(f"note: {ref}.{validate.voltage_line(row)}")
    return notes


def swap_file(path: Path, ref: str, alternate: str, parts_dir: Path) -> str:
    """swap_text on a manifest file's contents."""
    return swap_text(path, Path(path).read_text(encoding="utf-8"), ref, alternate, parts_dir)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="A manifest with one bom line's part replaced by one of its alternates, "
                    "printed. Nothing is written.")
    parser.add_argument("project", nargs="?", default=None,
                        help="the id of a project in this repository's catalogue")
    parser.add_argument("ref", help="the bom line to swap, by its ref, such as U2")
    parser.add_argument("alternate", help="the part id of one of that line's alternates")
    parser.add_argument("--manifest", type=Path, default=None,
                        help="a manifest file from anywhere else, in place of an id")
    parser.add_argument("--parts", type=Path, default=validate.ROOT.parent / "OpenPartsCore")
    args = parser.parse_args()

    if (args.project is None) == (args.manifest is None):
        print("give a project id or --manifest FILE, one of the two", file=sys.stderr)
        return 2
    try:
        path = args.manifest or plan_build.catalogue_manifest(args.project)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        original = Path(path).read_text(encoding="utf-8")
        text = swap_text(path, original, args.ref, args.alternate, args.parts)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"cannot read {path}: {exc}", file=sys.stderr)
        return 2
    except SwapRefused as refused:
        for reason in refused.reasons:
            print(reason, file=sys.stderr)
        return 1
    for note in narrower_notes(json.loads(original), args.ref, args.alternate, args.parts):
        print(note, file=sys.stderr)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
