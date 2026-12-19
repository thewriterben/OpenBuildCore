#!/usr/bin/env python3
"""make_proposal: an inventory proposal from lines a person types.

    python scripts/make_proposal.py <lines.txt> --made-at <time> --made-by <name> --out <file>
        [--note TEXT] [--inventory F] [--parts DIR] [--json]

A person who counts what is on the bench writes down what changed, one change
to a line, and this makes the version 1 proposal for it (ADR-0016), so nobody
writes JSON by hand (ADR-0019). The lines look like this:

    # What changed on the bench. A line starting with # is a comment.
    add    | electronic/r-0603 | 200 | bin | drawer 2 | 0603 resistors, mixed values
    count  | r-0603-bin | 82
    remove | raspberry-pi-4 | given away

* `add | <part id> | <count> | <empty, or bin> | <location> | <note>` adds a
  line of a part in the parts registry.
* `count | <item_id> | <count> | <reason>` sets how many a held line holds and
  writes the count into the line's history.
* `remove | <item_id> | <reason>` takes a held line off the inventory.

Fields are split at `|`, so no field holds one. The fields after the part id
or the item_id and the count may be left empty or left off, and an empty field
is null. A count is the whole number a person counted, in digits, from 1 to
1000000. An estimate is refused: version 1 has no count method for a person's
estimate (ADR-0019).

Each line is a person's word, so a line added is `confirmed_by_user`, its
count is `counted-by-user`, and it carries no evidence. A new line's item_id is
made from its part id and the first number free, and the proposal's id from
its content, so the same lines, inventory, time, name and note make the same
file, byte for byte. The time and the name are given on the command line: the
clock is never read.

It writes one file, `--out`, which must not be there yet and must not be in a
store, and nothing else. The proposal is then previewed with
`scripts/proposal.py` and applied with `scripts/apply_proposal.py`, as any
other (ADR-0017). No hash is printed here: a proposal is confirmed by the hash
its preview prints, after a person has read what it would do.

Before anything is written the proposal is checked as the preview checks it:
by the validator, then laid over the inventory. When a line is wrong nothing
is written, and a problem in a typed line names the line it is on.

The exit code is 0 when the proposal was written, 1 when it was refused, and 2
when the inventory cannot be named.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import advisor  # noqa: E402
import proposal  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402

# Typed lines larger than this were not typed.
LINES_LIMIT = 1 << 20

# What each op takes after its own word, in order, and how many of those must
# be there and not empty.
FIELDS = {
    "add": ("part id", "count", "bin", "location", "note"),
    "count": ("item_id", "count", "reason"),
    "remove": ("item_id", "reason"),
}
REQUIRED = {"add": 2, "count": 2, "remove": 1}
SHAPES = {
    "add": "add | <part id> | <count> | <empty, or bin> | <location> | <note>",
    "count": "count | <item_id> | <count> | <reason>",
    "remove": "remove | <item_id> | <reason>",
}
COUNT_TEXT = re.compile(r"[0-9]+")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
COUNTED = "counted-by-user"
NO_REASON = "No reason was typed."


class Typed(NamedTuple):
    """One change as typed: its line number in the file, its op and its fields.

    A field is its text with the spaces around it taken off, or None when it
    was left empty or left off.
    """
    number: int
    op: str
    fields: dict


def _counted(count: int) -> str:
    return f"Counted by hand: {count}."


def time_problem(made_at: str) -> str | None:
    """Why `made_at` is not a time a proposal can carry, or None."""
    if validate.INVENTORY_V1_RE["instant"].fullmatch(made_at):
        try:
            datetime.strptime(made_at, TIME_FORMAT)
            return None
        except ValueError:
            pass
    return (f"--made-at: {validate._shown(made_at)} is not a time written as "
            "2026-12-18T14:30:00Z, in UTC and to the second")


def read_lines(path: Path) -> tuple:
    """The typed file's text and what is wrong with it: (text, problems)."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(LINES_LIMIT + 1)
    except OSError as exc:
        return None, [f"{path.name}: cannot be opened ({type(exc).__name__})"]
    if len(data) > LINES_LIMIT:
        return None, [f"{path.name}: is more than {LINES_LIMIT} bytes, which is more than "
                      "anyone types; split it"]
    try:
        # A byte order mark is what some editors put first in a UTF-8 file.
        return data.decode("utf-8-sig"), []
    except UnicodeDecodeError:
        return None, [f"{path.name}: is not UTF-8 text; save it as UTF-8"]


def parse(text: str) -> tuple:
    """The changes typed in `text` and what is wrong with them: (typed, problems).

    A line ends at a line feed, and a carriage return that ends a line is
    taken off, so LF and CRLF files read alike. Lines are counted from 1,
    blank lines and comments included, so a problem's line number finds the
    line in an editor. Any other carriage return is refused: many editors
    show a line break there, and the numbers would not match.
    """
    typed, problems = [], []
    for number, raw in enumerate(text.split("\n"), start=1):
        raw = raw.removesuffix("\r")
        if "\r" in raw:
            problems.append(f"line {number}: holds a carriage return that does not end it; "
                            "save the file with LF or CRLF line endings")
            continue
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        values = [value.strip() for value in raw.split("|")]
        op = values[0].lower()
        if op not in FIELDS:
            problems.append(f"line {number}: starts with {validate._shown(values[0])}; a line "
                            "starts with add, count or remove")
            continue
        names, given = FIELDS[op], values[1:]
        if len(given) > len(names):
            problems.append(f"line {number}: has {len(given)} fields after {op}, and {op} "
                            f"takes at most {len(names)}: {SHAPES[op]}. No field holds |")
            continue
        fields = {name: (given[index] or None) if index < len(given) else None
                  for index, name in enumerate(names)}
        missing = [name for name in names[:REQUIRED[op]] if fields[name] is None]
        if missing:
            problems.append(f"line {number}: has no {' and no '.join(missing)}; "
                            f"write it as {SHAPES[op]}")
            continue
        typed.append(Typed(number, op, fields))
    return typed, problems


def count_of(text: str) -> tuple:
    """The number a count field holds: (count, None), or (None, why it holds none)."""
    limit = validate.INVENTORY_MAX_COUNT
    if not COUNT_TEXT.fullmatch(text):
        return None, (f"the count is {validate._shown(text)}; write the number counted in "
                      f"digits, from 1 to {limit}. An estimate is not taken: version 1 has "
                      "no count method for a person's estimate (ADR-0019)")
    digits = text.lstrip("0") or "0"
    # A long run of digits is refused by its length, before it is read as a number.
    if len(digits) > len(str(limit)) or int(digits) > limit:
        return None, (f"the count is {validate._shown(text)}, more than {limit}, the most one "
                      "line holds")
    return int(digits), None


def new_item_id(part_id: str, taken: set) -> str:
    """The item_id of a new line of `part_id`: its name and the first number free.

    `electronic/pinheader-2.54-1x04` makes `pinheader-2-54-1x04-1`: an item_id
    holds no `.` or `_`, and is at most 64 characters long.
    """
    slug = re.sub(r"[._]", "-", part_id.split("/", 1)[1])
    number = 1
    while True:
        suffix = f"-{number}"
        item_id = slug[:64 - len(suffix)].rstrip("-") + suffix
        if item_id not in taken:
            return item_id
        number += 1


def duplicate_problem(part_id: str, location: str | None, held: list,
                      earlier: list) -> str | None:
    """Why an add of `part_id` at `location` repeats a line, or None when it is new.

    `held` is the inventory's lines; `earlier` is (line number, part id,
    location) for each add typed above this one. The validator allows two
    lines of one part (the example proposal adds `bme280-spare` beside
    `bme280-breakout`), so this rule is the maker's own (ADR-0019, Benji's
    "Same-place"): an add of a part the inventory holds at the same place, or
    that a line above adds there, is most likely a recount typed as an add, and
    would double the total. At another place it is a line of its own. Places
    compare as typed, and a line the same file removes is still held. The
    caller puts `line N: ` before a message.
    """
    for line in held:
        if line["part_id"] == part_id and line["location"] == location:
            return (f"the inventory holds {line['item_id']}, a line of {part_id} at the same "
                    f"place; to change how many it holds, write: count | {line['item_id']} | "
                    "<the new total>")
    for number, other_part, other_location in earlier:
        if other_part == part_id and other_location == location:
            return f"adds {part_id} at the same place as line {number}; write the two as one line"
    return None


def _add(entry: Typed, ids: set, held: list, earlier: list, taken: set) -> tuple:
    fields = entry.fields
    part_id = fields["part id"]
    if part_id not in ids:
        return None, f"{validate._shown(part_id)} is not a part id in the parts registry"
    count, problem = count_of(fields["count"])
    if problem:
        return None, problem
    if count == 0:
        return None, "the count is 0, and a line holds 1 or more, so there is nothing to add"
    if fields["bin"] is not None and fields["bin"].lower() != "bin":
        return None, (f"the field after the count is {validate._shown(fields['bin'])}; it is "
                      f"empty or bin, and the location comes after it: {SHAPES['add']}")
    problem = duplicate_problem(part_id, fields["location"], held, earlier)
    if problem:
        return None, problem
    earlier.append((entry.number, part_id, fields["location"]))
    item_id = new_item_id(part_id, taken)
    taken.add(item_id)
    line = {"item_id": item_id, "part_id": part_id, "candidates": None,
            "confidence": "confirmed_by_user", "bin": fields["bin"] is not None,
            "quantity": {"count": count, "method": COUNTED}, "location": fields["location"],
            "evidence": None, "history": None, "note": fields["note"]}
    return {"op": "add", "item_id": item_id, "item": line, "reason": _counted(count)}, None


def _count(entry: Typed, line: dict, made_at: str) -> tuple:
    count, problem = count_of(entry.fields["count"])
    if problem:
        return None, problem
    item_id = line["item_id"]
    if count == 0:
        return None, f"the count is 0; to take the line off, write: remove | {item_id}"
    history = line["history"] or []
    latest = max((event["at"] for event in history), default=None)
    # Both are times the validator accepted, written alike, so their text
    # sorts as the times do.
    if latest is not None and latest > made_at:
        return None, (f"the history of {item_id} has an entry at {latest}, later than "
                      f"--made-at {made_at}; history is written oldest first, so give a "
                      "--made-at no earlier than its last entry")
    after = {field: line[field] for field in proposal.ITEM_FIELDS}
    after["quantity"] = {"count": count, "method": COUNTED}
    after["history"] = history + [{"at": made_at, "what": _counted(count)}]
    reason = entry.fields["reason"] or _counted(count)
    return {"op": "change", "item_id": item_id, "item": after, "reason": reason}, None


def build(typed: list, inventory: dict, ids: set, made_at: str) -> tuple:
    """The changes the typed lines ask for: (changes, their line numbers, problems)."""
    held = inventory["items"] or []
    by_id = {line["item_id"]: line for line in held}
    taken = set(by_id)
    named, earlier = {}, []
    changes, numbers, problems = [], [], []
    for entry in typed:
        if entry.op == "add":
            change, problem = _add(entry, ids, held, earlier, taken)
        else:
            item_id = entry.fields["item_id"]
            if item_id in named:
                problems.append(f"line {entry.number}: names {item_id}, as line "
                                f"{named[item_id]} does; one proposal changes a line once")
                continue
            if item_id not in by_id:
                problems.append(f"line {entry.number}: the inventory holds no line with the "
                                f"item_id {validate._shown(item_id)}")
                continue
            named[item_id] = entry.number
            if entry.op == "count":
                change, problem = _count(entry, by_id[item_id], made_at)
            else:
                change = {"op": "remove", "item_id": item_id, "item": None,
                          "reason": entry.fields["reason"] or NO_REASON}
                problem = None
        if problem:
            problems.append(f"line {entry.number}: {problem}")
        else:
            changes.append(change)
            numbers.append(entry.number)
    return changes, numbers, problems


_LINE_NUMBER = re.compile(r"line ([0-9]+): ")


def in_line_order(problems: list) -> list:
    """`problems` sorted by the line each names, those that name none first.

    `parse` and `build` each report in line order, and `make` lists both
    sets in one refusal, sorted so a person reads them as they read the
    file. The sort is stable: problems on one line keep their order.
    """
    def line_of(problem: str) -> int:
        match = _LINE_NUMBER.match(problem)
        return int(match.group(1)) if match else 0
    return sorted(problems, key=line_of)


def proposal_id_of(doc: dict) -> str:
    """An id made from everything else the proposal holds, so the same input makes the same id."""
    body = {key: value for key, value in doc.items() if key != "proposal_id"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return "typed-" + hashlib.sha256(text.encode("ascii")).hexdigest()[:12]


def document(changes: list, made_at: str, made_by: str, note: str | None,
             inventory_sha256: str) -> dict:
    doc = {"schema_version": 1, "proposal_id": None, "made_at": made_at, "made_by": made_by,
           "inventory_sha256": inventory_sha256, "note": note, "changes": changes}
    doc["proposal_id"] = proposal_id_of(doc)
    return doc


def file_bytes(doc: dict) -> bytes:
    """A proposal as it is written: two-space JSON, UTF-8, one newline at the end."""
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


_CHANGE_AT = re.compile(r"changes\[([0-9]+)\](?:\.item\.|\.|: )?")
_FLAGS = {"made_at": "--made-at", "made_by": "--made-by", "note": "--note"}


def pointed(message: str, name: str, numbers: list) -> str:
    """A validator's message about the proposal, pointed at what was typed.

    `changes[2].item.note: holds a link` becomes `line 7: note: holds a link`
    when the third change came from line 7, and `made_by: ...` becomes
    `--made-by: ...`.
    """
    message = message.removeprefix(f"{name}: ")
    match = _CHANGE_AT.match(message)
    if match and int(match.group(1)) < len(numbers):
        return f"line {numbers[int(match.group(1))]}: {message[match.end():]}"
    field, colon, rest = message.partition(":")
    if colon and field in _FLAGS:
        return _FLAGS[field] + colon + rest
    return message


def checked(doc: dict, out_path: Path, numbers: list, inventory: dict, inventory_sha256: str,
            inventory_path: Path, ids: set) -> list:
    """What a preview would refuse in `doc`, each problem pointed at the line it came from.

    The checks are `proposal.lay`'s, made on the document before it is a file.
    """
    problems = validate.check_proposal_v1(out_path, doc, ids)
    if not problems:
        lines, problems = validate.proposal_outcome(out_path, doc, inventory, inventory_sha256)
    if problems:
        return [pointed(problem, out_path.name, numbers) for problem in problems]
    problems = validate.check_inventory_v1(inventory_path, {**inventory, "items": lines or None},
                                           ids)
    if problems:
        return ["the inventory these lines would make does not pass the validator; that is a "
                "fault in make_proposal, not in the lines"] + problems
    return []


def _already_there(path: Path) -> str:
    return f"{path}: is there already; a proposal is written to a new file, never over one"


def write_new(path: Path, data: bytes) -> str | None:
    """Write `data` to a new file at `path`: None, or why it was not written."""
    # On Windows, opening to create follows a link to nothing and makes its
    # target, so a link of any kind is refused before the open.
    if os.path.lexists(path):
        return _already_there(path)
    try:
        handle = open(path, "xb")
    except FileExistsError:
        return _already_there(path)
    except OSError as exc:
        return f"{path}: cannot be written ({type(exc).__name__})"
    try:
        with handle:
            handle.write(data)
    except OSError as exc:
        try:
            os.remove(path)
        except OSError:
            return (f"{path}: writing it failed ({type(exc).__name__}), and the part written "
                    "could not be removed; remove that file before making the proposal again")
        return f"{path}: writing it failed ({type(exc).__name__}); the part written was removed"
    return None


def out_problem(out_path: Path, env=None) -> str | None:
    """Why the proposal cannot be written at `out_path`, or None.

    A proposal reaches a store only through an apply (ADR-0017), which reads
    it from wherever it is and keeps its own copy. A file left in a store
    would be taken for part of it: an export holds every file under the
    store's folder, and a file directly in its applied/ folder stops every
    apply and undo. So a proposal is written outside every store: in no
    folder, at any depth, that holds a store's marker (ADR-0013), whichever
    store it is, and in no folder OBC_STORE names. OBC_STORE is taken as it
    is set, whether or not it names a store today: this is a refusal, and a
    folder the tools would read as a store is refused before it is one. A
    folder that cannot be looked at is refused too, since it might be a
    store.
    """
    if os.path.lexists(out_path):
        return _already_there(out_path)
    env = os.environ if env is None else env
    stated = env.get(store.STORE_ENV, "").strip()
    named = Path(stated).resolve() if stated else None
    target = out_path.resolve()
    for folder in (target, *target.parents):
        try:
            holds_marker = (folder / store.MARKER).is_file()
        except OSError as exc:
            return (f"{out_path}: cannot tell whether {folder} is a store "
                    f"({type(exc).__name__}); write the proposal where it can be told")
        if holds_marker:
            return (f"{out_path}: is in the store at {folder}, which holds {store.MARKER}; "
                    "write the proposal outside every store, since a proposal reaches a store "
                    "only through an apply")
        if folder == named:
            return (f"{out_path}: is in {folder}, the folder OBC_STORE names; write the "
                    "proposal outside it")
    return None


def make(lines_path: Path, out_path: Path, inventory_path: Path, ids: set, *, made_at: str,
         made_by: str, note: str | None = None, env=None) -> dict:
    """Make the proposal the typed lines ask for, and write it to `out_path`.

    Returns `written`, with the proposal's id and how many changes of each op
    it holds, or a refusal with the problems. Nothing but `out_path` is
    written, and nothing at all when the answer is a refusal. `env` stands
    in for the environment, as it does for `store.resolve`.
    """
    made_by = made_by.strip()
    note = (note or "").strip() or None
    problem = time_problem(made_at)
    if problem:
        return proposal.refused([problem])
    if not made_by:
        return proposal.refused(["--made-by: is blank; give the name of whoever counted"])
    problem = out_problem(out_path, env)
    if problem:
        return proposal.refused([problem])
    text, problems = read_lines(lines_path)
    if problems:
        return proposal.refused(problems)
    inventory, problems, inventory_sha256 = validate.read_inventory_hashed(inventory_path, ids)
    if inventory is None or problems:
        return proposal.refused(problems)
    if inventory["schema_version"] != 1:
        return proposal.refused([f"{inventory_path.name}: is a version 0 inventory; a proposal "
                                 "names lines by item_id, and only a version 1 line has one"])

    typed, problems = parse(text)
    if len(typed) > validate.PROPOSAL_MAX_CHANGES:
        return proposal.refused([
            f"{lines_path.name}: holds {len(typed)} changes, and a proposal holds at most "
            f"{validate.PROPOSAL_MAX_CHANGES}, because a person reads every one before "
            "confirming. Make a proposal of the first ones, apply it, and make the next "
            "against the inventory it leaves"] + problems)
    if not typed and not problems:
        return proposal.refused([f"{lines_path.name}: holds no change; write one change to a "
                                 "line, starting with add, count or remove"])
    changes, numbers, more = build(typed, inventory, ids, made_at)
    problems = in_line_order(problems + more)
    if problems:
        return proposal.refused(problems)

    doc = document(changes, made_at, made_by, note, inventory_sha256)
    problems = checked(doc, out_path, numbers, inventory, inventory_sha256, inventory_path, ids)
    if problems:
        return proposal.refused(problems)
    problem = write_new(out_path, file_bytes(doc))
    if problem:
        return proposal.refused([problem])
    return {"status": "written", "path": str(out_path), "proposal_id": doc["proposal_id"],
            "change_count": len(changes), "op_counts": proposal.op_counts(doc)}


def _quoted(path: Path) -> str:
    text = str(path)
    return f'"{text}"' if not text or any(char.isspace() for char in text) else text


def preview_command(out_path: Path, inventory: Path | None, parts: Path) -> str:
    """The command that previews the proposal, reading what this run read."""
    words = ["python", "scripts/proposal.py", _quoted(out_path)]
    if inventory is not None:
        words += ["--inventory", _quoted(inventory)]
    if parts != advisor.DEFAULT_PARTS:
        words += ["--parts", _quoted(parts)]
    return " ".join(words)


def render(result: dict, command: str) -> str:
    if result["status"] == "refused":
        return proposal.refusal_text(result, f"Refused: {result['problem_count']} problem(s). "
                                             "No proposal was made.")
    count = result["op_counts"]
    return "\n".join([
        f"Wrote proposal {result['proposal_id']} to {result['path']}: {count['add']} to add, "
        f"{count['change']} to change, {count['remove']} to remove.",
        "Nothing in the store was written. To see what the proposal would do, preview it:",
        f"  {command}",
    ])


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="An inventory proposal from lines a person types. It writes the proposal "
                    "file and nothing else.")
    parser.add_argument("lines", type=Path, help="the typed lines, one change to a line")
    parser.add_argument("--made-at", required=True,
                        help="when the lines were counted, in UTC, as 2026-12-18T14:30:00Z; "
                             "each count is written into its line's history at this time")
    parser.add_argument("--made-by", required=True, help="who counted")
    parser.add_argument("--out", type=Path, required=True,
                        help="the proposal file to write; it must not be there yet")
    parser.add_argument("--note", default=None, help="a note on the whole proposal")
    parser.add_argument("--inventory", type=Path, default=None,
                        help="the inventory the lines change; left out, the inventory in the "
                             "store OBC_STORE names, else the file OBC_INVENTORY names "
                             "(setting both is refused), else the shipped example (ADR-0013)")
    parser.add_argument("--parts", type=Path, default=advisor.DEFAULT_PARTS)
    parser.add_argument("--json", action="store_true", help="the result as data")
    args = parser.parse_args(argv)

    try:
        source = store.resolve("inventory", args.inventory)
    except store.StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    notice = store.example_notice(source)
    if notice:
        print(notice, file=sys.stderr)

    ids = set(advisor.load_registry(args.parts))
    result = make(args.lines, args.out, source.path, ids, made_at=args.made_at,
                  made_by=args.made_by, note=args.note)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        # A path or a typed field may be in any script, and a console may not
        # have the letters.
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")
        print(render(result, preview_command(args.out, args.inventory, args.parts)))
    return 0 if result["status"] == "written" else 1


if __name__ == "__main__":
    sys.exit(main())
