#!/usr/bin/env python3
"""proposal: what an inventory proposal would do, before anyone confirms it.

    python scripts/proposal.py <proposal.json> [--inventory F] [--parts DIR] [--json]

A proposal is a list of changes to a version 1 inventory: lines to add, to
change and to remove, each with a reason, and each added or changed line
written whole with the evidence it rests on (ADR-0016; the studio plan,
contract C3). This shows what the proposal would make of the inventory: every
change with the line before and after, and what would then be held.

It is a read. Nothing here opens a file for writing, and the inventory is the
same file after a preview as before it. A preview ends with the SHA-256 of the
proposal file. Applying the proposal is a different step,
`scripts/apply_proposal.py`, which takes that hash as the confirmation and
lays the proposal over the inventory by the same check, `lay` (ADR-0017).

A preview is refused, with the reasons, when

* the inventory is not a valid version 1 file (a version 0 line has no
  `item_id`, so a proposal has nothing to name);
* the proposal does not pass the validator by itself;
* the proposal does not fit the inventory: the rules are
  `validate.PROPOSAL_V1_RULES_AGAINST_INVENTORY`.

No raw value is shown. A raw value is what a label or a decoder said, and a
preview is read by a person and may be read by a model, so each evidence entry
is shown with the length and the SHA-256 of its raw value in place of the text
(ADR-0015 keeps raw values out of every reader's answer for the same reason).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import advisor  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402

ITEM_FIELDS = tuple(validate.INVENTORY_V1_OBJECTS["item"])


def refused(problems: list) -> dict:
    """A refusal: how many problems, and the first few of them.

    The rest are counted and not listed, so a refusal does not grow with the
    file that earned it.
    """
    return {"status": "refused", "problem_count": len(problems),
            "problems": problems[:validate.INVENTORY_PROBLEMS_SHOWN]}


def shown_evidence(entry: dict) -> dict:
    """An evidence entry as a preview shows it: all of it but the raw value's text."""
    raw = entry["raw_value"]
    shown = {key: value for key, value in entry.items() if key != "raw_value"}
    shown["raw_value_length"] = None if raw is None else len(raw)
    shown["raw_value_sha256"] = (None if raw is None
                                 else hashlib.sha256(raw.encode("utf-8")).hexdigest())
    return shown


def shown_line(line: dict | None) -> dict | None:
    """An inventory line as a preview shows it, or None where there is no line."""
    if line is None:
        return None
    shown = dict(line)
    if line["evidence"] is not None:
        shown["evidence"] = [shown_evidence(entry) for entry in line["evidence"]]
    return shown


def holdings_changed(before: dict, after: dict) -> list:
    """The parts whose totals a proposal would move, each with both totals."""
    moved = []
    for part_id in sorted(set().union(before["owned"], before["probably_have"],
                                      after["owned"], after["probably_have"])):
        entry = {"part_id": part_id}
        for group in ("owned", "probably_have"):
            entry[group] = {"before": before[group].get(part_id, 0),
                            "after": after[group].get(part_id, 0)}
        if any(entry[group]["before"] != entry[group]["after"]
               for group in ("owned", "probably_have")):
            moved.append(entry)
    return moved


class Laid(NamedTuple):
    """A proposal laid over an inventory, both read and checked.

    Each document comes with the SHA-256 of the bytes it was parsed from.
    `lines` is the inventory's list of lines as the proposal leaves it, and
    `result` the whole inventory document it makes, which the validator has
    accepted.
    """
    inventory: dict
    inventory_sha256: str
    proposal: dict
    proposal_sha256: str
    lines: list
    result: dict


def lay(proposal_path: Path, inventory_path: Path, ids: set) -> tuple:
    """The proposal at `proposal_path` laid over the inventory at `inventory_path`.

    Returns (laid, problems): a `Laid` and no problems, or None and the
    reasons. A preview and an apply both make this one check, so what a person
    is shown and what is written are one answer (ADR-0017). Nothing is written.
    """
    inventory, problems, inventory_sha256 = validate.read_inventory_hashed(inventory_path, ids)
    if inventory is None or problems:
        return None, problems
    if inventory["schema_version"] != 1:
        return None, [f"{inventory_path.name}: is a version 0 inventory; a proposal names "
                      "lines by item_id, and only a version 1 line has one"]
    proposal, problems, proposal_sha256 = validate.read_proposal_hashed(proposal_path, ids)
    if proposal is None or problems:
        return None, problems
    lines, problems = validate.proposal_outcome(proposal_path, proposal, inventory,
                                                inventory_sha256)
    if problems:
        return None, problems

    # What comes out is used only when the validator accepts it as an
    # inventory. The rules above are meant to make that certain; this is the
    # check that they did.
    result = {**inventory, "items": lines or None}
    problems = validate.check_inventory_v1(inventory_path, result, ids)
    if problems:
        return None, ["the inventory this proposal would make does not pass the validator; "
                      "that is a fault in the proposal check, not in the proposal"] + problems
    return Laid(inventory, inventory_sha256, proposal, proposal_sha256, lines, result), []


def preview(proposal_path: Path, inventory_path: Path, registry: dict) -> dict:
    """What `proposal_path` would make of the inventory at `inventory_path`.

    The answer's `status` is `preview` or `refused`. Nothing is written.
    """
    laid, problems = lay(proposal_path, inventory_path, set(registry))
    if laid is None:
        return refused(problems)
    return preview_of(laid, inventory_path.name)


def preview_of(laid: Laid, inventory_name: str) -> dict:
    """A laid proposal as a preview shows it: each change, and what is then held."""
    held = {line["item_id"]: line for line in laid.inventory["items"] or []}
    changes = []
    for change in laid.proposal["changes"]:
        before, after = held.get(change["item_id"]), change["item"]
        changes.append({
            "op": change["op"], "item_id": change["item_id"], "reason": change["reason"],
            "changed_fields": ([field for field in ITEM_FIELDS if before[field] != after[field]]
                               if change["op"] == "change" else None),
            "before": shown_line(before), "after": shown_line(after),
        })
    about = {key: laid.proposal[key] for key in ("proposal_id", "made_at", "made_by", "note")}
    about["sha256"] = laid.proposal_sha256
    held_before = advisor.held_in_v1(laid.inventory)
    held_after = advisor.held_in_v1(laid.result)
    return {
        "status": "preview",
        "proposal": about,
        "inventory": {"file": inventory_name, "sha256": laid.inventory_sha256,
                      "proposal_made_against_sha256": laid.proposal["inventory_sha256"],
                      "lines_before": len(held), "lines_after": len(laid.lines)},
        "changes": changes,
        "holdings_changed": holdings_changed(held_before, held_after),
        "held_after": held_after,
    }


def _line_text(line: dict) -> list:
    """One line of an inventory as a few lines of text."""
    part = line["part_id"] or "unidentified"
    if line["candidates"]:
        part += " (might be: " + ", ".join(line["candidates"]) + ")"
    quantity = line["quantity"]
    text = [f"{part}, {quantity['count']} ({quantity['method']})"
            + (f", {line['confidence']}" if line["confidence"] else "")
            + (", a bin" if line["bin"] else "")
            + (f", at {line['location']}" if line["location"] else "")]
    for entry in line["evidence"] or []:
        text.append("evidence: " + _field_text("evidence", [entry]))
    for event in line["history"] or []:
        text.append(f"history: {event['at']} {event['what']}")
    if line["note"]:
        text.append(f"note: {line['note']}")
    return text


def _field_text(field: str, value) -> str:
    """One field's value as text; an evidence list as one entry after another.

    Every hash is written whole. Two values that differ must not read the
    same: a person confirms what the text shows, and a short form of a hash
    is one an attacker can match.
    """
    if field == "evidence" and value is not None:
        return "; ".join(
            f"{entry['kind']}"
            + (f", image {entry['image_sha256']}" if entry["image_sha256"] else "")
            + (f", scan record {entry['scan_record']['id']} "
               f"(sha256 {entry['scan_record']['sha256']})" if entry["scan_record"] else "")
            + (f", decoder {entry['decoder']['name']} {entry['decoder']['version']}"
               if entry["decoder"] else "")
            + (f", raw value of {entry['raw_value_length']} characters "
               f"(sha256 {entry['raw_value_sha256']})"
               if entry["raw_value_length"] is not None else "")
            for entry in value)
    return json.dumps(value, ensure_ascii=False)


def refusal_text(result: dict, headline: str) -> str:
    """A refusal as text: the headline, each problem listed, and how many more."""
    out = [headline]
    out.extend(f"  {problem}" for problem in result["problems"])
    more = result["problem_count"] - len(result["problems"])
    if more:
        out.append(f"  and {more} more")
    return "\n".join(out)


def op_counts(result: dict) -> dict:
    """How many changes of each op a preview holds."""
    return {op: sum(change["op"] == op for change in result["changes"])
            for op in validate.PROPOSAL_V1_ENUMS["op"]}


def holdings_text(moved_parts: list) -> list:
    """The parts whose totals move, as lines of text, or no lines when none move."""
    if not moved_parts:
        return []
    out = ["\nHeld, before and after:"]
    for moved in moved_parts:
        owned, probably = moved["owned"], moved["probably_have"]
        text = f"  {moved['part_id']:<28} owned {owned['before']} -> {owned['after']}"
        if probably["before"] or probably["after"]:
            text += f", probably have {probably['before']} -> {probably['after']}"
        out.append(text)
    return out


def render(result: dict) -> str:
    if result["status"] == "refused":
        return refusal_text(result, f"Refused: {result['problem_count']} problem(s). "
                                    "Nothing was written.")

    proposal, inventory = result["proposal"], result["inventory"]
    count = op_counts(result)
    out = [
        f"Proposal {proposal['proposal_id']}, made {proposal['made_at']} by "
        f"{proposal['made_by']}",
        f"Over {inventory['file']} (sha256 {inventory['sha256'][:12]}): "
        f"{inventory['lines_before']} line(s) now, {inventory['lines_after']} after",
        f"{count['add']} to add, {count['change']} to change, {count['remove']} to remove",
    ]
    if proposal["note"]:
        out.append(f"Note: {proposal['note']}")
    for change in result["changes"]:
        out.append(f"\n{change['op']} {change['item_id']}")
        out.append(f"  why: {change['reason']}")
        if change["op"] == "change":
            for field in change["changed_fields"]:
                out.append(f"  {field}: {_field_text(field, change['before'][field])}")
                pad = " " * len(field)
                out.append(f"  {pad}  becomes {_field_text(field, change['after'][field])}")
        else:
            line = change["after"] if change["op"] == "add" else change["before"]
            out.extend(f"  {text}" for text in _line_text(line))
    out.extend(holdings_text(result["holdings_changed"]))
    out.append("\nThis is a preview. Nothing was written. To apply it to the inventory in "
               "the store, confirm it by this proposal file's SHA-256:")
    out.append("  python scripts/apply_proposal.py apply <proposal file> --confirm "
               + proposal["sha256"])
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="What an inventory proposal would do. It is a read: nothing is written.")
    parser.add_argument("proposal", type=Path, help="the proposal file")
    parser.add_argument("--inventory", type=Path, default=None,
                        help="the inventory the proposal is for; left out, the inventory in "
                             "the store OBC_STORE names, else the shipped example")
    parser.add_argument("--parts", type=Path, default=advisor.DEFAULT_PARTS)
    parser.add_argument("--json", action="store_true", help="the preview as data")
    args = parser.parse_args()

    try:
        source = store.resolve("inventory", args.inventory)
    except store.StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    notice = store.example_notice(source)
    if notice:
        print(notice, file=sys.stderr)

    registry = advisor.load_registry(args.parts)
    result = preview(args.proposal, source.path, registry)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        # A note may be in any script, and a console may not have the letters.
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")
        print(render(result))
    return 0 if result["status"] == "preview" else 1


if __name__ == "__main__":
    sys.exit(main())
