#!/usr/bin/env python3
"""Validate projects, inventory and machines, and that their references resolve.

    python scripts/validate.py [--parts <dir>] [--inventory <file>] [--machines <file>]

The inventory and the machines file are the ones in the user's store
(OBC_STORE, ADR-0013) unless a flag names another. With neither, they are the
examples shipped here, and a note on stderr says so.

Structure is the easy half. The half that matters is **referential integrity**:

* a `part_id` no registry entry provides is a typo that will read as a gap
  forever, sending someone to buy a part that does not exist under that name;
* a `capability` no registry part provides makes a project **unbuildable by
  construction**: the advisor will report it short of something nothing can
  satisfy, and the suggestion list will be empty.

Both fail silently in the advisor: they look like ordinary gaps. So they are
caught here instead.

Machines get the same treatment for a different reason. Their fields are
physical claims about hardware, so an uncited capability or a throughput with
no `how_measured` is a recalled number that will be read as a measurement.

Made parts (`make`) are checked for shape only, never against owned machines:
projects are shareable, machines are personal, and a project's validity must
not depend on who is reading it.

Stdlib only; the JSON Schema files are the authoritative shape definition for
tooling that can consume them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path

import store

ROOT = Path(__file__).resolve().parent.parent
ID_RE = re.compile(r"^(boards|electronic|mechanical|material)/[a-z0-9][a-z0-9._-]*$")
PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MACHINE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAKE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DIFFICULTIES = {"beginner", "intermediate", "advanced"}


def load_registry(parts_dir: Path) -> tuple[set, set]:
    """Known part ids, and every capability any part provides."""
    provides = load_provides(parts_dir)
    return set(provides), set().union(*provides.values())


def load_provides(parts_dir: Path) -> dict:
    """Each known part id, with the capabilities that part provides."""
    data_dir = parts_dir / "data"
    if not data_dir.exists():
        raise SystemExit(f"OpenPartsCore data not found at {data_dir}; pass --parts")
    provides = {}
    for path in sorted(data_dir.rglob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        provides[entry["id"]] = frozenset(
            (entry.get("attributes") or {}).get("capabilities") or [])
    return provides


class PinNames(tuple):
    """The pin names a part record lists, in its order, and whether that is all of them.

    complete is False for a board's list that says it leaves pads out
    (OpenPartsCore ADR-0012): a name such a list does not have is not known to
    be wrong, unless it differs from a listed name only in case (ADR-0042). It
    travels with the names, so no caller can pass the
    names and forget it. A plain tuple of names is read as complete.
    """

    def __new__(cls, names, complete: bool = True):
        self = super().__new__(cls, names)
        self.complete = complete
        return self


def pins_of(entry: dict) -> PinNames | None:
    """The pin names a part record lists, in its order; None when it lists none.

    A module record lists its pins in `module.pins` (OpenPartsCore ADR-0010)
    and a board record its pads in `pinout.pins` (ADR-0012 there); no record
    carries both. A module's list is complete. A board's is complete only
    where its `pinout.complete` is true, and anything else reads as partial,
    the reading that refuses less. A lead, or a module or board without a
    list, gives None, which is not an empty list: it means nobody has cited
    the part's pins, not that it has none.
    """
    pins = (entry.get("module") or {}).get("pins")
    if pins:
        return PinNames(pin["name"] for pin in pins)
    pinout = entry.get("pinout") or {}
    if not pinout.get("pins"):
        return None
    return PinNames((pin["name"] for pin in pinout["pins"]),
                    complete=pinout.get("complete") is True)


# What a wire end on a bom part is counted as (pin_rule): held to its part's
# pin list; on a part whose record lists no pins; or on a part whose list
# leaves pins out and does not name this one.
WIRE_END_COUNTS = ("checked", "unchecked", "unlisted")


def refused_on_partial_list(pin: str, names) -> bool:
    """Whether a pin name that a partial list does not have is refused all the same.

    names is the part's list, which says it leaves pins out, and pin is a
    name it does not have. It is refused where it differs from a listed name
    only in case (Benji's choice, ADR-0042): no two pin names of a record
    differ only in case (OpenPartsCore ADR-0010 and ADR-0012), so it cannot be
    a pin the list left out. Any other name is counted as unlisted.
    """
    return any(name.casefold() == pin.casefold() for name in names)


def wire_end_count(pin: str, names) -> str:
    """Which of WIRE_END_COUNTS a wire end on a pin is counted in.

    names is the part's pin list (pins_of), or None when its record lists
    none. "checked" is an end held to the list: one it names, or one the rule
    refuses, on a complete list always and on a partial one where
    refused_on_partial_list says so. The validator and the build preview both
    count with this, so their counts cannot differ.
    """
    if names is None:
        return "unchecked"
    if pin in names or getattr(names, "complete", True) or refused_on_partial_list(pin, names):
        return "checked"
    return "unlisted"


def load_pins(parts_dir: Path) -> dict:
    """Each known part id whose record lists its pins, with their names (pins_of)."""
    data_dir = parts_dir / "data"
    if not data_dir.exists():
        raise SystemExit(f"OpenPartsCore data not found at {data_dir}; pass --parts")
    pins = {}
    for path in sorted(data_dir.rglob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        names = pins_of(entry)
        if names is not None:
            pins[entry["id"]] = names
    return pins


def pin_functions_of(entry: dict) -> dict | None:
    """Each pin a module record lists, with its functions, in the record's order;
    None when it lists none. A board's pads are not read here: only their
    names are (pins_of, ADR-0042), so a board gives None."""
    pins = (entry.get("module") or {}).get("pins")
    if not pins:
        return None
    return {pin["name"]: frozenset(pin.get("functions") or ()) for pin in pins}


def load_pin_functions(parts_dir: Path) -> dict:
    """Each known part id whose record lists its pins, with each pin's functions."""
    data_dir = parts_dir / "data"
    if not data_dir.exists():
        raise SystemExit(f"OpenPartsCore data not found at {data_dir}; pass --parts")
    functions = {}
    for path in sorted(data_dir.rglob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        pins = pin_functions_of(entry)
        if pins is not None:
            functions[entry["id"]] = pins
    return functions


def pin_domains_of(entry: dict) -> dict | None:
    """Each pin a module record lists, with its voltage domain's (min_v, max_v), in
    the record's order; None for a pin with no domain, as ground and no_connect
    pins have none, and None in place of the dict when it lists no pins. The
    record's schema says a pin's domain is one of module.domains. A board's
    pads are not read here, so a board gives None (ADR-0042): a board's domain
    may state one nominal figure, which is not a range. pin_voltages_of reads
    both kinds of record, for the net voltage check (ADR-0043)."""
    module = entry.get("module") or {}
    pins = module.get("pins")
    if not pins:
        return None
    ranges = {domain["name"]: (domain["min_v"], domain["max_v"])
              for domain in module.get("domains") or []}
    return {pin["name"]: ranges.get(pin.get("domain")) for pin in pins}


def load_pin_domains(parts_dir: Path) -> dict:
    """Each known part id whose record lists its pins, with each pin's voltage range
    (pin_domains_of). It lists the same part ids as load_pin_functions."""
    data_dir = parts_dir / "data"
    if not data_dir.exists():
        raise SystemExit(f"OpenPartsCore data not found at {data_dir}; pass --parts")
    domains = {}
    for path in sorted(data_dir.rglob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        pins = pin_domains_of(entry)
        if pins is not None:
            domains[entry["id"]] = pins
    return domains


def stated_voltage(domain: dict) -> float | tuple | None:
    """What one domain of a board's `pinout` states: nominal_v, one number,
    where it names one figure, or (min_v, max_v) where it gives a range.

    OpenPartsCore lets a domain carry exactly one of the two forms (its
    ADR-0012); one with both or with neither is not a valid record and gives
    None, the reading that judges nothing.
    """
    forms = {key for key in ("nominal_v", "min_v", "max_v") if key in domain}
    if forms == {"nominal_v"}:
        return domain["nominal_v"]
    if forms == {"min_v", "max_v"}:
        return (domain["min_v"], domain["max_v"])
    return None


# The two things a record says of a pin's voltage (pin_voltages_of), in
# OpenPartsCore's words for them (its ADR-0012).
WORKS_AT = "works at"
CARRIES = "carries"


def pin_voltages_of(entry: dict) -> dict | None:
    """Each pin a part record lists, with the voltage its record states for it,
    in the record's order; None in place of the dict when it lists no pins.

    A module's pin gives (WORKS_AT, (min_v, max_v)), the range the pin works
    at (pin_domains_of). A board's pad gives (CARRIES, stated), what its
    `pinout` domain says the pad carries: one number where the source names
    one figure, (min_v, max_v) where it gives a range (stated_voltage). The
    two are different kinds of figure (OpenPartsCore ADR-0012), which is why
    each is marked: a reader must not hold what a pad carries as a range a
    pin works at, and a figure is not a range with equal ends, since it has
    no tolerance. The net voltage check has a rule of its own for a pad
    (ADR-0043). A pin whose record states no voltage gives None: a ground or
    no_connect pin, or a pad whose source states none, which is most of them.
    Nothing is taken from a pad's name.
    """
    domains = pin_domains_of(entry)
    if domains is not None:
        return {name: span and (WORKS_AT, span) for name, span in domains.items()}
    pinout = entry.get("pinout") or {}
    if not pinout.get("pins"):
        return None
    stated = {domain["name"]: stated_voltage(domain)
              for domain in pinout.get("domains") or []}
    carried = {name: voltage for name, voltage in stated.items() if voltage is not None}
    return {pin["name"]: (CARRIES, carried[pin["domain"]]) if pin.get("domain") in carried
            else None for pin in pinout["pins"]}


# What swap_voltage says about a mapped pin's voltage range on the alternate.
VOLTAGE_VERDICTS = ("same or wider", "narrower", "not stated")


def swap_voltage(row: dict, domains: dict) -> dict:
    """The voltage ranges of a mapped row of alternate_pin_map, and a verdict (ADR-0032).

    from_v is the range of the part's pin and to_v that of the alternate's pin
    it maps to, each [min_v, max_v] from its record's domains, or None when the
    record gives the pin no domain. The verdict is "narrower" when to_v does not
    hold all of from_v (Benji's choice): what fed the old pin may be outside the
    new pin's range, so the supply is to be checked. It is "same or wider" when
    it holds it, and "not stated" when either range is None. A verdict refuses
    nothing: the voltage the build feeds a pin is not known here, since
    load_pin_domains reads no board's pads (ADR-0042; the net voltage check
    reads them, ADR-0043). domains is what load_pin_domains gives.
    """
    old = (domains.get(row["part"]) or {}).get(row["pin"])
    new = (domains.get(row["alternate"]) or {}).get(row["to"])
    if old is None or new is None:
        verdict = "not stated"
    elif new[0] <= old[0] and new[1] >= old[1]:
        verdict = "same or wider"
    else:
        verdict = "narrower"
    return {"from_v": list(old) if old else None, "to_v": list(new) if new else None,
            "voltage": verdict}


def volts(span: list) -> str:
    """A range as the report prints it: "3.3 V" when its ends agree, else "1.8 to 3.6 V"."""
    low, high = span
    return f"{low:g} V" if low == high else f"{low:g} to {high:g} V"


def voltage_line(row: dict) -> str:
    """The voltage of one mapped row with swap_voltage's keys, as a person reads it."""
    at = f"{row['pin']} -> {row['to']}"
    if row["voltage"] == "not stated":
        return f"{at}: no voltage stated for one pin or both"
    span = f"{volts(row['from_v'])} -> {volts(row['to_v'])}"
    if row["voltage"] == "narrower":
        return f"{at}: {span}, narrower: check the supply fits {volts(row['to_v'])}"
    return f"{at}: {span}, same or wider"


# What a row of alternate_pin_map says about one wired pin on one alternate.
ALTERNATE_OUTCOMES = ("mapped", "none", "several", "clash", "not compared")


def alternate_pin_map(project: dict, functions: dict) -> list:
    """Where each wired pin of a bom line's part goes on each of its alternates (ADR-0024).

    A pin is mapped to the alternate's pin that shares a function with it when
    exactly one does; otherwise the row says "none" or "several" and lists the
    candidates, and nothing is chosen. Two pins on different nets mapped to
    one pin of the alternate are marked "clash" (_mark_clashes). Where either
    record lists no pins, or the part's lists no such pin, the row is "not
    compared" and "unlisted" names that record. functions is what load_pin_functions gives.

    It reads a manifest the validator has accepted and refuses nothing. Rows
    come in bom order, then alternate order, then the order the pins are first
    wired; a pin on several wires is one row.
    """
    wiring = [wire for wire in _as_list(project.get("wiring")) if isinstance(wire, dict)]
    rows = []
    for line in _as_list(project.get("bom")):
        if not isinstance(line, dict):
            continue
        ref, part = line.get("ref"), line.get("part_id")
        alternates = [a for a in _as_list(line.get("alternates")) if isinstance(a, str)]
        if not (alternates and isinstance(ref, str)):
            continue
        wired = {}
        for wire in wiring:
            for side in ("from", "to"):
                end = wire.get(side)
                if isinstance(end, str) and end.startswith(ref + "."):
                    wired.setdefault(end[len(ref) + 1:], wire.get("net"))
        own = functions.get(part) if isinstance(part, str) else None
        for alternate in alternates:
            theirs = functions.get(alternate)
            batch = []
            for pin, net in wired.items():
                row = {"ref": ref, "part": part, "alternate": alternate, "pin": pin,
                       "net": net, "to": None, "candidates": [], "unlisted": None}
                if own is None or pin not in own:
                    row["outcome"], row["unlisted"] = "not compared", part
                elif theirs is None:
                    row["outcome"], row["unlisted"] = "not compared", alternate
                else:
                    row["candidates"] = [name for name, kinds in theirs.items()
                                         if kinds & own[pin]]
                    if len(row["candidates"]) == 1:
                        row["to"], row["outcome"] = row["candidates"][0], "mapped"
                    else:
                        row["outcome"] = "several" if row["candidates"] else "none"
                batch.append(row)
            _mark_clashes(batch)
            rows.extend(batch)
    return rows


def _mark_clashes(rows: list) -> None:
    """Mark as "clash" the mapped rows of one alternate that share a target pin.

    Each row is a different wired pin of the line's part, so two rows with the
    same target would put two of the part's pins on one pin of the alternate.
    That is a clash only when the rows' nets differ: the swap would join them.
    """
    by_target = {}
    for row in rows:
        if row["outcome"] == "mapped":
            by_target.setdefault(row["to"], []).append(row)
    for group in by_target.values():
        # Two pins on one net may share a pin of the alternate, as two ground
        # pins do; pins on different nets would be shorted (Benji's choice).
        if len({row["net"] for row in group}) > 1:
            for row in group:
                row["outcome"] = "clash"


def alternate_line(name: str, row: dict) -> str:
    """One row of alternate_pin_map as validate.py prints it."""
    at = f"{name}: {row['ref']}.{row['pin']} on {row['alternate']}"
    if row["outcome"] == "mapped":
        return f"{at}: {row['to']}"
    if row["outcome"] == "clash":
        return (f"{at}: {row['to']}, which another wired pin also maps to; "
                "wire it by hand")
    if row["outcome"] == "several":
        return (f"{at}: shares a function with {_listed(row['candidates'])}; "
                "wire it by hand")
    if row["outcome"] == "none":
        return f"{at}: no pin shares a function with it; wire it by hand"
    return (f"{at}: not compared; the record of {row['unlisted']} lists no module pin "
            "of that name")


def check_project(path: Path, ids: set, capabilities: set,
                  provides: dict | None = None, pins: dict | None = None,
                  counts: dict | None = None, *, text: str | None = None) -> list:
    """Check one project file. A version 1 manifest also needs provides: each part id
    with the capabilities it provides, as load_provides gives it; and pins: each part
    id whose record lists its pins, with their names, as load_pins gives it.

    When counts is a dict, the wire ends of a version 1 manifest are added to it:
    "checked" for ends held to their part's pin list, "unchecked" for ends on a
    part without one (ADR-0023), and "unlisted" for ends a partial list does
    not name (ADR-0042). The returned list stays the errors alone.

    When text is given, it is checked in place of the file's contents, under
    the file's name: swap_part checks a manifest it has not written (ADR-0025).
    """
    errors = []

    def bad(message: str) -> None:
        errors.append(f"{path.name}: {message}")

    try:
        project, duplicates, top_duplicates = (
            _read_json(path) if text is None else _parse_json(text))
    except UnicodeDecodeError:
        return [f"{path.name}: is not UTF-8 text"]
    except json.JSONDecodeError as exc:
        return [f"{path.name}: invalid JSON: {exc}"]
    except RecursionError:
        return [f"{path.name}: nests too deeply to read"]
    except ValueError as exc:
        return [f"{path.name}: cannot be read as JSON: {exc}"]
    if not isinstance(project, dict):
        return [f"{path.name}: the top level is {_json_type(project)}, not an object"]

    # The version is a switch. Each version's files are checked by that
    # version's rules, and a version this validator does not know is refused by
    # name rather than checked by the nearest rules it has.
    if "schema_version" in top_duplicates:
        return [f"{path.name}: schema_version appears twice; a reader sees the first value "
                "and the parser keeps the last, so the file names two versions"]
    if "schema_version" in project:
        version = project["schema_version"]
        if type(version) is not int:
            return [f"{path.name}: schema_version {_shown(version)} is {_json_type(version)}, "
                    "not an integer; this validator knows versions 0 and 1"]
        if version == 1:
            return check_project_v1(path, project, duplicates, ids, capabilities, provides,
                                    pins, counts)
        if version != 0:
            return [f"{path.name}: schema_version {_shown(version)} is not a version this "
                    "validator knows (it knows 0 and 1); refusing rather than guessing "
                    "which rules apply"]

    # Version 0. These are version 0's rules, unchanged.
    for field in ("schema_version", "id", "name", "description", "requires"):
        if field not in project:
            bad(f"missing required field '{field}'")
    if errors:
        return errors

    if not PROJECT_ID_RE.match(project["id"]):
        bad(f"bad id '{project['id']}'")
    if project["id"] != path.stem:
        bad(f"id '{project['id']}' does not match filename '{path.stem}'")
    if "difficulty" in project and project["difficulty"] not in DIFFICULTIES:
        bad(f"difficulty '{project['difficulty']}' not one of {sorted(DIFFICULTIES)}")
    if not project["requires"]:
        bad("requires is empty; a project with no requirements is always buildable")

    errors.extend(check_policy_categories(path, project))

    for index, requirement in enumerate(project["requires"]):
        where = f"requires[{index}]"
        has_part = "part_id" in requirement
        has_cap = "capability" in requirement
        has_make = "make" in requirement
        if sum((has_part, has_cap, has_make)) != 1:
            bad(f"{where}: needs exactly one of part_id, capability or make")
            continue
        if requirement.get("qty", 1) < 1:
            bad(f"{where}: qty must be >= 1")

        if has_make:
            errors.extend(check_made_part(path, where, requirement))
        elif has_part:
            part_id = requirement["part_id"]
            if not ID_RE.match(part_id):
                bad(f"{where}: malformed part_id '{part_id}'")
            elif part_id not in ids:
                bad(f"{where}: part_id '{part_id}' is not in the registry: "
                    "this reads as a permanent gap and sends someone shopping "
                    "for a part that does not exist under that name")
        else:
            capability = requirement["capability"]
            if capability not in capabilities:
                bad(f"{where}: capability '{capability}' is provided by no registry "
                    "part, so this project is unbuildable by construction")
    return errors


def check_policy_categories(path: Path, project: dict) -> list:
    """PD-5 declarations, carried faithfully and checked only for coherence.

    Ids are NOT validated against a list. The taxonomy is Project BINGO's, its
    own spec says growth requires a spec revision rather than an enum edit, and
    a copy kept here would drift out of date while looking authoritative -- the
    registry-drift failure this whole project exists to end, one layer up.

    What is checkable without owning the taxonomy is whether a declaration
    contradicts itself, and one shape does: `none` means "nothing to declare",
    so `none` beside a real category is two incompatible claims in one field.
    Left unchecked it would route as though the real category were not there.
    """
    errors = []
    if "policy_categories" not in project:
        return errors

    declared = project["policy_categories"]
    if not isinstance(declared, list) or not declared:
        return [f"{path.name}: policy_categories is present but declares nothing; "
                "omit the field rather than declaring an empty list, because BINGO "
                "reads absence as a 'none' declaration and an empty list as neither"]

    for index, category in enumerate(declared):
        if not isinstance(category, str) or not category.strip():
            errors.append(f"{path.name}: policy_categories[{index}] is not a category id")

    if len(set(declared)) != len(declared):
        errors.append(f"{path.name}: policy_categories repeats a category")

    if "none" in declared and len(declared) > 1:
        others = sorted(c for c in declared if c != "none")
        errors.append(
            f"{path.name}: policy_categories declares 'none' alongside "
            f"{', '.join(others)}. 'none' means there is nothing to declare, so this "
            f"is two incompatible claims in one field")

    return errors


def check_made_part(path: Path, where: str, requirement: dict) -> list:
    """A made part is checked for shape only, never against owned machines.

    Projects are shareable; machines are personal. A project needing ASA is a
    perfectly valid project for someone with no ASA-capable printer -- that is
    a capability gap the advisor reports, not an error in the file. Validating
    against machines would make a project's validity depend on who is reading
    it.

    What is checked: a size that can be compared to a build volume, and a
    declared material. A made part with no material cannot be judged at all,
    and defaulting one would be inventing a design decision.
    """
    errors = []

    def bad(message: str) -> None:
        errors.append(f"{path.name}: {where}: {message}")

    if not MAKE_ID_RE.match(requirement.get("make", "")):
        bad(f"malformed make name '{requirement.get('make')}'")

    size = requirement.get("size_mm")
    if not isinstance(size, dict):
        bad("needs size_mm {x, y, z} in mm; without it there is nothing to "
            "compare against a build volume")
    else:
        for axis in ("x", "y", "z"):
            value = size.get(axis)
            if not isinstance(value, (int, float)) or value <= 0:
                bad(f"size_mm.{axis} must be a number > 0")

    if not requirement.get("material"):
        bad("needs a material: a made part with no material cannot be checked "
            "against a machine, and defaulting one would invent a design decision")

    floor = requirement.get("min_feature_mm")
    if floor is not None and (not isinstance(floor, (int, float)) or floor <= 0):
        bad("min_feature_mm must be a number > 0 when present; absent means "
            "unchecked, which is not the same as zero")
    return errors


# ---------------------------------------------------------------------------
# Schema version 1: the studio's project manifest (ADR-0008)
#
# A version 1 manifest is the shared project file of the electronics design
# studio (studio plan, section 7, C1). It is data: it holds no G-code, no
# binary, no script and no link other than a hash-pinned source reference,
# and it never holds a price. It is hostile until checked (T2):
#
# * a string that can reach a command line is a token checked against a
#   pattern, and a shell metacharacter in one is refused, never quoted
#   (SEC-12);
# * a path that climbs out of the project folder is refused, never cleaned;
# * every other string is display text, scanned for links, script tags,
#   G-code, encoded runs and invisible characters.
#
# The rules are tables. schema/project.v1.schema.json is generated from the
# same tables (`--write-v1-schema`) and a test holds the two together, so the
# file other tools read cannot drift from what is enforced here. What a JSON
# Schema cannot say (rules across fields, registry lookups, the content scan)
# is listed in V1_RULES_BEYOND_SCHEMA and written into the schema's
# description.
# ---------------------------------------------------------------------------

_SEGMENT = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_-])?"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_SEGMENT_RE = re.compile(_SEGMENT)
_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")

# Each pattern is matched whole; the schema file writes it between ^ and $.
V1_PATTERNS = {
    "id": r"[a-z0-9][a-z0-9-]{0,63}",
    # An OpenDesignCore model, spelled as that repository spells it: the name,
    # one slash, and a two-number version with no leading zero, so the string
    # is compared whole with what `list_models` returns (ADR-0010).
    "model_id": r"[a-z0-9][a-z0-9-]{0,63}/(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})",
    "part_id": r"(?:boards|electronic|mechanical|material)/[a-z0-9][a-z0-9._-]{0,63}",
    "capability": r"[a-z0-9][a-z0-9_]{0,63}",
    "name": r"[A-Za-z0-9](?:[A-Za-z0-9 ,.+_-]{0,78}[A-Za-z0-9.])?",
    "ref": r"[A-Za-z][A-Za-z0-9_]{0,15}",
    "endpoint": r"[A-Za-z][A-Za-z0-9_]{0,15}\.[A-Za-z0-9+][A-Za-z0-9_+-]{0,23}",
    "net": r"[A-Za-z0-9+][A-Za-z0-9_+.-]{0,31}",
    "secret_name": r"[A-Z][A-Z0-9_]{0,63}",
    "library_name": r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,62}[A-Za-z0-9])?",
    "version": r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}",
    "core": r"[a-z0-9][a-z0-9_-]{0,31}:[a-z0-9][a-z0-9_-]{0,31}",
    "part_number": r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}",
    "param_key": r"[a-z][a-z0-9_]{0,31}",
    "param_text": r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}",
    "policy_category": r"[a-z][a-z0-9-]{0,30}(?:\.[a-z0-9][a-z0-9-]{0,30}){0,3}",
    "sha256": r"[0-9a-f]{64}",
    "date": r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
    "path": rf"{_SEGMENT}(?:/{_SEGMENT}){{0,7}}",
    "source_url": rf"https://{_LABEL}(?:\.{_LABEL})+(?::[0-9]{{1,5}})?(?:/[A-Za-z0-9._+-]+)*",
}
V1_MAX_LENGTH = {"path": 255, "source_url": 300}
V1_RE = {name: re.compile(pattern) for name, pattern in V1_PATTERNS.items()}

V1_ENUMS = {
    "rung": (1, 2, 3, 4),
    "trust": ("catalogue", "user-defined", "imported"),
    "difficulty": ("beginner", "intermediate", "advanced"),
    "hint_kind": ("maker-part-number", "listing-name"),
    "check_kind": ("presence", "orientation", "polarity", "seating", "reference", "reading"),
    "pass_rule": ("user-confirms", "in-range"),
    "quantity": ("voltage", "current", "resistance"),
    "unit": ("V", "mA", "ohm"),
    "hazard_kind": ("heat", "fumes", "sharp", "battery", "electrical", "mains",
                    "moving-parts", "chemical"),
    "hazard_level": ("low", "medium", "high"),
    "safety_level": ("none", "low", "medium", "high"),
    "supply": ("usb", "battery", "dc-adapter", "bench-supply", "mains"),
    "framework": ("arduino",),
    "flash_method": ("usb-serial",),
    "firmware_test_kind": ("boot-banner", "bus-scan", "reading"),
}
UNIT_FOR_QUANTITY = {"voltage": "V", "current": "mA", "resistance": "ohm"}
SAFETY_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3}
# "The guided tiers contain no mains wiring at all" (studio plan, section 12).
# The plan does not number the guided tiers, so the rule is read fail-closed:
# both rungs that guide the user, 1 and 2, are guided (ADR-0008).
GUIDED_RUNGS = (1, 2)

V1_TEXT_LIMITS = {"text": 2000, "short_text": 200}
V1_SCALARS = (*V1_TEXT_LIMITS, "count", "whole", "positive", "nonnegative", "number",
              "boolean", "params", "version_one")

# Each object field is (kind, nullable). Every field is written out in every
# object, null where nullable allows, so "not stated" is visible and never a
# silent default. A requirement is the exception (V1_OPTIONAL_KEYS): it keeps
# the version 0 shape and holds only the keys that apply to it, none null.
V1_OBJECTS = {
    "manifest": {
        "schema_version": ("version_one", False),
        "id": ("id", False),
        "name": ("name", False),
        "description": ("text", False),
        "rung": ("enum:rung", False),
        "trust": ("enum:trust", False),
        "difficulty": ("enum:difficulty", True),
        "policy_categories": (("list", "policy_category"), True),
        "requires": (("list", "requirement"), False),
        "related_designs": (("list", "short_text"), True),
        "provenance": ("provenance", True),
        "bom": (("list", "bom_line"), True),
        "printed_parts": (("list", "printed_part"), True),
        "tools": (("list", "id"), True),
        "skills": (("list", "id"), True),
        "wiring": (("list", "wire"), True),
        "steps": (("list", "step"), True),
        "firmware": ("firmware", True),
        "power": ("power", True),
        "safety": ("safety", True),
        "deploy": ("deploy", True),
    },
    "requirement": {
        "part_id": ("part_id", False),
        "capability": ("capability", False),
        "make": ("id", False),
        "size_mm": ("size_mm", False),
        "material": ("id", False),
        "min_feature_mm": ("positive", False),
        "qty": ("count", False),
        "note": ("text", False),
    },
    "size_mm": {"x": ("positive", False), "y": ("positive", False), "z": ("positive", False)},
    "provenance": {
        "source": ("source_ref", True),
        "derived_from": (("list", "derived_from"), True),
    },
    "source_ref": {"url": ("source_url", False), "sha256": ("sha256", False)},
    "derived_from": {"project": ("id", False), "sha256": ("sha256", False)},
    "bom_line": {
        "ref": ("ref", False),
        "part_id": ("part_id", False),
        "qty": ("count", False),
        "role": ("id", True),
        "alternates": (("list", "part_id"), True),
        "distributor_hints": (("list", "distributor_hint"), True),
        "optional": ("boolean", False),
    },
    "distributor_hint": {
        "source": ("id", False),
        "kind": ("enum:hint_kind", False),
        "value": ("short_text", False),
        "checked_on": ("date", False),
        "region": ("id", True),
        "lead_time_days": ("whole", True),
    },
    "printed_part": {
        "ref": ("ref", False),
        "model": ("model_id", True),
        "params": ("params", True),
        "file": ("printed_file", True),
        "material": ("id", True),
        "fit_critical": (("list", "id"), True),
    },
    "printed_file": {"path": ("path:printed", False), "sha256": ("sha256", False)},
    "picture": {"path": ("path:picture", False), "sha256": ("sha256", False)},
    "wire": {"net": ("net", False), "from": ("endpoint", False), "to": ("endpoint", False)},
    "step": {
        "n": ("count", False),
        "text": ("text", False),
        "parts": (("list", "ref"), True),
        "tools": (("list", "id"), True),
        "pictures": (("list", "picture"), True),
        "check": ("check", False),
        "hazards": (("list0", "hazard"), False),
        "reading": ("reading", True),
    },
    "check": {
        "kind": ("enum:check_kind", False),
        "against": ("id", True),
        "pass": ("enum:pass_rule", False),
    },
    "reading": {
        "quantity": ("enum:quantity", False),
        "unit": ("enum:unit", False),
        "min": ("number", False),
        "max": ("number", False),
    },
    "hazard": {"kind": ("enum:hazard_kind", False), "level": ("enum:hazard_level", False)},
    "firmware": {
        "source": ("source_ref", True),
        "framework": ("enum:framework", False),
        "board": ("ref", False),
        "sketch": ("path:sketch", False),
        "core": ("firmware_core", False),
        "libraries": (("list", "library"), True),
        "secrets": (("list", "secret_name"), True),
        "flash_method": ("enum:flash_method", False),
        "tests": (("list", "firmware_test"), True),
    },
    "firmware_core": {"name": ("core", False), "version": ("version", False)},
    "library": {"name": ("library_name", False), "version": ("version", False)},
    "firmware_test": {
        "kind": ("enum:firmware_test_kind", False),
        "expect": ("short_text", False),
    },
    "power": {
        "supply": ("enum:supply", False),
        "voltage_v": ("positive", False),
        "current_ma": ("range", True),
    },
    "range": {"min": ("nonnegative", False), "max": ("nonnegative", False)},
    "safety": {"level": ("enum:safety_level", False), "hazards": (("list0", "hazard"), False)},
    "deploy": {
        "mounting": ("text", True),
        "soak_hours": ("count", True),
        "reference_check": ("text", True),
    },
}
V1_OPTIONAL_KEYS = {"requirement"}

# A path names a file inside the project folder, of a type its use allows
# (exact and lowercase). "" stands for a last segment with no extension: a
# sketch is an Arduino sketch folder or its .ino file. Where firmware.source is
# null, the sketch is a name instead (ADR-0039): firmware_rules holds that.
V1_PATH_USES = {
    "printed": (("stl", "3mf", "step", "stp"),
                "a printed part's file ends in .stl, .3mf, .step or .stp"),
    "picture": (("png", "jpg", "jpeg", "webp"),
                "a picture ends in .png, .jpg, .jpeg or .webp"),
    "sketch": (("", "ino"),
               "a sketch is a sketch folder (no extension) or a .ino file"),
}
# Refused wherever they appear in a file name, in any case, so that
# plate.gcode.3mf is caught as the G-code it is (C1).
REFUSED_EXTENSIONS = {
    "G-code": frozenset("gcode gco g gc nc ngc bgcode gx".split()),
    "a script": frozenset((
        "sh bash zsh ps1 psm1 psd1 bat cmd py pyw js mjs cjs jse vbs vbe wsf wsh hta "
        "pl rb lua php applescript scpt command reg lnk url desktop").split()),
    "an executable or a firmware image": frozenset((
        "exe dll bin hex elf uf2 so dylib msi msix appx com scr jar apk deb rpm dmg "
        "pkg app sys cpl ocx").split()),
}
WINDOWS_DEVICES = frozenset(
    ["con", "prn", "aux", "nul"] + [f"{port}{n}" for port in ("com", "lpt") for n in range(10)])
# What sh, cmd.exe or PowerShell gives a meaning to. Arguments are passed to a
# program as a list, never through a shell; these are refused anyway, so that
# a slip in that rule is not an injection (SEC-12).
SHELL_METACHARACTERS = frozenset(";&|`$<>(){}[]*?!\\\"'#~%^\n\r\t")
PRICE_KEY_RE = re.compile(r"(?:unit_)?(?:price|cost)s?(?:_[a-z]+)?|currency|msrp")
FLASH_KEYS = frozenset((
    "port upload_port serial_port fqbn build_property build_properties additional_urls "
    "board_manager_url board_manager_urls upload_command flash_command command cmd "
    "args arguments").split())
MAINS_NET_RE = re.compile(
    r"(?i).*mains.*|line|neutral|live|hot|ac[_-]?(?:l|n|line|live|neutral|hot|in)"
    r"|(?:[1-9][0-9]{2}[_-]?)?v[_-]?ac")

# The content scan. Every quantifier is bounded, so a hostile string costs
# time in proportion to its length and no more.
CONTROL_RE = re.compile(
    r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e"
    r"\u2060-\u2069\ufe00-\ufe0f\ufeff\ufff9-\ufffb\ufffe\uffff\ud800-\udfff"
    r"\U000e0000-\U000e007f\U000e0100-\U000e01ef]")
LINK_RE = re.compile(
    r"(?i)(?:\b[a-z][a-z0-9+.-]{0,31}://|\bwww\.|\b(?:javascript|vbscript|mailto):"
    r"|\bdata:[a-z]{1,31}/|\bfile:/)")
SCRIPT_TAG_RE = re.compile(r"(?i)<\s{0,31}script\b")
GCODE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:[Gg]0{0,4}[0-9]{1,2}(?:\.[0-9])?[ \t]{1,8}[XYZEFxyzef]-?[0-9.]"
    r"|[Mm]1(?:04|09|40|90)[ \t]{1,8}[SRsr]-?[0-9])")
BLOB_RE = re.compile(r"[A-Za-z0-9+/=]{120,}")
V1_URL_FIELDS = frozenset({"provenance.source.url", "firmware.source.url"})
V1_MAX_DEPTH = 32

V1_RULES_BEYOND_SCHEMA = (
    "The id is the file name without .json.",
    "A project whose trust is not catalogue carries a person's refusal-category "
    "declaration: the categories that apply, or [\"none\"] when none does; \"none\" "
    "stands alone, nothing repeats, and the ids are checked for shape only (ADR-0007).",
    "Each requirement has exactly one of part_id, capability and make; size_mm, "
    "material and min_feature_mm belong to make, which needs size_mm and material; "
    "part ids and capabilities resolve in the parts registry.",
    "Refs are unique across bom and printed_parts. Bom part ids and alternates "
    "resolve; an alternate is not its own line's part and does not repeat; a "
    "maker-part-number hint's value matches the part_number pattern.",
    "A bom line that is not optional is named in requires, by its part or by a "
    "capability its part provides (ADR-0021).",
    "When bom is a list with lines, each part requires names by part_id has a bom "
    "line (an alternate is not one), and the qty of its lines that are not optional "
    "adds up to exactly the qty of its requirements, a missing qty counting 1; "
    "nothing is compared while a bom line or such a requirement is malformed (ADR-0022).",
    "A printed part has exactly one of model and file, and params only with a model. "
    "A model is named by its OpenDesignCore id, name/version, and a name without a "
    "version is refused; the id is checked for shape only, not against OpenDesignCore "
    "(ADR-0010).",
    "A wire's ends are pins of bom parts and differ; no wire repeats; a pin is on one net.",
    "Where a bom part's record lists its pins, a wire end on that part names one of them, "
    "exactly; an end on a part whose record lists none is counted as unchecked, not "
    "refused. Where the record says its list leaves pins out, an end it does not name "
    "is counted as unlisted, and refused only where its name differs from a listed one "
    "in case alone (ADR-0042).",
    "Steps are numbered from 1 in order; their parts are refs and their tools are in "
    "tools; a reading check has a reading and passes in-range, and any other check "
    "passes user-confirms with no reading; a reading's unit fits its quantity and its "
    "min is not above its max.",
    "safety.level is at least the highest hazard level anywhere in the manifest, and a "
    "manifest with steps has a safety block; current_ma.min is not above its max.",
    "firmware.board is a bom ref whose part is a board (boards/); library names "
    "(ignoring case) and secret names do not repeat.",
    "With a null firmware.source, firmware.sketch is the name of a sketch Accelerapp "
    "carries, with no '/' and no extension; the name is checked for shape only, not "
    "against Accelerapp (ADR-0039).",
    "Rungs 1 and 2, the guided tiers, have no mains: no mains supply, no mains hazard "
    "and no mains-named net. At rungs 3 and 4, mains is declared as a mains hazard in "
    "safety.hazards.",
    "A string that can reach a command line holds no shell metacharacter and does not "
    "start with '-'.",
    "A path is relative, does not climb out with '..', uses '/', and has no empty or "
    "'.' segment, no Windows device name, and no G-code, script or executable "
    "extension anywhere in it.",
    "A source URL has no user information, query, fragment or percent-encoding, names "
    "its host rather than a number, and has no '.' or '..' segment and no G-code, "
    "script or executable extension.",
    "No string holds a link (other than the two source URLs), a script tag, G-code, a "
    "long encoded run, or an invisible or control character; no object repeats a key; "
    "nothing nests more than 32 levels deep.",
    "Whole numbers are written without a fraction, a boolean is never a number, and a "
    "date is a day on the calendar.",
    "Text fields are display text and never reach a command line.",
)


def _parse_json(text: str) -> tuple:
    """Parse a text, noting every key that appears twice in one object.

    `json` keeps the last of two equal keys without a word, while a person
    reading the file sees the first, so such a file says two things. Keys
    doubled in the top-level object come back apart, because the version
    switch needs them before it knows which version's rules apply.
    """
    doubled_per_object = []

    def pairs_hook(pairs):
        found, doubled = set(), set()
        for key, _ in pairs:
            (doubled if key in found else found).add(key)
        doubled_per_object.append(doubled)
        return dict(pairs)

    document = json.loads(text, object_pairs_hook=pairs_hook)
    duplicates = sorted({key for doubled in doubled_per_object for key in doubled})
    # The parser finishes the top-level object last.
    top = doubled_per_object[-1] if isinstance(document, dict) else set()
    return document, duplicates, top


def _read_json(path: Path) -> tuple:
    """Parse a file as `_parse_json` parses a text."""
    return _parse_json(path.read_text(encoding="utf-8"))


def _json_type(value) -> str:
    """The JSON type of a parsed value, as a message names it."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    return "an array" if isinstance(value, list) else "an object"


def _shown(value) -> str:
    """A value as a message quotes it: JSON, ASCII only, at most 60 characters.

    ASCII, so a message cannot carry the invisible or reordering characters
    it reports; short, so a hostile file cannot flood the output through its
    own error messages.
    """
    if isinstance(value, (list, dict)):
        return _json_type(value)
    text = json.dumps(value, ensure_ascii=True)
    return text if len(text) <= 60 else text[:57] + "..."


def _join(where: str, key) -> str:
    """Where `key` is inside `where`, in the form messages use."""
    if isinstance(key, str) and _KEY_RE.fullmatch(key):
        return f"{where}.{key}" if where else key
    return f"{where}[{_shown(key)}]"


def _repeats(items) -> list:
    """The strings that occur more than once in `items`, sorted."""
    seen, doubled = set(), set()
    for item in items:
        if isinstance(item, str):
            (doubled if item in seen else seen).add(item)
    return sorted(doubled)


def _listed(values) -> str:
    return ", ".join(_shown(value) for value in values)


def _finite_number(value) -> bool:
    """A finite JSON number. A boolean is not a number here, though Python says it is."""
    return type(value) is int or (type(value) is float and math.isfinite(value))


# What a requirement by part_id never has: the other kinds, and a made part's fields.
_NOT_A_PART_FIELD = frozenset({"capability", "make", "size_mm", "material", "min_feature_mm"})


def _is_count(value) -> bool:
    """A whole count of at least one, as the "count" kind takes it; a boolean is not one."""
    return type(value) is int and value >= 1


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _metacharacter_problem(value: str):
    found = sorted({character for character in value if character in SHELL_METACHARACTERS})
    if not found:
        return None
    return (f"{_shown(value)} contains the shell metacharacter(s) {json.dumps(''.join(found))}; "
            "this field can reach a command line, so it is refused rather than quoted (SEC-12)")


def _refused_extension(name: str):
    """(extension, what it marks) for the first refused extension in a file name, else None."""
    for part in name.lower().split(".")[1:]:
        for marks, extensions in REFUSED_EXTENSIONS.items():
            if part in extensions:
                return part, marks
    return None


class _ManifestV1:
    """One version 1 manifest: its structure, then rules across fields, then a content scan.

    Type errors are reported once, by the structure walk; the later passes
    skip a value of the wrong type rather than report it again or crash on it.
    """

    # The tables the structure walk reads. A machine record's walk (_MachineV1)
    # is this one over the machine tables.
    objects = V1_OBJECTS
    optional_keys = V1_OPTIONAL_KEYS
    enums = V1_ENUMS
    text_limits = V1_TEXT_LIMITS
    scalars = V1_SCALARS
    patterns = V1_PATTERNS
    regexes = V1_RE
    # What a message calls the document being checked.
    noun = "manifest"
    a_noun = "a manifest"

    def __init__(self, path: Path, ids: set, capabilities: set):
        self.path = path
        self.ids = ids
        self.capabilities = capabilities
        self.errors = []
        self.pins = {}
        self.pin_counts = {key: 0 for key in WIRE_END_COUNTS}

    def bad(self, where: str, message: str) -> None:
        self.errors.append(f"{self.path.name}: {where or f'({self.noun})'}: {message}")

    def refused(self, where: str) -> bool:
        """Whether the value at `where` already has an error of its own."""
        return any(e.startswith(f"{self.path.name}: {where}: ") for e in self.errors)

    # -- structure ------------------------------------------------------------

    def value(self, where: str, value, kind) -> None:
        if isinstance(kind, tuple):
            self.array(where, value, kind[1])
        elif kind in self.objects:
            self.obj(where, value, kind)
        elif kind.startswith("enum:"):
            self.enum(where, value, kind[len("enum:"):])
        elif kind.startswith("path:"):
            self.path_in_project(where, value, kind[len("path:"):])
        elif kind in self.scalars:
            self.scalar(where, value, kind)
        else:
            self.token(where, value, kind)

    def obj(self, where: str, value, name: str) -> None:
        if not isinstance(value, dict):
            self.bad(where, f"is {_json_type(value)}, not an object")
            return
        fields = self.objects[name]
        for key in value:
            if key not in fields:
                self.unknown_field(where, key)
        for key, (kind, nullable) in fields.items():
            if key not in value:
                if name not in self.optional_keys:
                    self.bad(where, f"missing field {_shown(key)}; version 1 writes every "
                             "field out, null where the field allows it")
                continue
            at, item = _join(where, key), value[key]
            if item is None:
                if not nullable:
                    self.bad(at, "must not be null")
            elif item == [] and isinstance(kind, tuple) and kind[0] == "list":
                self.bad(at, "is an empty array; " + (
                    "write null when there is nothing to list" if nullable
                    else "it needs at least one entry"))
            else:
                self.value(at, item, kind)

    def unknown_field(self, where: str, key: str) -> None:
        plain = key.lower().replace("-", "_")
        if PRICE_KEY_RE.fullmatch(plain):
            reason = "a manifest never stores a price (C1)"
        elif plain in FLASH_KEYS:
            reason = ("the flash command takes its port from the connected device and its "
                      "board from the registry, never from the manifest (SEC-12)")
        else:
            reason = "version 1 objects are closed, so a new field needs a new schema version"
        self.bad(where, f"unknown field {_shown(key)}; {reason}")

    def array(self, where: str, value, item_kind) -> None:
        if not isinstance(value, list):
            self.bad(where, f"is {_json_type(value)}, not an array")
            return
        for index, item in enumerate(value):
            if item is None:
                self.bad(f"{where}[{index}]", "must not be null")
            else:
                self.value(f"{where}[{index}]", item, item_kind)

    def enum(self, where: str, value, name: str) -> None:
        allowed = self.enums[name]
        # Compared with the type, because in Python True == 1 and 1.0 == 1.
        if not any(type(value) is type(option) and value == option for option in allowed):
            self.bad(where, f"{_shown(value)} is not one of {_listed(allowed)}")

    def scalar(self, where: str, value, kind: str) -> None:
        if kind in self.text_limits:
            limit = self.text_limits[kind]
            if not isinstance(value, str):
                self.bad(where, f"is {_json_type(value)}, not a string")
            elif not value.strip():
                self.bad(where, "is blank; say something, or write null where the field allows it")
            elif len(value) > limit:
                self.bad(where, f"is {len(value)} characters long; the limit is {limit}")
        elif kind == "boolean":
            if type(value) is not bool:
                self.bad(where, f"is {_json_type(value)}, not true or false")
        elif kind == "params":
            self.params(where, value)
        elif kind == "version_one":
            if not (type(value) is int and value == 1):
                self.bad(where, f"is {_shown(value)}, not 1")
        else:
            self.number(where, value, kind)

    def number(self, where: str, value, kind: str) -> None:
        if type(value) not in (int, float):
            self.bad(where, f"is {_json_type(value)}, not a number")
        elif not _finite_number(value):
            self.bad(where, f"is {_shown(value)}, not a finite number")
        elif kind in ("count", "whole") and type(value) is not int:
            self.bad(where, f"is {_shown(value)}; write a whole number, without a fraction")
        elif kind == "count" and value < 1:
            self.bad(where, f"is {_shown(value)}; it must be 1 or more")
        elif kind in ("whole", "nonnegative") and value < 0:
            self.bad(where, f"is {_shown(value)}; it must be 0 or more")
        elif kind == "positive" and value <= 0:
            self.bad(where, f"is {_shown(value)}; it must be greater than 0")

    def params(self, where: str, value) -> None:
        """A generated model's parameters: short token keys; true, false, numbers or tokens."""
        if not isinstance(value, dict):
            self.bad(where, f"is {_json_type(value)}, not an object")
            return
        if len(value) > 32:
            self.bad(where, f"has {len(value)} entries; the limit is 32")
        for key, item in value.items():
            self.token(where, key, "param_key")
            at = _join(where, key)
            if type(item) is bool:
                continue
            if type(item) in (int, float):
                if not _finite_number(item):
                    self.bad(at, f"is {_shown(item)}, not a finite number")
            elif isinstance(item, str):
                self.token(at, item, "param_text")
            else:
                self.bad(at, f"is {_json_type(item)}; a parameter is true or false, a "
                         "number, or a short token")

    def token(self, where: str, value, name: str) -> bool:
        """A string that can reach a command line: refused unless it fits its pattern."""
        if not isinstance(value, str):
            self.bad(where, f"is {_json_type(value)}, not a string")
            return False
        if name == "source_url" and not self.source_url(where, value):
            return False
        problem = _metacharacter_problem(value)
        if problem is None and value.startswith("-"):
            problem = f"{_shown(value)} starts with '-', which a command line reads as an option"
        if problem is None and not self.regexes[name].fullmatch(value):
            problem = (f"{_shown(value)} does not match the {name} pattern "
                       f"^{self.patterns[name]}$")
        if problem is None and name == "date":
            try:
                date.fromisoformat(value)
            except ValueError:
                problem = f"{_shown(value)} is not a date on the calendar"
        if problem is not None:
            self.bad(where, problem)
        return problem is None

    def source_url(self, where: str, value: str) -> bool:
        """The one link a manifest may hold: https, one file, pinned by its sha256."""
        rest = value[len("https://"):]
        host, _, file_path = rest.partition("/")
        host_name, _, port = host.partition(":")
        segments = file_path.split("/") if file_path else []
        refused = _refused_extension(segments[-1]) if segments else None
        if len(value) > V1_MAX_LENGTH["source_url"]:
            reason = f"is longer than {V1_MAX_LENGTH['source_url']} characters"
        elif value[:7].lower() == "http://":
            reason = "is plain http; a source reference is fetched over https only"
        elif value[:8].lower() != "https://":
            reason = ("is not an https link; a source reference is the https address of "
                      "one file, pinned by its sha256")
        elif "@" in rest:
            reason = ("carries user information ('@'); a source reference names a host "
                      "and a file, never a login")
        elif "?" in rest or "#" in rest:
            reason = ("has a query or a fragment; a hash-pinned reference names one file, "
                      "with nothing appended")
        elif "%" in rest:
            reason = ("is percent-encoded; write the characters out, so the address is "
                      "checked as it will be read")
        # A host whose last label is a number is an IPv4 address to a URL
        # parser (0x7f.1 is 127.0.0.1), whatever its other labels say.
        elif host_name.startswith("[") or re.fullmatch(
                "[0-9]+|0[xX][0-9A-Fa-f]*", host_name.rsplit(".", 1)[-1]):
            reason = "names its host by number; a source reference names its host"
        elif port and not (re.fullmatch("[0-9]{1,5}", port) and 1 <= int(port) <= 65535):
            reason = "has a port outside 1 to 65535"
        elif any(segment in (".", "..") for segment in segments):
            reason = "has a '.' or '..' segment; a source reference names its file directly"
        elif refused:
            reason = (f"has the extension .{refused[0]}, which marks {refused[1]}; a manifest "
                      "holds no G-code, no binary and no script, and links to none (C1)")
        else:
            return True
        self.bad(where, f"{_shown(value)} {reason}")
        return False

    def path_in_project(self, where: str, value, use: str) -> None:
        """A relative path inside the project folder, to a file type its use allows.

        One error per path, at the first rule it breaks. A path that climbs out
        is refused, never cleaned (T2): cleaning guesses what was meant, and a
        guess is what an attacker writes for.
        """
        if not isinstance(value, str):
            self.bad(where, f"is {_json_type(value)}, not a string")
            return
        segments = value.split("/")
        allowed, rule = V1_PATH_USES[use]
        last = segments[-1]
        extension = last.rsplit(".", 1)[1] if "." in last else ""
        if not value:
            reason = "is empty"
        elif value[0] in "/\\~" or re.match(r"[A-Za-z]:", value):
            reason = "is absolute; a manifest path is relative to the project folder"
        elif "\\" in value:
            reason = "uses a backslash; manifest paths use '/' on every system"
        elif ".." in segments:
            reason = ("climbs out of the project folder with '..'; a path that climbs out "
                      "is refused, not cleaned (T2)")
        elif any(segment in ("", ".") for segment in segments):
            reason = "has an empty or '.' segment; write one name between each '/'"
        else:
            reason = None
        if reason is not None:
            self.bad(where, f"{_shown(value)} {reason}")
            return
        problem = _metacharacter_problem(value)
        if problem is not None:
            self.bad(where, problem)
            return
        dashed = next((s for s in segments if s.startswith("-")), None)
        odd = next((s for s in segments if not _SEGMENT_RE.fullmatch(s)), None)
        device = next((s for s in segments if s.split(".")[0].lower() in WINDOWS_DEVICES), None)
        refused = next((found for found in map(_refused_extension, segments) if found), None)
        if dashed is not None:
            reason = (f"has the segment {_shown(dashed)}, which starts with '-', which a "
                      "command line reads as an option")
        elif odd is not None:
            reason = (f"has the segment {_shown(odd)}, which does not match the path "
                      f"segment pattern ^{_SEGMENT}$")
        elif device is not None:
            reason = (f"has the segment {_shown(device)}, a Windows device name; a file by "
                      "that name cannot be written on Windows, and opening it opens the device")
        elif len(value) > V1_MAX_LENGTH["path"] or len(segments) > 8:
            reason = f"is longer than {V1_MAX_LENGTH['path']} characters or 8 segments"
        elif refused:
            reason = (f"has the extension .{refused[0]}, which marks {refused[1]}; a manifest "
                      "holds no G-code, no binary and no script (C1)")
        elif extension not in allowed:
            reason = f"is not allowed here: {rule}"
        else:
            return
        self.bad(where, f"{_shown(value)} {reason}")

    # -- rules across fields ----------------------------------------------------

    def cross_checks(self, m: dict) -> None:
        if isinstance(m.get("id"), str) and m["id"] != self.path.stem:
            self.bad("id", f"{_shown(m['id'])} does not match the file name "
                     f"{_shown(self.path.stem)}; the id is the file name without .json")
        self.declaration_rules(m)
        self.requirement_rules(m)
        bom_parts, printed = self.part_rules(m)
        self.bom_need_rules(m)
        self.bom_count_rules(m)
        self.wiring_rules(m, bom_parts, printed)
        self.step_rules(m, set(bom_parts) | printed)
        self.safety_rules(m)
        self.firmware_rules(m, bom_parts)
        self.mains_rules(m)

    def declaration_rules(self, m: dict) -> None:
        """A person declares the refusal categories of every project not from the catalogue.

        Null, like a missing field, means nobody said, so for a user-defined or
        imported project it is not taken as "none" (PD-5; studio plan, section
        15.1, house rule 12). Ids are checked for shape only (ADR-0007).
        """
        trust, declared = m.get("trust"), m.get("policy_categories")
        if declared is None and trust != "catalogue":
            if trust == "user-defined":
                who = "a user-defined project"
            elif trust == "imported":
                who = "an imported project"
            else:
                who = "a project not marked catalogue"
            self.bad("policy_categories", f"{who} needs a person's refusal-category "
                     "declaration: list the categories that apply, or [\"none\"] when none "
                     "does. Null, like a missing field, means nobody said, and the refusal "
                     "taxonomy applies to every user-defined and imported project (studio "
                     "plan, section 15.1, house rule 12)")
        if isinstance(declared, list):
            repeated = _repeats(declared)
            if repeated:
                self.bad("policy_categories", f"repeats {_listed(repeated)}")
            others = sorted({c for c in declared if isinstance(c, str) and c != "none"})
            if "none" in declared and others:
                self.bad("policy_categories", f"declares \"none\" alongside {_listed(others)}. "
                         "\"none\" means there is nothing to declare, so this is two "
                         "incompatible claims in one field")

    def requirement_rules(self, m: dict) -> None:
        for index, requirement in enumerate(_as_list(m.get("requires"))):
            if not isinstance(requirement, dict):
                continue
            where = f"requires[{index}]"
            kinds = [key for key in ("part_id", "capability", "make") if key in requirement]
            if len(kinds) != 1:
                self.bad(where, "needs exactly one of part_id, capability or make")
                continue
            made_only = [key for key in ("size_mm", "material", "min_feature_mm")
                         if key in requirement]
            if kinds[0] == "make":
                if "size_mm" not in requirement:
                    self.bad(where, "a made part needs size_mm {x, y, z} in mm; without it "
                             "there is nothing to compare against a build volume")
                if "material" not in requirement:
                    self.bad(where, "a made part needs a material: without one it cannot be "
                             "checked against a machine, and defaulting one would invent a "
                             "design decision")
            elif made_only:
                self.bad(where, f"has {', '.join(made_only)}, which only a made part (make) has")
            elif kinds[0] == "part_id":
                self.known_part(f"{where}.part_id", requirement["part_id"])
            else:
                capability = requirement["capability"]
                if (isinstance(capability, str) and V1_RE["capability"].fullmatch(capability)
                        and capability not in self.capabilities):
                    self.bad(f"{where}.capability", f"{_shown(capability)} is provided by no "
                             "registry part, so this project is unbuildable by construction")

    def known_part(self, where: str, part) -> None:
        if isinstance(part, str) and V1_RE["part_id"].fullmatch(part) and part not in self.ids:
            self.bad(where, f"{_shown(part)} is not in the registry: this reads as a permanent "
                     "gap and sends someone shopping for a part that does not exist under "
                     "that name")

    def part_rules(self, m: dict) -> tuple:
        """Refs, bom lines and printed parts. Returns {bom ref: part_id} and the printed refs."""
        bom_parts, printed, owner = {}, set(), {}
        for section in ("bom", "printed_parts"):
            for index, item in enumerate(_as_list(m.get(section))):
                ref = _as_dict(item).get("ref")
                if not (isinstance(ref, str) and V1_RE["ref"].fullmatch(ref)):
                    continue
                if ref in owner:
                    self.bad(f"{section}[{index}].ref", f"{_shown(ref)} is already the ref of "
                             f"{owner[ref]}; a ref names one thing")
                    continue
                owner[ref] = f"{section}[{index}]"
                if section == "bom":
                    bom_parts[ref] = item.get("part_id")
                else:
                    printed.add(ref)

        for index, line in enumerate(_as_list(m.get("bom"))):
            if not isinstance(line, dict):
                continue
            where = f"bom[{index}]"
            part = line.get("part_id")
            self.known_part(f"{where}.part_id", part)
            seen = set()
            for alt_index, alternate in enumerate(_as_list(line.get("alternates"))):
                if not isinstance(alternate, str):
                    continue
                at = f"{where}.alternates[{alt_index}]"
                if alternate == part:
                    self.bad(at, f"{_shown(alternate)} is the line's own part; an alternate is "
                             "a different part that does the same job")
                elif alternate in seen:
                    self.bad(at, f"{_shown(alternate)} is already an alternate on this line")
                else:
                    self.known_part(at, alternate)
                seen.add(alternate)
            for hint_index, hint in enumerate(_as_list(line.get("distributor_hints"))):
                hint = _as_dict(hint)
                # A maker's part number is a search term a tool may pass on; a
                # listing name is display text only.
                if hint.get("kind") == "maker-part-number" and isinstance(hint.get("value"), str):
                    self.token(f"{where}.distributor_hints[{hint_index}].value", hint["value"],
                               "part_number")

        for index, item in enumerate(_as_list(m.get("printed_parts"))):
            if not isinstance(item, dict):
                continue
            where = f"printed_parts[{index}]"
            has_model, has_file = item.get("model") is not None, item.get("file") is not None
            if has_model == has_file:
                self.bad(where, "needs exactly one of model (generated from params) and file "
                         "(a hash-pinned printable file)")
            if item.get("params") is not None and not has_model:
                self.bad(f"{where}.params", "parameters belong to a generated model; a file "
                         "is printed as it is")
            repeated = _repeats(_as_list(item.get("fit_critical")))
            if repeated:
                self.bad(f"{where}.fit_critical", f"repeats {_listed(repeated)}")

        for field in ("tools", "skills"):
            repeated = _repeats(_as_list(m.get(field)))
            if repeated:
                self.bad(field, f"repeats {_listed(repeated)}")
        return bom_parts, printed

    def bom_need_rules(self, m: dict) -> None:
        """A bom line that is not optional is a need, so requires names it (ADR-0021).

        requires is the list of needs and a bom line adds none (ADR-0009), so a
        required line requires leaves out is never counted, never short and never
        bought. It is named when requires lists its part, or a capability its
        part provides; an alternate does not name it.
        """
        requirements = [r for r in _as_list(m.get("requires")) if isinstance(r, dict)]
        # A field of the wrong type is refused by the structure check; it names nothing.
        named_parts = {r.get("part_id") for r in requirements
                       if isinstance(r.get("part_id"), str)}
        named_capabilities = {r.get("capability") for r in requirements
                              if isinstance(r.get("capability"), str)}
        for index, line in enumerate(_as_list(m.get("bom"))):
            if not isinstance(line, dict) or line.get("optional") is not False:
                continue
            part = line.get("part_id")
            if not (isinstance(part, str) and part in self.ids):
                continue  # an unknown or malformed part is already refused
            if part in named_parts or named_capabilities & self.provides.get(part, frozenset()):
                continue
            ref = line.get("ref")
            line_name = _shown(ref) if isinstance(ref, str) else "this line"
            self.bad(f"bom[{index}]", f"{line_name} ({_shown(part)}) is not optional, but "
                     "requires names neither the part nor a capability it provides, so the "
                     "have-and-need answer never counts it, never reports it short and never "
                     "buys it: name it in requires, or mark the line optional")

    def bom_count_rules(self, m: dict) -> None:
        """A part requires names has bom lines, and they hold the count it asks (ADR-0022).

        The have-and-need answer counts what requires asks for (a missing qty
        is 1, as the advisor reads it), and the bom says what the build takes.
        So the lines that are not optional hold exactly that count: a spare
        goes on an optional line that requires does not name, and an alternate
        is not a line. Lines of one part are summed, and so are requirements,
        and the two sums must be equal. Only a bom that is a list with lines is
        compared, and nothing is compared when a bom line is not an object or
        lacks a known part, a whole count of at least 1 or a true-or-false
        optional, or when a requirement naming a known part has a qty that is
        not such a count or a field only another kind has: that mistake's own
        error stands alone.
        """
        lines = m.get("bom")
        if not (isinstance(lines, list) and lines):
            return  # null lists nothing; an empty array is refused as one already
        listed, has_line = {}, set()
        for line in lines:
            if not isinstance(line, dict):
                return
            part, qty, optional = line.get("part_id"), line.get("qty"), line.get("optional")
            if not (isinstance(part, str) and part in self.ids and _is_count(qty)
                    and type(optional) is bool):
                return  # refused elsewhere; counting around it would add a second error
            has_line.add(part)
            if optional is False:
                listed[part] = listed.get(part, 0) + qty
        asked, first = {}, {}
        for index, requirement in enumerate(_as_list(m.get("requires"))):
            if not isinstance(requirement, dict):
                continue
            part, qty = requirement.get("part_id"), requirement.get("qty", 1)
            if not (isinstance(part, str) and part in self.ids):
                continue  # a capability or a made part has no line to count
            if not _is_count(qty) or set(requirement) & _NOT_A_PART_FIELD:
                return  # refused by requirement_rules or the structure check
            asked[part] = asked.get(part, 0) + qty
            first.setdefault(part, index)
        for part, index in first.items():
            where = f"requires[{index}]"
            if part not in has_line:
                self.bad(where, f"names {_shown(part)}, but the bom has no line for it (an "
                         "alternate is not a line), so the build's list never says where "
                         "it goes: add a bom line for it, or take it out of requires")
            elif listed.get(part, 0) != asked[part]:
                self.bad(where, f"asks for {asked[part]} of {_shown(part)}, but the bom's "
                         f"lines for it that are not optional hold {listed.get(part, 0)}, so "
                         "the have-and-need answer and the build disagree on how many: make "
                         "the counts equal, and put a spare on an optional line")

    def wiring_rules(self, m: dict, bom_parts: dict, printed: set) -> None:
        """Wires run between pins of bom parts, and a pin belongs to one net."""
        net_of, wires = {}, set()
        for index, wire in enumerate(_as_list(m.get("wiring"))):
            if not isinstance(wire, dict):
                continue
            where = f"wiring[{index}]"
            ends = []
            for side in ("from", "to"):
                end = wire.get(side)
                if not (isinstance(end, str) and V1_RE["endpoint"].fullmatch(end)):
                    continue
                ref = end.split(".", 1)[0]
                if ref in printed:
                    self.bad(f"{where}.{side}", f"{_shown(end)} names {ref}, a printed part, "
                             "which has no pins")
                elif ref not in bom_parts:
                    self.bad(f"{where}.{side}", f"{_shown(end)} names no bom line; a wire runs "
                             "between pins of parts in the bom")
                else:
                    self.pin_rule(f"{where}.{side}", end, bom_parts[ref])
                ends.append(end)
            net = wire.get("net")
            if len(ends) != 2 or not (isinstance(net, str) and V1_RE["net"].fullmatch(net)):
                continue
            if ends[0] == ends[1]:
                self.bad(where, f"runs from {ends[0]} to itself")
                continue
            key = (net, frozenset(ends))
            if key in wires:
                self.bad(where, f"repeats the wire from {ends[0]} to {ends[1]} on net {net}")
                continue
            wires.add(key)
            for end in ends:
                other = net_of.setdefault(end, net)
                if other != net:
                    self.bad(where, f"puts {end} on net {net}, but it is already on net "
                             f"{other}; a pin belongs to one net, so this wiring is a short")

    def pin_rule(self, where: str, end: str, part) -> None:
        """A wire end on a part whose record lists its pins names one of them (ADR-0023).

        A part whose record lists none is counted unchecked: its pins are
        unknown, and the check says so rather than guessing (plan row M4). A
        name that a partial list does not have is counted unlisted, unless
        refused_on_partial_list refuses it (ADR-0042). A refused end is
        counted as checked.
        """
        names = self.pins.get(part) if isinstance(part, str) else None
        pin = end.split(".", 1)[1]
        counted = wire_end_count(pin, names)
        self.pin_counts[counted] += 1
        if counted != "checked" or pin in names:
            return
        complete = getattr(names, "complete", True)
        listed = "its pins are " if complete else "its record names only some of its pins: "
        message = (f"{_shown(end)}: {_shown(part)} has no pin {_shown(pin)}; {listed}"
                   f"{_listed(names)}")
        same = [name for name in names if name.casefold() == pin.casefold()]
        if same:
            message += (f" (pin names match exactly; {_shown(same[0])} differs only in case"
                        + (")" if complete else
                           ", and no two pins of a part differ only in case)"))
        self.bad(where, message)

    def step_rules(self, m: dict, refs: set) -> None:
        tools = {tool for tool in _as_list(m.get("tools")) if isinstance(tool, str)}
        for index, step in enumerate(_as_list(m.get("steps"))):
            if not isinstance(step, dict):
                continue
            where = f"steps[{index}]"
            number = step.get("n")
            if type(number) is int and number != index + 1:
                self.bad(f"{where}.n", f"is {number}, but this is step {index + 1}; steps are "
                         "numbered from 1, in order")
            for part_index, ref in enumerate(_as_list(step.get("parts"))):
                if isinstance(ref, str) and V1_RE["ref"].fullmatch(ref) and ref not in refs:
                    self.bad(f"{where}.parts[{part_index}]", f"{_shown(ref)} names no bom line "
                             "or printed part")
            for tool_index, tool in enumerate(_as_list(step.get("tools"))):
                if isinstance(tool, str) and V1_RE["id"].fullmatch(tool) and tool not in tools:
                    self.bad(f"{where}.tools[{tool_index}]", f"{_shown(tool)} is not in the "
                             "project's tools; a step uses tools the project lists")
            repeated = _repeats(_as_dict(h).get("kind") for h in _as_list(step.get("hazards")))
            if repeated:
                self.bad(f"{where}.hazards", f"names {_listed(repeated)} more than once; give "
                         "each kind once, at its highest level")
            self.reading_rules(where, _as_dict(step.get("check")), step.get("reading"))

    def reading_rules(self, where: str, check: dict, reading) -> None:
        """A reading check carries the reading that passes it, and no other check has one."""
        kind, rule = check.get("kind"), check.get("pass")
        if kind == "reading":
            if reading is None:
                self.bad(f"{where}.reading", "a reading check needs its reading: the quantity, "
                         "the unit and the range that passes")
            if rule == "user-confirms":
                self.bad(f"{where}.check.pass", "a reading check passes when the reading is in "
                         "range (in-range)")
        elif isinstance(kind, str) and kind in V1_ENUMS["check_kind"]:
            if rule == "in-range":
                self.bad(f"{where}.check.pass", f"a {kind} check passes when the user confirms "
                         "it (user-confirms); only a reading has a range")
            if reading is not None:
                self.bad(f"{where}.reading", f"a {kind} check takes no reading; write null")
        if isinstance(reading, dict):
            quantity, unit = reading.get("quantity"), reading.get("unit")
            expected = UNIT_FOR_QUANTITY.get(quantity) if isinstance(quantity, str) else None
            if expected and isinstance(unit, str) and unit in V1_ENUMS["unit"] and unit != expected:
                self.bad(f"{where}.reading.unit", f"{_shown(unit)} is not the unit for "
                         f"{quantity}, which is read in {expected}")
            low, high = reading.get("min"), reading.get("max")
            if _finite_number(low) and _finite_number(high) and low > high:
                self.bad(f"{where}.reading", f"min {low} is above max {high}")

    @staticmethod
    def hazard_lists(m: dict) -> list:
        """Every hazard list in a manifest, with where it is."""
        lists = [("safety.hazards", _as_list(_as_dict(m.get("safety")).get("hazards")))]
        for index, step in enumerate(_as_list(m.get("steps"))):
            lists.append((f"steps[{index}].hazards", _as_list(_as_dict(step).get("hazards"))))
        return lists

    def safety_rules(self, m: dict) -> None:
        """The project's safety level is at least its highest hazard, wherever that is."""
        highest, at = 0, None
        for where, hazards in self.hazard_lists(m):
            for hazard_index, hazard in enumerate(hazards):
                level = _as_dict(hazard).get("level")
                if isinstance(level, str) and SAFETY_ORDER.get(level, 0) > highest:
                    highest, at = SAFETY_ORDER[level], f"{where}[{hazard_index}]"
        safety = m.get("safety")
        if isinstance(safety, dict):
            level = safety.get("level")
            if isinstance(level, str) and level in SAFETY_ORDER and SAFETY_ORDER[level] < highest:
                name = next(key for key, rank in SAFETY_ORDER.items() if rank == highest)
                self.bad("safety.level", f"is {_shown(level)}, below the {name} hazard at {at}; "
                         "a project's level is at least its highest hazard")
        elif safety is None and _as_list(m.get("steps")):
            self.bad("safety", "is null, but the project has steps; a project with steps "
                     "declares its safety: a level, and its hazards ([] when there are none)")
        power = _as_dict(_as_dict(m.get("power")).get("current_ma"))
        low, high = power.get("min"), power.get("max")
        if _finite_number(low) and _finite_number(high) and low > high:
            self.bad("power.current_ma", f"min {low} is above max {high}")

    def firmware_rules(self, m: dict, bom_parts: dict) -> None:
        firmware = m.get("firmware")
        if not isinstance(firmware, dict):
            return
        board = firmware.get("board")
        if isinstance(board, str) and V1_RE["ref"].fullmatch(board):
            part = bom_parts.get(board)
            if board not in bom_parts:
                self.bad("firmware.board", f"{_shown(board)} names no bom line; the firmware "
                         "runs on a board in the bom")
            elif not (isinstance(part, str) and part.startswith("boards/")):
                self.bad("firmware.board", f"{_shown(board)} is {_shown(part)}, which is not a "
                         "board (a boards/ part)")
        # Null, not missing: a missing key is refused as one. A value the path
        # rules refused keeps its one error.
        sketch = firmware.get("sketch")
        if (firmware.get("source", "missing") is None and isinstance(sketch, str)
                and ("/" in sketch or "." in sketch)
                and not self.refused("firmware.sketch")):
            self.bad("firmware.sketch", f"{_shown(sketch)} is not a bare name; with "
                     "firmware.source null the sketch is looked up by name, so it has no '/' "
                     "and no extension (ADR-0039)")
        names = (_as_dict(library).get("name") for library in _as_list(firmware.get("libraries")))
        repeated = _repeats(name.lower() for name in names if isinstance(name, str))
        if repeated:
            self.bad("firmware.libraries", f"names {_listed(repeated)} more than once (ignoring "
                     "case); a sketch builds against one version of each library")
        repeated = _repeats(_as_list(firmware.get("secrets")))
        if repeated:
            self.bad("firmware.secrets", f"repeats {_listed(repeated)}")

    def mains_rules(self, m: dict) -> None:
        """No mains in the guided tiers; at rungs 3 and 4, mains is declared.

        The signals are what the manifest declares (the supply, mains hazards)
        and what its nets are called. A rung that cannot be read is held to the
        guided rule.
        """
        signals = []
        if _as_dict(m.get("power")).get("supply") == "mains":
            signals.append("power.supply is \"mains\"")
        for where, hazards in self.hazard_lists(m):
            for hazard_index, hazard in enumerate(hazards):
                if _as_dict(hazard).get("kind") == "mains":
                    signals.append(f"{where}[{hazard_index}] is a mains hazard")
        for index, wire in enumerate(_as_list(m.get("wiring"))):
            net = _as_dict(wire).get("net")
            if isinstance(net, str) and MAINS_NET_RE.fullmatch(net):
                signals.append(f"wiring[{index}] is on net {_shown(net)}")
        if not signals:
            return
        listed = "; ".join(signals[:5])
        if len(signals) > 5:
            listed += f"; and {len(signals) - 5} more"
        rung = m.get("rung")
        if not (type(rung) is int and rung in V1_ENUMS["rung"] and rung not in GUIDED_RUNGS):
            if type(rung) is int and rung in GUIDED_RUNGS:
                tier = f"this is a rung {rung} project"
            else:
                tier = (f"this project's rung {_shown(rung)} cannot be read, so it is held to "
                        "the guided rule")
            self.bad("safety", "the guided tiers contain no mains wiring at all (studio plan, "
                     f"section 12); {tier}, and it has mains: {listed}")
        elif not any(_as_dict(hazard).get("kind") == "mains"
                     for hazard in _as_list(_as_dict(m.get("safety")).get("hazards"))):
            self.bad("safety.hazards", f"the project works with mains ({listed}) and declares "
                     "no mains hazard here; at rungs 3 and 4 mains is allowed, and declared")

    # -- the content scan -------------------------------------------------------

    def scan(self, document) -> None:
        """Every string, wherever it is: no link, script, G-code, blob or invisible character.

        Iterative and depth-capped, so a hostile file cannot make the check
        itself run out of stack or build ever-longer location strings.
        """
        stack = [("", document, 0)]
        while stack:
            where, value, depth = stack.pop()
            if depth > V1_MAX_DEPTH:
                self.bad(where, f"nests more than {V1_MAX_DEPTH} levels deep; {self.a_noun} is "
                         "a few levels deep, and the check stops here")
                return
            if isinstance(value, dict):
                stack.extend((_join(where, key), item, depth + 1)
                             for key, item in reversed(value.items()))
            elif isinstance(value, list):
                stack.extend((f"{where}[{index}]", value[index], depth + 1)
                             for index in range(len(value) - 1, -1, -1))
            elif isinstance(value, str):
                self.scan_text(where, value)

    def scan_text(self, where: str, text: str) -> None:
        # No field allows a longer string, so one is already refused; scanning
        # it would only let a hostile file spend the check's time.
        if len(text) > V1_TEXT_LIMITS["text"]:
            return
        found = CONTROL_RE.search(text)
        if found:
            self.bad(where, f"contains the invisible or control character "
                     f"U+{ord(found.group()):04X}; a manifest is read by people and by the "
                     "assistant, and a character neither can see can hide or reorder what "
                     "they read (T2)")
        if where not in V1_URL_FIELDS and LINK_RE.search(text):
            self.bad(where, "holds a link; a manifest holds no link other than a hash-pinned "
                     "source reference (C1)")
        if SCRIPT_TAG_RE.search(text):
            self.bad(where, "holds a script tag; a manifest holds no script (C1)")
        if GCODE_RE.search(text):
            self.bad(where, "holds G-code; a manifest holds no G-code (C1)")
        if BLOB_RE.search(text):
            self.bad(where, "holds a long encoded run; a manifest holds no binary (C1)")


def check_project_v1(path: Path, project: dict, duplicates: list, ids: set,
                     capabilities: set, provides: dict | None, pins: dict | None = None,
                     counts: dict | None = None) -> list:
    """Check a version 1 manifest: structure, rules across fields, then the content scan."""
    if provides is None:
        # Without it, a bom line met through a capability would be refused
        # for want of data, not for anything in the manifest.
        raise ValueError("a version 1 manifest is checked with provides: each part id "
                         "with the capabilities it provides (load_provides)")
    if pins is None:
        # Without it, every wire end would pass as unchecked, and a run that
        # forgot to load pins would read as a registry that lists none.
        raise ValueError("a version 1 manifest is checked with pins: each part id whose "
                         "record lists its pins, with their names (load_pins)")
    manifest = _ManifestV1(path, ids, capabilities)
    manifest.provides = provides
    manifest.pins = pins
    for key in duplicates:
        manifest.bad("(document)", f"the key {_shown(key)} appears twice in one object; a "
                     "reader sees the first value and the parser keeps the last, so the file "
                     "says two things")
    manifest.obj("", project, "manifest")
    manifest.cross_checks(project)
    manifest.scan(project)
    if counts is not None:
        for key, value in manifest.pin_counts.items():
            counts[key] = counts.get(key, 0) + value
    return manifest.errors


def _extension_pattern(use: str) -> str:
    """The schema's pattern for the file types a path use allows."""
    allowed = V1_PATH_USES[use][0]
    alternatives = ["(?:^|/)[^./]+$"] if "" in allowed else []
    alternatives.append(r"\.(?:" + "|".join(e for e in allowed if e) + ")$")
    return "|".join(alternatives)


def _schema_defs(objects: dict, optional_keys: set, patterns: dict, max_length: dict,
                 enums: dict, text_limits: dict) -> tuple:
    """The definitions a set of tables generates, and the function that adds one more."""
    defs = {}

    def put(name: str, schema: dict) -> None:
        if name in defs:
            raise ValueError(f"two version 1 definitions are named {name}")
        defs[name] = schema

    def of(kind) -> dict:
        if isinstance(kind, tuple):
            schema = {"type": "array", "items": of(kind[1])}
            if kind[0] == "list":
                schema["minItems"] = 1
            return schema
        if kind.startswith("path:"):
            return {"allOf": [{"$ref": "#/$defs/path"},
                              {"pattern": _extension_pattern(kind[len("path:"):])}]}
        return {"$ref": f"#/$defs/{kind.split(':', 1)[-1]}"}

    for name, fields in objects.items():
        properties = {
            key: {"anyOf": [of(kind), {"type": "null"}]} if nullable else of(kind)
            for key, (kind, nullable) in fields.items()
        }
        schema = {"type": "object", "properties": properties, "additionalProperties": False}
        if name not in optional_keys:
            schema["required"] = list(fields)
        put(name, schema)
    for name, pattern in patterns.items():
        schema = {"type": "string", "pattern": f"^{pattern}$"}
        if name in max_length:
            schema["maxLength"] = max_length[name]
        put(name, schema)
    for name, values in enums.items():
        put(name, {"enum": list(values)})
    for name, limit in text_limits.items():
        put(name, {"type": "string", "minLength": 1, "maxLength": limit, "pattern": r"\S"})
    return defs, put


def schema_v1_document() -> dict:
    """The JSON Schema for version 1, generated from the tables this script enforces."""
    defs, put = _schema_defs(V1_OBJECTS, V1_OPTIONAL_KEYS, V1_PATTERNS, V1_MAX_LENGTH,
                             V1_ENUMS, V1_TEXT_LIMITS)
    put("count", {"type": "integer", "minimum": 1})
    put("whole", {"type": "integer", "minimum": 0})
    put("positive", {"type": "number", "exclusiveMinimum": 0})
    put("nonnegative", {"type": "number", "minimum": 0})
    put("number", {"type": "number"})
    put("boolean", {"type": "boolean"})
    put("params", {
        "type": "object",
        "maxProperties": 32,
        "propertyNames": {"$ref": "#/$defs/param_key"},
        "additionalProperties": {"anyOf": [{"type": "boolean"}, {"type": "number"},
                                           {"$ref": "#/$defs/param_text"}]},
    })
    put("version_one", {"const": 1})
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "openbuildcore/project.v1.schema.json",
        "title": "OpenBuildCore project manifest, schema version 1",
        "$comment": ("Generated from the tables in scripts/validate.py by "
                     "`python scripts/validate.py --write-v1-schema`. Edit the tables, not "
                     "this file (ADR-0008)."),
        "description": ("A project manifest, version 1 (ADR-0008). This schema is the shape. "
                        "scripts/validate.py enforces it, and these rules beyond it: "
                        + " ".join(V1_RULES_BEYOND_SCHEMA)),
        "$ref": "#/$defs/manifest",
        "$defs": defs,
    }


def schema_v1_text() -> str:
    """The version 1 schema file's exact text."""
    return json.dumps(schema_v1_document(), indent=2, ensure_ascii=False) + "\n"


def check_axis_calibration(path: Path, where: str, machine: dict) -> list:
    """Axis calibration is optional to HAVE and strict once claimed.

    Absent means unknown, which downstream tooling treats as a reason not to
    write a material compensation into a slicer profile — not as a reason to
    refuse to measure. That distinction is the whole point: measuring an
    uncalibrated machine is useful, because the measurement is how you find
    out it is uncalibrated.

    What is refused is a half-made claim. A date with no residual, or a
    residual with no method, reads as "calibrated" to anything that checks and
    means nothing.
    """
    errors = []
    calibration = machine.get("axis_calibration")
    if calibration is None:
        return errors

    if not isinstance(calibration, dict):
        return [f"{path.name}: {where}: axis_calibration must be an object or absent"]

    for axis, entry in calibration.items():
        if axis not in ("x", "y", "z"):
            errors.append(f"{path.name}: {where}: axis_calibration has unknown axis '{axis}'")
            continue
        at = f"{where}: axis_calibration.{axis}"

        if not isinstance(entry, dict):
            errors.append(f"{path.name}: {at} must be an object")
            continue
        if not entry.get("verified_on"):
            errors.append(
                f"{path.name}: {at}: no verified_on. Calibration is perishable — belts "
                "stretch, pulleys creep — so an undated one is a claim nobody can check.")
        if not isinstance(entry.get("residual_pct"), (int, float)):
            errors.append(
                f"{path.name}: {at}: no residual_pct. Recording a calibration is a claim "
                "that a measurement happened, and a measurement has a result.")
        if not entry.get("how_measured"):
            errors.append(
                f"{path.name}: {at}: no how_measured. A residual with no method behind it "
                "is a number somebody could have typed.")
    return errors


# -- inventory -----------------------------------------------------------------
#
# Version 0 is a list of part ids and quantities. Version 1 (ADR-0015; the
# studio plan's contract C3) keeps the list and makes each line say how its
# part was identified, on what evidence, and how its count was arrived at. The
# file's own schema_version is the switch, as a manifest's is (ADR-0008): one
# file is read whole by one version's rules.

INVENTORY_VERSIONS = "0 and 1"

INVENTORY_V1_PATTERNS = {
    "id": V1_PATTERNS["id"],
    "part_id": V1_PATTERNS["part_id"],
    "sha256": V1_PATTERNS["sha256"],
    "decoder_name": V1_PATTERNS["library_name"],
    "version": V1_PATTERNS["version"],
    # RFC 3339 in UTC, to the second: one spelling for one moment.
    "instant": r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",
}
INVENTORY_V1_RE = {name: re.compile(pattern) for name, pattern in INVENTORY_V1_PATTERNS.items()}

INVENTORY_V1_ENUMS = {
    # The studio plan's three classes, spelled as section 9.2 spells them.
    "confidence": ("decoded_label", "inferred", "confirmed_by_user"),
    # Every line says how its count was arrived at; only the first is a count.
    "count_method":("counted-by-user", "read-from-label", "estimated-from-picture", "weighed"),
    # The plan's five machine tiers and a plain picture. A person's confirmation
    # is a confidence class and not a kind of evidence.
    "evidence_kind": ("distributor-label", "own-label", "module-match", "marking-ocr",
                      "lcr-measurement", "picture"),
}

# The one method that makes a count a count. Every other method is an estimate.
INVENTORY_V1_COUNTED = ("counted-by-user",)

def inventory_count_is_estimate(quantity: dict) -> bool:
    """Whether a valid version 1 quantity is an estimate and not a count."""
    return quantity["method"] not in INVENTORY_V1_COUNTED


# What an evidence entry of each kind cannot leave null: without these the
# entry names a kind and shows nothing for it.
INVENTORY_V1_EVIDENCE_NEEDS = {
    "distributor-label": ("decoder", "raw_value"),
    "own-label": ("decoder", "raw_value"),
    "module-match": ("image_sha256", "decoder"),
    "marking-ocr": ("image_sha256", "decoder", "raw_value"),
    "lcr-measurement": ("raw_value",),
    "picture": ("image_sha256",),
}

# The evidence a confidence class rests on (studio plan, section 9.2): a line
# of that class carries at least one entry of one of these kinds. A person's
# confirmation is the class itself and needs no entry.
INVENTORY_V1_CLASS_EVIDENCE = {
    "decoded_label": ("distributor-label",),
    "inferred": ("module-match", "marking-ocr", "lcr-measurement"),
}

# The evidence a count's method names as its source: a count read from a label
# with no label on the line was read from nothing.
INVENTORY_V1_METHOD_EVIDENCE = {
    "read-from-label": ("distributor-label",),
}

INVENTORY_V1_TEXT_LIMITS = {"short_text": 200, "text": 2000}
INVENTORY_V1_RAW_LIMIT = 1024
INVENTORY_V1_RAW_PATTERN = r"[ -~]+"
INVENTORY_V1_RAW_RE = re.compile(INVENTORY_V1_RAW_PATTERN)
INVENTORY_V1_RAW_WHERE_RE = re.compile(r"items\[[0-9]+\]\.evidence\[[0-9]+\]\.raw_value")
INVENTORY_V1_SCALARS = (*INVENTORY_V1_TEXT_LIMITS, "count", "boolean", "version_one", "raw")
# The most one line may hold, in either version. A reader adds the lines of a
# part, and a sum of bounded counts is a number every reader can print.
INVENTORY_MAX_COUNT = 1_000_000

# What a reader cannot see. The categories are Unicode's: control, format,
# surrogate, private use, unassigned, line separator, paragraph separator.
# They are read from the tables of the Python that runs the check: a code
# point those tables do not assign is refused, so a character Unicode adds
# later is refused by a Python that does not know it yet.
INVENTORY_V1_UNSEEN_CATEGORIES = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
# Characters outside those categories that draw as nothing or as a gap: the
# grapheme joiner, the Hangul fillers, two Khmer vowels, the Mongolian
# selectors, the blank braille cell, the variation selectors, the object
# replacement character, the Khitan filler, the null notehead, and the code
# points Unicode sets aside as ignorable. A combining mark is not here: a text
# of nothing but combining marks is accepted.
INVENTORY_V1_BLANK_RE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
    "\ufff0-\ufff8\ufffc\U00016fe4\U0001d159\U000e0000-\U000e0fff]")


def inventory_unseen(text: str):
    """A character in `text` that a reader cannot see, or None when all show.

    When a text holds several, which one comes back goes by kind and not by
    position. A line break counts: every text in an inventory is one line. A
    space separator (a no-break or an ideographic space, say) does not; the
    zero-width space does, as a format character.
    """
    found = CONTROL_RE.search(text) or INVENTORY_V1_BLANK_RE.search(text)
    if found:
        return found.group()
    if "\n" in text:
        return "\n"
    if text.isascii():
        return None
    return next((char for char in text
                 if unicodedata.category(char) in INVENTORY_V1_UNSEEN_CATEGORIES), None)


INVENTORY_V1_OBJECTS = {
    "inventory": {
        "schema_version": ("version_one", False),
        "owner": ("short_text", True),
        "note": ("text", True),
        "items": (("list", "item"), True),
    },
    "item": {
        "item_id": ("id", False),
        "part_id": ("part_id", True),
        "candidates": (("list", "part_id"), True),
        "confidence": ("enum:confidence", True),
        "bin": ("boolean", False),
        "quantity": ("quantity", False),
        "location": ("short_text", True),
        "evidence": (("list", "evidence"), True),
        "history": (("list", "event"), True),
        "note": ("text", True),
    },
    "quantity": {
        "count": ("count", False),
        "method": ("enum:count_method", False),
    },
    "evidence": {
        "kind": ("enum:evidence_kind", False),
        "image_sha256": ("sha256", True),
        "scan_record": ("scan_record", True),
        "decoder": ("decoder", True),
        "raw_value": ("raw", True),
    },
    "scan_record": {
        "id": ("id", False),
        "sha256": ("sha256", False),
    },
    "decoder": {
        "name": ("decoder_name", False),
        "version": ("version", False),
    },
    "event": {
        "at": ("instant", False),
        "what": ("short_text", False),
    },
}
INVENTORY_V1_OPTIONAL_KEYS = frozenset()

INVENTORY_V1_MEANINGS = (
    "An item is one line: one part, or one unidentified thing, in one place. Two bags of "
    "one part are two lines, so item_id names the line and part_id does not.",
    "part_id null is an unidentified line: candidates lists what it might be, and it has "
    "no confidence class because nothing has been claimed.",
    "confidence says how the part was identified (studio plan, section 9.2): "
    "decoded_label from a distributor's label, inferred from a module's look, a marking "
    "or a measurement, confirmed_by_user because a person said so.",
    "quantity.count is how many are held now, and quantity.method is how that number was "
    "arrived at. Only counted-by-user is a count; every other method is an estimate.",
    "bin true is a container of like parts held as one line.",
    "An evidence entry is one observation: its kind, the SHA-256 of the image it was read "
    "from, the scan record it belongs to (by id and SHA-256), the decoder that read it "
    "(name and version), and the raw value exactly as the decoder gave it.",
    "raw_value is quoted from the world, not written by the owner: it is kept as evidence "
    "and nothing follows or runs it. A decoder that reads something other than printable "
    "ASCII is expected to write it in a visible form of its own; nothing here can check "
    "which form it chose.",
    "history is what happened to the line, oldest first; at is a time in UTC.",
)

INVENTORY_V1_RULES_BEYOND_SCHEMA = (
    "An item_id is used once in a file, and no key appears twice in one object.",
    "A part_id, and every candidate, is a part in the registry.",
    "A line with a part_id has a confidence class and no candidates; a line without one "
    "has no confidence class. candidates names nothing twice.",
    "A decoded_label line carries distributor-label evidence, and an inferred line "
    "carries module-match, marking-ocr or lcr-measurement evidence. confirmed_by_user "
    "needs none: the class is the person's word. A count read from a label is on a line "
    "that carries distributor-label evidence.",
    "An evidence entry shows what its kind rests on: a label its decoder and raw value, a "
    "module match its image and decoder, a marking its image, decoder and raw value, a "
    "measurement its raw value, a picture its image.",
    "A time is a real moment, and history does not run backwards.",
    "A raw value is 1 to 1024 printable ASCII characters.",
    "No string holds a character on the validator's list of what a reader cannot see: a "
    "line break, a control, format, surrogate or private-use character, a code point "
    "Unicode has not assigned, a line or paragraph separator, or a blank filler. The list "
    "is not all of Unicode: a combining mark with nothing under it is allowed, and so is "
    "a space that has a width.",
    "No string but a raw value holds a script tag, or a link in one of the forms the "
    "validator knows: a scheme followed by ://, a start of www., or javascript:, "
    "vbscript:, mailto:, data: with a media type, or file:/. A bare host name is not "
    "recognised as a link.",
    "Nothing nests more than 32 levels deep.",
    "Whole numbers are written without a fraction, and a boolean is never a number.",
)


class _InventoryV1(_ManifestV1):
    """One version 1 inventory: the structure walk, the rules across fields, the scan.

    The walk is the manifest's, over the inventory tables.
    """

    objects = INVENTORY_V1_OBJECTS
    optional_keys = INVENTORY_V1_OPTIONAL_KEYS
    enums = INVENTORY_V1_ENUMS
    text_limits = INVENTORY_V1_TEXT_LIMITS
    scalars = INVENTORY_V1_SCALARS
    patterns = INVENTORY_V1_PATTERNS
    regexes = INVENTORY_V1_RE
    noun = "inventory"
    a_noun = "an inventory"
    # Where the one text that may hold a link is found.
    raw_where = INVENTORY_V1_RAW_WHERE_RE

    def __init__(self, path: Path, ids: set):
        super().__init__(path, ids, set())

    def unknown_field(self, where: str, key: str) -> None:
        if key == "qty":
            reason = ("version 1 writes a count as quantity.count, beside the method that "
                      "arrived at it")
        else:
            reason = "version 1 objects are closed, so a new field needs a new schema version"
        self.bad(where, f"unknown field {_shown(key)}; {reason}")

    def scalar(self, where: str, value, kind: str) -> None:
        if kind == "count" and type(value) is int and value > INVENTORY_MAX_COUNT:
            self.bad(where, f"is more than {INVENTORY_MAX_COUNT}, the most one line holds")
        elif kind != "raw":
            super().scalar(where, value, kind)
        elif not isinstance(value, str):
            self.bad(where, f"is {_json_type(value)}, not a string")
        elif not value:
            self.bad(where, "is empty; write null when the decoder gave nothing")
        elif len(value) > INVENTORY_V1_RAW_LIMIT:
            self.bad(where, f"is {len(value)} characters long; the limit is "
                     f"{INVENTORY_V1_RAW_LIMIT}")
        elif not INVENTORY_V1_RAW_RE.fullmatch(value):
            odd = next(c for c in value if not INVENTORY_V1_RAW_RE.fullmatch(c))
            self.bad(where, f"holds U+{ord(odd):04X}; a raw value is printable ASCII, and a "
                     "decoder that read anything else writes it in a visible form")

    def token(self, where: str, value, name: str) -> bool:
        fits = super().token(where, value, name)
        if fits and name == "instant" and self.instant(value) is None:
            self.bad(where, f"{_shown(value)} is not a moment on the calendar and the clock")
            return False
        return fits

    def instant(self, value):
        """The moment a field holds, or None when it holds none."""
        if isinstance(value, str) and self.regexes["instant"].fullmatch(value):
            try:
                return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                return None
        return None

    def part(self, value) -> bool:
        """A part id of the right shape; the structure walk has refused any other."""
        return isinstance(value, str) and bool(self.regexes["part_id"].fullmatch(value))

    def rules(self, doc: dict) -> None:
        seen = {}
        for index, item in enumerate(_as_list(_as_dict(doc).get("items"))):
            if not isinstance(item, dict):
                continue
            at = f"items[{index}]"
            item_id = item.get("item_id")
            if isinstance(item_id, str):
                if item_id in seen:
                    self.bad(_join(at, "item_id"), f"{_shown(item_id)} is also the item_id of "
                             f"items[{seen[item_id]}]; an id names one line")
                else:
                    seen[item_id] = index
            self.identity_rules(at, item)
            self.evidence_rules(at, item)
            self.history_rules(at, item)

    def identity_rules(self, at: str, item: dict) -> None:
        part_id, candidates = item.get("part_id"), item.get("candidates")
        if self.part(part_id) and part_id not in self.ids:
            self.bad(_join(at, "part_id"), f"{_shown(part_id)} is not in the registry; add the "
                     "part to OpenPartsCore with a citation, or keep the line unidentified")
        for index, candidate in enumerate(_as_list(candidates)):
            if self.part(candidate) and candidate not in self.ids:
                self.bad(f"{_join(at, 'candidates')}[{index}]",
                         f"{_shown(candidate)} is not in the registry")
        for repeat in _repeats(_as_list(candidates)):
            self.bad(_join(at, "candidates"), f"lists {_shown(repeat)} twice")

        # A missing field is the structure walk's to report, once.
        if "part_id" not in item or "confidence" not in item:
            return
        confidence = item["confidence"]
        if part_id is None and confidence is not None:
            self.bad(_join(at, "confidence"), "is set on a line with no part_id; an "
                     "unidentified line claims nothing, so write null")
        if part_id is not None and confidence is None:
            self.bad(_join(at, "confidence"), "is null on a line that names a part; say how "
                     f"the part was identified: {_listed(self.enums['confidence'])}")
        if part_id is not None and candidates is not None:
            self.bad(_join(at, "candidates"), "is set on a line that names its part; "
                     "candidates belong to an unidentified line, so write null")

    def evidence_rules(self, at: str, item: dict) -> None:
        entries = [entry for entry in _as_list(item.get("evidence")) if isinstance(entry, dict)]
        kinds = {entry.get("kind") for entry in entries if isinstance(entry.get("kind"), str)}
        confidence = item.get("confidence")
        wanted = INVENTORY_V1_CLASS_EVIDENCE.get(confidence) if isinstance(confidence, str) else None
        if wanted and not kinds.intersection(wanted):
            self.bad(_join(at, "evidence"), f"holds no {' or '.join(wanted)} entry, which is "
                     f"what {confidence} rests on; a line a person vouches for is "
                     "confirmed_by_user")
        method = _as_dict(item.get("quantity")).get("method")
        source = INVENTORY_V1_METHOD_EVIDENCE.get(method) if isinstance(method, str) else None
        if source and not kinds.intersection(source):
            self.bad(f"{_join(at, 'quantity')}.method", f"is {method}, and the line holds no "
                     f"{' or '.join(source)} evidence for the count to have been read from")
        for index, entry in enumerate(_as_list(item.get("evidence"))):
            kind = entry.get("kind") if isinstance(entry, dict) else None
            if not isinstance(kind, str):
                continue
            for field in INVENTORY_V1_EVIDENCE_NEEDS.get(kind, ()):
                if field in entry and entry[field] is None:
                    self.bad(f"{_join(at, 'evidence')}[{index}].{field}",
                             f"is null, and {kind} evidence rests on it")

    def history_rules(self, at: str, item: dict) -> None:
        latest = None
        for index, event in enumerate(_as_list(item.get("history"))):
            moment = self.instant(_as_dict(event).get("at"))
            if moment is None:
                continue
            if latest is not None and moment < latest:
                self.bad(f"{_join(at, 'history')}[{index}].at", "is before the entry above it; "
                         "history is written oldest first")
            latest = moment

    def scan_text(self, where: str, text: str) -> None:
        # A raw value is a quotation, held to printable ASCII by its own check:
        # a label may well hold a link, and nothing here follows one. A string
        # longer than any field allows is already refused.
        if self.raw_where.fullmatch(where) or len(text) > self.text_limits["text"]:
            return
        unseen = inventory_unseen(text)
        if unseen is not None:
            self.bad(where, f"contains U+{ord(unseen):04X}, a line break or a character that "
                     f"does not show; {self.a_noun} is read by people and by the assistant, "
                     "and what neither can see can hide or reorder what they read (T2)")
        if LINK_RE.search(text):
            self.bad(where, f"holds a link; {self.a_noun} holds none, and what a label says "
                     "belongs in an evidence entry's raw_value, where nothing follows it")
        if SCRIPT_TAG_RE.search(text):
            self.bad(where, f"holds a script tag; {self.a_noun} holds no script")


def check_inventory_v1(path: Path, doc: dict, ids: set) -> list:
    """Check a version 1 inventory: structure, rules across fields, then the content scan."""
    inventory = _InventoryV1(path, ids)
    inventory.obj("", doc, "inventory")
    inventory.rules(doc)
    inventory.scan(doc)
    return inventory.errors


INVENTORY_V0_FIELDS = ("part_id", "qty", "note", "location")
# How many of one kind of problem a refusal names before it counts the rest:
# a hostile file must not write a message as long as itself.
INVENTORY_PROBLEMS_SHOWN = 10
INVENTORY_V1_ONLY_FIELDS = tuple(field for field in INVENTORY_V1_OBJECTS["item"]
                                 if field not in INVENTORY_V0_FIELDS)


def inventory_v0_items(doc: dict) -> tuple:
    """A version 0 file's lines, and what is wrong when they are not a list."""
    items = doc.get("items", [])
    if not isinstance(items, list):
        return [], [f"items is {_json_type(items)}, not an array"]
    return items, []


def inventory_v0_line_problems(item) -> list:
    """What is wrong with one version 0 line, the registry aside.

    The validator and the advisor both ask here, so a line one of them refuses
    is a line the other refuses.
    """
    if not isinstance(item, dict):
        return [f"is {_json_type(item)}, not an object"]
    problems = []
    part_id = item.get("part_id", "")
    if not isinstance(part_id, str) or not ID_RE.fullmatch(part_id):
        problems.append(f"malformed part_id {_shown(part_id)}")
    qty = item.get("qty", 1)
    if not _finite_number(qty) or qty < 1:
        problems.append("qty must be >= 1")
    elif qty > INVENTORY_MAX_COUNT:
        problems.append(f"qty is more than {INVENTORY_MAX_COUNT}, the most one line holds")
    newer = [field for field in INVENTORY_V1_ONLY_FIELDS if field in item]
    if newer:
        # Read by version 0's rules, an inferred line would be a part the
        # owner has, and any line's count would be 1.
        problems.append(f"holds {_listed(newer)}, which only a version 1 line has; a file of "
                        "such lines says schema_version 1")
    return problems


def check_inventory_v0(path: Path, doc: dict, ids: set) -> list:
    items, errors = inventory_v0_items(doc)
    errors = [f"{path.name}: {problem}" for problem in errors]
    for index, item in enumerate(items):
        where = f"items[{index}]"
        problems = inventory_v0_line_problems(item)
        errors.extend(f"{path.name}: {where}: {problem}" for problem in problems)
        part_id = item.get("part_id") if isinstance(item, dict) else None
        if isinstance(part_id, str) and ID_RE.fullmatch(part_id) and part_id not in ids:
            errors.append(f"{path.name}: {where}: part_id {_shown(part_id)} is not in the registry")
    return errors


def _read_object(path: Path) -> tuple:
    """A JSON file whose top level is an object: (document, problems, SHA-256).

    The hash is of the bytes that were parsed, in hex, so what a caller checks
    and what it hashes are one read of the file. It is None when the file
    could not be opened.

    The document is None when there is nothing a reader may use: the file
    cannot be opened, it is not a JSON object, or an object in it holds a key
    twice, so that a person reading it and the parser would take different
    values. A file like that is reported for its doubled keys alone.
    """
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, [f"{path.name}: cannot be opened ({type(exc).__name__})"], None
    digest = hashlib.sha256(data).hexdigest()
    try:
        doc, duplicates, _ = _parse_json(data.decode("utf-8"))
    except UnicodeDecodeError:
        return None, [f"{path.name}: is not UTF-8 text"], digest
    except json.JSONDecodeError as exc:
        return None, [f"{path.name}: invalid JSON: {exc}"], digest
    except RecursionError:
        return None, [f"{path.name}: nests too deeply to read"], digest
    except ValueError as exc:
        return None, [f"{path.name}: cannot be read as JSON: {exc}"], digest
    if not isinstance(doc, dict):
        return None, [f"{path.name}: the top level is {_json_type(doc)}, not an object"], digest

    errors = [f"{path.name}: the key {_shown(key)} appears twice in one object; a reader sees "
              "the first value and the parser keeps the last, so the file says two things"
              for key in duplicates[:INVENTORY_PROBLEMS_SHOWN]]
    if len(duplicates) > INVENTORY_PROBLEMS_SHOWN:
        errors.append(f"{path.name}: {len(duplicates) - INVENTORY_PROBLEMS_SHOWN} more keys, "
                      "each of which appears twice in one object")
    return (None, errors, digest) if errors else (doc, [], digest)


def read_inventory(path: Path, ids: set) -> tuple:
    """An inventory file and what is wrong with it: (document, problems).

    The file's `schema_version` is the switch (ADR-0015): version 0 is checked
    by its own few rules, version 1 by the tables above, and any other version
    is refused by name rather than read by the nearest rules.

    The document comes back so that a reader checks and reads the same parse.
    It is None when there is nothing a reader may use (see `_read_object`).
    """
    return read_inventory_hashed(path, ids)[:2]


def read_inventory_hashed(path: Path, ids: set) -> tuple:
    """`read_inventory`, and the SHA-256 of the file's bytes: (document, problems, hash)."""
    doc, errors, digest = _read_object(path)
    if doc is None:
        return None, errors, digest
    if "schema_version" not in doc:
        return doc, errors + [
            f"{path.name}: has no schema_version, so nothing says which rules apply; "
            f"this validator knows versions {INVENTORY_VERSIONS}"], digest
    version = doc["schema_version"]
    if type(version) is not int:
        errors.append(f"{path.name}: schema_version {_shown(version)} is "
                      f"{_json_type(version)}, not an integer; this validator knows versions "
                      f"{INVENTORY_VERSIONS}")
    elif version == 1:
        errors.extend(check_inventory_v1(path, doc, ids))
    elif version == 0:
        errors.extend(check_inventory_v0(path, doc, ids))
    else:
        errors.append(f"{path.name}: schema_version {_shown(version)} is not a version this "
                      f"validator knows (it knows {INVENTORY_VERSIONS}); refusing rather than "
                      "guessing which rules apply")
    return doc, errors, digest


def check_inventory(path: Path, ids: set) -> list:
    """Check an inventory file by the rules of the version it names."""
    return read_inventory(path, ids)[1]


def _inventory_scalar_defs(put) -> None:
    """The scalars a version 1 inventory line is written in, as schema definitions."""
    put("count", {"type": "integer", "minimum": 1, "maximum": INVENTORY_MAX_COUNT})
    put("boolean", {"type": "boolean"})
    put("version_one", {"const": 1})
    put("raw", {"type": "string", "minLength": 1, "maxLength": INVENTORY_V1_RAW_LIMIT,
                "pattern": f"^{INVENTORY_V1_RAW_PATTERN}$"})


def inventory_schema_v1_document() -> dict:
    """The JSON Schema for a version 1 inventory, generated from the tables above."""
    defs, put = _schema_defs(INVENTORY_V1_OBJECTS, INVENTORY_V1_OPTIONAL_KEYS,
                             INVENTORY_V1_PATTERNS, {}, INVENTORY_V1_ENUMS,
                             INVENTORY_V1_TEXT_LIMITS)
    _inventory_scalar_defs(put)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "openbuildcore/inventory.v1.schema.json",
        "title": "OpenBuildCore inventory, schema version 1",
        "$comment": ("Generated from the tables in scripts/validate.py by "
                     "`python scripts/validate.py --write-inventory-v1-schema`. Edit the "
                     "tables, not this file (ADR-0015)."),
        "description": ("An inventory file, version 1 (ADR-0015): what is held, and for each "
                        "line how it was identified, on what evidence, and how it was "
                        "counted. A version 0 file is described by inventory.schema.json. "
                        "What the fields mean: " + " ".join(INVENTORY_V1_MEANINGS) + " This "
                        "schema is the shape. scripts/validate.py enforces it, and these "
                        "rules beyond it: " + " ".join(INVENTORY_V1_RULES_BEYOND_SCHEMA)),
        "$ref": "#/$defs/inventory",
        "$defs": defs,
    }


def inventory_schema_v1_text() -> str:
    """The version 1 inventory schema file's exact text."""
    return json.dumps(inventory_schema_v1_document(), indent=2, ensure_ascii=False) + "\n"


# -- inventory proposals -------------------------------------------------------
#
# A proposal is a list of changes to a version 1 inventory that a person reads
# and confirms before anything applies it (the studio plan, contract C3;
# ADR-0016). It is a file of its own with its own schema_version, and it is
# defined by the tables below: schema/inventory-proposal.v1.schema.json is
# generated from them, and a test fails when the file and the tables differ.
#
# A change that adds or changes a line carries the whole line as it would be.
# So a proposed line is checked by the inventory's own tables and rule methods,
# and not by a second copy of them that could drift.

PROPOSAL_VERSIONS = "1"
# The most one proposal holds. A person confirms a proposal by reading what it
# would do, and the bound keeps that a thing a person can read. The number is
# a choice (ADR-0016), not a measurement.
PROPOSAL_MAX_CHANGES = 200

PROPOSAL_V1_ENUMS = {
    "op": ("add", "change", "remove"),
    **INVENTORY_V1_ENUMS,
}
# The inventory's objects that a proposal carries, exactly as the inventory
# defines them.
PROPOSAL_V1_CARRIED = ("item", "quantity", "evidence", "scan_record", "decoder", "event")
PROPOSAL_V1_OBJECTS = {
    "proposal": {
        "schema_version": ("version_one", False),
        "proposal_id": ("id", False),
        "made_at": ("instant", False),
        "made_by": ("short_text", False),
        "inventory_sha256": ("sha256", False),
        "note": ("text", True),
        "changes": (("list", "change"), False),
    },
    "change": {
        "op": ("enum:op", False),
        "item_id": ("id", False),
        "item": ("item", True),
        "reason": ("short_text", False),
    },
    **{name: INVENTORY_V1_OBJECTS[name] for name in PROPOSAL_V1_CARRIED},
}
PROPOSAL_V1_RAW_WHERE_RE = re.compile(
    r"changes\[[0-9]+\]\.item\.evidence\[[0-9]+\]\.raw_value")

PROPOSAL_V1_MEANINGS = (
    "A proposal is a list of changes to one version 1 inventory. It changes nothing by "
    "itself: a person reads what it would do and confirms it, and applying it is a step "
    "this version does not define.",
    "inventory_sha256 is the SHA-256 of the inventory file the proposal was made against, "
    "taken over the file's bytes.",
    "made_by is who or what wrote the proposal, and made_at is when, in UTC.",
    "A change names one line by item_id: add puts a new line in, change replaces the line "
    "with the one given, remove takes the line out.",
    "item is the whole line as it would be after the change, written as an inventory line "
    "is written, with the evidence it rests on. It is null on a remove.",
    "reason is why the change is proposed, in words a person can check.",
)

PROPOSAL_V1_RULES_BEYOND_SCHEMA = (
    "No key appears twice in one object, and one proposal names an item_id in one change.",
    "An add and a change carry a line, and the line's item_id is the change's. A remove "
    "carries none.",
    "A carried line is held to every rule of a version 1 inventory line, as "
    "inventory.v1.schema.json lists them: its part and its candidates are in the "
    "registry, its confidence class has the evidence it rests on, each evidence entry "
    "shows what its kind rests on, and its history does not run backwards.",
    "Every string is held to the inventory's rules for strings: none holds a character a "
    "reader cannot see, and none but a raw value holds a link or a script tag. Nothing "
    "nests more than 32 levels deep.",
    f"A proposal holds at most {PROPOSAL_MAX_CHANGES} changes.",
)

# What is checked when a proposal is laid over an inventory (`proposal_outcome`).
# A schema cannot say these: they are about two files.
PROPOSAL_V1_RULES_AGAINST_INVENTORY = (
    "The inventory is a valid version 1 file.",
    "inventory_sha256 is the SHA-256 of the inventory file's bytes as they are now. A file "
    "changed in any way since the proposal was made, a line the proposal does not name "
    "included, is another file, and the proposal is out of date.",
    "An add names an item_id the inventory does not hold. A change and a remove name one "
    "it holds.",
    "A change changes something.",
    "A change keeps the line's history: the events already there stay as they are, in "
    "order, and new ones follow them.",
    "Added lines follow the lines already there, in the proposal's order, and a changed "
    "line stays where it was.",
)


class _ProposalV1(_InventoryV1):
    """One version 1 proposal: the inventory's walk and line rules, over the proposal tables."""

    objects = PROPOSAL_V1_OBJECTS
    enums = PROPOSAL_V1_ENUMS
    noun = "proposal"
    a_noun = "a proposal"
    raw_where = PROPOSAL_V1_RAW_WHERE_RE

    def rules(self, doc: dict) -> None:
        seen = {}
        for index, change in enumerate(_as_list(_as_dict(doc).get("changes"))):
            if not isinstance(change, dict):
                continue
            at = f"changes[{index}]"
            item_id = change.get("item_id")
            if isinstance(item_id, str):
                if item_id in seen:
                    self.bad(_join(at, "item_id"), f"{_shown(item_id)} is also the item_id of "
                             f"changes[{seen[item_id]}]; one proposal changes a line once")
                else:
                    seen[item_id] = index
            self.carried_rules(at, change)

    def carried_rules(self, at: str, change: dict) -> None:
        op, item = change.get("op"), change.get("item")
        where = _join(at, "item")
        # A missing field or an unknown op is the structure walk's to report, once.
        if "item" in change and isinstance(op, str) and op in self.enums["op"]:
            if op == "remove" and item is not None:
                self.bad(where, "is set on a remove; a removal carries no line, so write null")
            if op != "remove" and item is None:
                self.bad(where, f"is null, and the op is {op}; an add and a change carry the "
                         "whole line as it would be")
        if not isinstance(item, dict):
            return
        inner, outer = item.get("item_id"), change.get("item_id")
        if isinstance(inner, str) and isinstance(outer, str) and inner != outer:
            self.bad(_join(where, "item_id"), f"{_shown(inner)} is not the change's item_id, "
                     f"{_shown(outer)}; a change names its line once")
        self.identity_rules(where, item)
        self.evidence_rules(where, item)
        self.history_rules(where, item)


def check_proposal_v1(path: Path, doc: dict, ids: set) -> list:
    """Check a version 1 proposal by itself: structure, rules across fields, the content scan.

    A proposal over the limit is refused for that alone, before anything walks
    it: a hostile file is not given a check as long as itself.
    """
    changes = doc.get("changes")
    if isinstance(changes, list) and len(changes) > PROPOSAL_MAX_CHANGES:
        return [f"{path.name}: changes: holds {len(changes)} changes; the limit is "
                f"{PROPOSAL_MAX_CHANGES}, because a person reads every one before confirming"]
    proposal = _ProposalV1(path, ids)
    proposal.obj("", doc, "proposal")
    proposal.rules(doc)
    proposal.scan(doc)
    return proposal.errors


def read_proposal(path: Path, ids: set) -> tuple:
    """A proposal file and what is wrong with it, the inventory aside: (document, problems).

    As `read_inventory` reads an inventory: the file's `schema_version` picks
    the rules, there is one version, and any other value is refused by name.
    The document is None when there is nothing a reader may use.
    """
    return read_proposal_hashed(path, ids)[:2]


def read_proposal_hashed(path: Path, ids: set) -> tuple:
    """`read_proposal`, and the SHA-256 of the file's bytes: (document, problems, hash).

    The hash is of the bytes that were checked, so a person who confirms a
    proposal by its hash confirms the file that was read (ADR-0017).
    """
    doc, errors, digest = _read_object(path)
    if doc is None:
        return None, errors, digest
    if "schema_version" not in doc:
        return doc, [f"{path.name}: has no schema_version, so nothing says which rules apply; "
                     f"this validator knows version {PROPOSAL_VERSIONS} of a proposal"], digest
    version = doc["schema_version"]
    if type(version) is not int:
        return doc, [f"{path.name}: schema_version {_shown(version)} is {_json_type(version)}, "
                     f"not an integer; this validator knows version {PROPOSAL_VERSIONS} of a "
                     "proposal"], digest
    if version != 1:
        return doc, [f"{path.name}: schema_version {_shown(version)} is not a version of a "
                     f"proposal this validator knows (it knows {PROPOSAL_VERSIONS}); refusing "
                     "rather than guessing which rules apply"], digest
    return doc, check_proposal_v1(path, doc, ids), digest


def check_proposal(path: Path, ids: set) -> list:
    """Check a proposal file by itself, by the rules of the version it names."""
    return read_proposal(path, ids)[1]


def proposal_base_problem(proposal: dict, inventory_sha256: str):
    """Why `proposal` may not be laid over this inventory file, or None when it may.

    `proposal` is a valid version 1 proposal, so `proposal["inventory_sha256"]`
    is 64 lowercase hex characters: the hash of the inventory file the proposal
    was made against. `inventory_sha256` is the same kind of hash, of the
    inventory file as it is now.

    A proposal is tied to the exact file (ADR-0016): any change to the file's
    bytes since, a line the proposal does not name included, makes the proposal
    out of date. What a person confirmed is then what would be laid over the
    file, and nothing that person did not see.
    """
    made_against = proposal["inventory_sha256"]
    if made_against != inventory_sha256:
        return (f"the proposal was made against the inventory file {made_against[:12]}, and "
                f"the file is now {inventory_sha256[:12]}; the inventory has changed since, "
                "so make the proposal again from the file as it is")
    return None


def proposal_outcome(path: Path, proposal: dict, inventory: dict, inventory_sha256: str) -> tuple:
    """What a proposal would make of an inventory: (lines, problems).

    Both documents are valid version 1 files; a caller checks that first.
    `lines` is the inventory's list of lines as it would be, and it is None
    when there is a problem: half a proposal is not laid over anything. Nothing
    is written, and neither document is changed.
    """
    stale = proposal_base_problem(proposal, inventory_sha256)
    if stale:
        return None, [f"{path.name}: inventory_sha256: {stale}"]
    lines = list(inventory["items"] or [])
    place = {line["item_id"]: index for index, line in enumerate(lines)}
    problems = []
    for index, change in enumerate(proposal["changes"]):
        op, item_id, after = change["op"], change["item_id"], change["item"]
        said = f"{path.name}: changes[{index}]: "
        if op == "add":
            if item_id in place:
                problems.append(f"{said}adds {_shown(item_id)}, and the inventory holds a line "
                                f"of that item_id (items[{place[item_id]}]); a new line takes "
                                "a new id, and a held line is changed")
            else:
                lines.append(after)
            continue
        if item_id not in place:
            problems.append(f"{said}the op is {op} and the inventory holds no line with the "
                            f"item_id {_shown(item_id)}")
        elif op == "remove":
            lines[place[item_id]] = None
        else:
            before = lines[place[item_id]]
            kept = before["history"] or []
            if after == before:
                problems.append(f"{said}changes nothing: the line given is the line held")
            elif (after["history"] or [])[:len(kept)] != kept:
                problems.append(f"{said}does not keep the history of {_shown(item_id)}; the "
                                f"{len(kept)} event(s) already there stay as they are, and "
                                "new ones follow them")
            else:
                lines[place[item_id]] = after
    if problems:
        return None, problems
    return [line for line in lines if line is not None], []


def proposal_schema_v1_document() -> dict:
    """The JSON Schema for a version 1 proposal, generated from the tables above."""
    defs, put = _schema_defs(PROPOSAL_V1_OBJECTS, INVENTORY_V1_OPTIONAL_KEYS,
                             INVENTORY_V1_PATTERNS, {}, PROPOSAL_V1_ENUMS,
                             INVENTORY_V1_TEXT_LIMITS)
    _inventory_scalar_defs(put)
    defs["proposal"]["properties"]["changes"]["maxItems"] = PROPOSAL_MAX_CHANGES
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "openbuildcore/inventory-proposal.v1.schema.json",
        "title": "OpenBuildCore inventory proposal, schema version 1",
        "$comment": ("Generated from the tables in scripts/validate.py by "
                     "`python scripts/validate.py --write-inventory-proposal-v1-schema`. "
                     "Edit the tables, not this file (ADR-0016)."),
        "description": ("An inventory proposal, version 1 (ADR-0016): changes to a version 1 "
                        "inventory, for a person to read and confirm. What the fields mean: "
                        + " ".join(PROPOSAL_V1_MEANINGS) + " This schema is the shape. "
                        "scripts/validate.py enforces it, and these rules beyond it: "
                        + " ".join(PROPOSAL_V1_RULES_BEYOND_SCHEMA) + " When a proposal is "
                        "laid over an inventory, scripts/validate.py also holds it to these: "
                        + " ".join(PROPOSAL_V1_RULES_AGAINST_INVENTORY)),
        "$ref": "#/$defs/proposal",
        "$defs": defs,
    }


def proposal_schema_v1_text() -> str:
    """The version 1 proposal schema file's exact text."""
    return json.dumps(proposal_schema_v1_document(), indent=2, ensure_ascii=False) + "\n"


# -- machine records -----------------------------------------------------------
#
# A machine record carries its own schema_version, and that integer picks the
# rules (ADR-0011), as a manifest's does (ADR-0008). Version 0 is checked by
# version 0's rules. Version 1 is defined by the tables below:
# schema/machine.v1.schema.json is generated from them, and a test fails when
# the file and the tables differ.

MACHINE_VERSIONS = "0 and 1"

MACHINE_V1_PATTERNS = {
    "machine_id": r"[a-z0-9][a-z0-9-]{0,63}",
    # A word a slicer profile is chosen by: a driver, a material, a nozzle type.
    "word": r"[a-z0-9][a-z0-9_-]{0,63}",
    # A name the printer's firmware saved something under. It is written into a
    # G-code line (SKEW_PROFILE LOAD=<name>), so it is a token and never a text.
    "profile_name": r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}",
    "date": V1_PATTERNS["date"],
}
MACHINE_V1_RE = {name: re.compile(pattern) for name, pattern in MACHINE_V1_PATTERNS.items()}

MACHINE_V1_ENUMS = {
    "process": ("fdm", "sla", "sls", "cnc-mill", "cnc-lathe", "laser", "sheet-metal", "pcba"),
    # A plane of the machine. A skew is measured in one; a fit entry names the
    # one its fitted cross-section was printed in.
    "plane": ("xy", "xz", "yz"),
}

MACHINE_V1_TEXT_LIMITS = {"short_text": 200, "text": 4000, "note": 8000}
MACHINE_V1_SCALARS = (*MACHINE_V1_TEXT_LIMITS, "positive", "nonnegative", "number",
                      "boolean", "tier", "version_one")

# The fit block's key, and the grades of fit it holds a clearance for (studio
# plan, contract C4).
MACHINE_FIT_KEY = ("material", "nozzle_diameter_mm", "layer_height_mm", "orientation")
MACHINE_FIT_GRADES = ("press", "snug", "sliding", "loose")
# Numbers the fit block must not hold, because another record owns each (C4).
FIT_FOREIGN_RE = re.compile(r"scale|skew|shrink")

# Each object's fields as (kind, nullable), as in V1_OBJECTS. Version 1 is
# closed and written out. axis_calibration and skew are the exception
# (MACHINE_V1_OPTIONAL_KEYS): there a key is present only when that axis or
# plane was measured, which is version 0's rule for an axis, and the rule
# OpenDesignCore's reader already follows.
MACHINE_V1_OBJECTS = {
    "machine": {
        "schema_version": ("version_one", False),
        "machine_id": ("machine_id", False),
        "make": ("short_text", False),
        "model": ("short_text", False),
        "process": ("enum:process", False),
        "driver": ("word", True),
        "tier": ("tier", True),
        "envelope_mm": ("envelope", False),
        "materials": (("list", "word"), False),
        "constraints": ("constraints", False),
        "axis_calibration": ("axis_calibration", True),
        "measured_throughput": ("throughput", True),
        "fit": (("list", "fit_entry"), True),
        "source": ("source", False),
        "note": ("note", True),
    },
    "envelope": {
        "x": ("positive", False),
        "y": ("positive", False),
        "z": ("positive", False),
    },
    "constraints": {
        "nozzle_diameter_mm": ("positive", True),
        "min_feature_mm": ("positive", True),
        "max_nozzle_temp_c": ("number", True),
        "max_bed_temp_c": ("number", True),
        "chamber_heated": ("boolean", True),
        "chamber_max_usable_c": ("number", True),
        "min_layer_height_mm": ("positive", True),
        "max_layer_height_mm": ("positive", True),
        "nozzle_type": ("word", True),
    },
    "axis_calibration": {
        "x": ("axis", False),
        "y": ("axis", False),
        "z": ("axis", False),
        "skew": ("skew", False),
    },
    "axis": {
        "verified_on": ("date", False),
        "residual_pct": ("number", False),
        "how_measured": ("text", False),
        "rotation_distance": ("positive", True),
    },
    "skew": {
        "xy": ("skew_plane", False),
        "xz": ("skew_plane", False),
        "yz": ("skew_plane", False),
    },
    "skew_plane": {
        "measured_on": ("date", False),
        "angle_deg": ("nonnegative", False),
        "how_measured": ("text", False),
        "correction": ("skew_correction", True),
    },
    "skew_correction": {
        "firmware_profile": ("profile_name", False),
        "how_applied": ("text", False),
    },
    "throughput": {
        "cubic_mm_per_hour": ("positive", False),
        "how_measured": ("text", False),
        "measured_on": ("date", True),
    },
    "fit_entry": {
        "material": ("word", False),
        "nozzle_diameter_mm": ("positive", False),
        "layer_height_mm": ("positive", False),
        "orientation": ("enum:plane", False),
        "outer_offset": ("fit_measurement", True),
        "inner_offset": ("fit_measurement", True),
        "clearance": ("fit_clearance", False),
    },
    "fit_clearance": {grade: ("fit_measurement", True) for grade in MACHINE_FIT_GRADES},
    "fit_measurement": {
        "value_mm": ("number", False),
        "how_measured": ("text", False),
        "measured_on": ("date", False),
        "valid_until": ("date", False),
    },
    "source": {
        "citation": ("text", False),
        "url": ("text", True),
        "retrieved": ("date", True),
        "note": ("text", True),
    },
}
MACHINE_V1_OPTIONAL_KEYS = {"axis_calibration", "skew"}

MACHINE_V1_MEANINGS = (
    "A field that is null says nothing was measured or nothing is known; it never means zero.",
    "In axis_calibration a key is present only when that axis, or a skew, was measured.",
    "skew.<plane>.angle_deg is the size of the angle by which that plane's two axes are off "
    "square, in degrees, measured with no correction applied; correction is null when "
    "nothing corrects it, and firmware_profile is the name the printer's firmware saved the "
    "correction under.",
    "fit is null when no fit has been measured on this machine. An entry is keyed by "
    "material, nozzle_diameter_mm, layer_height_mm and orientation, the plane the fitted "
    "cross-section was printed in (xy: a hole or a peg whose axis is vertical).",
    "outer_offset and inner_offset are the printed size minus the modelled size, in mm, "
    "across an outer feature (a peg, a width) and across an inner one (a hole, a slot).",
    "clearance.<grade>.value_mm is the gap per side, in mm, drawn in the model between two "
    "mating features that gave that grade of fit when printed; a negative value is an "
    "interference.",
    "valid_until is the last day a measurement is treated as valid.",
)

MACHINE_V1_RULES_BEYOND_SCHEMA = (
    "A date is a day on the calendar.",
    "A machine_id is used once in a file, and no key appears twice in one object.",
    "materials names nothing twice.",
    "min_layer_height_mm is not above max_layer_height_mm.",
    "axis_calibration, when it is not null, names at least one axis or a skew, and a skew "
    "names at least one plane.",
    "A fit entry's material is one of the machine's materials, its layer height lies within "
    "the machine's layer heights where the record gives both, and no two entries share "
    "material, nozzle, layer height and orientation.",
    "A fit entry measures at least one thing, and no measurement's valid_until is before "
    "its measured_on.",
    "The fit block holds no machine scale and no skew (axis_calibration owns those) and no "
    "material shrinkage (the material's own record owns that): each number has one owner.",
    "A measurement past its valid_until is not refused here: it is still a true record of "
    "what was measured. The reader decides, against a date it is given "
    "(scripts/machines.py, fit_lookup), and reports it as expired, never as valid.",
)


class _MachineV1(_ManifestV1):
    """One version 1 machine record: the structure walk, then the rules across fields.

    The walk is the manifest's, over the machine tables.
    """

    objects = MACHINE_V1_OBJECTS
    optional_keys = MACHINE_V1_OPTIONAL_KEYS
    enums = MACHINE_V1_ENUMS
    text_limits = MACHINE_V1_TEXT_LIMITS
    scalars = MACHINE_V1_SCALARS
    patterns = MACHINE_V1_PATTERNS
    regexes = MACHINE_V1_RE

    def __init__(self, path: Path):
        super().__init__(path, set(), set())

    def unknown_field(self, where: str, key: str) -> None:
        if ".fit[" in where and FIT_FOREIGN_RE.search(key.lower()):
            reason = ("the fit block holds no machine scale and no skew (axis_calibration "
                      "owns those) and no material shrinkage (the material's own record "
                      "owns that); each number has one owner (studio plan, C4)")
        else:
            reason = "version 1 objects are closed, so a new field needs a new schema version"
        self.bad(where, f"unknown field {_shown(key)}; {reason}")

    def scalar(self, where: str, value, kind: str) -> None:
        if kind == "tier":
            if not (type(value) is int and 0 <= value <= 3):
                self.bad(where, f"is {_shown(value)}; a tier is a whole number from 0 to 3")
        else:
            super().scalar(where, value, kind)

    def day(self, value):
        """The date a field holds, or None when the structure walk has already refused it."""
        if isinstance(value, str) and self.regexes["date"].fullmatch(value):
            try:
                return date.fromisoformat(value)
            except ValueError:
                return None
        return None

    def rules(self, where: str, m: dict) -> None:
        materials = [item for item in _as_list(m.get("materials")) if isinstance(item, str)]
        for repeat in _repeats(materials):
            self.bad(_join(where, "materials"), f"lists {_shown(repeat)} twice")

        constraints = _as_dict(m.get("constraints"))
        low, high = constraints.get("min_layer_height_mm"), constraints.get("max_layer_height_mm")
        layers = (low, high) if _finite_number(low) and _finite_number(high) else None
        if layers and low > high:
            self.bad(_join(where, "constraints"),
                     f"min_layer_height_mm {low} is above max_layer_height_mm {high}")
            layers = None

        calibration = m.get("axis_calibration")
        at = _join(where, "axis_calibration")
        if calibration == {}:
            self.bad(at, "names no axis and no skew; write null when nothing has been measured")
        if _as_dict(calibration).get("skew") == {}:
            self.bad(_join(at, "skew"),
                     "names no plane; leave skew out when none has been measured")

        seen = {}
        for index, entry in enumerate(_as_list(m.get("fit"))):
            if isinstance(entry, dict):
                self.fit_rules(f"{_join(where, 'fit')}[{index}]", index, entry, materials,
                               layers, seen)

    def fit_rules(self, at: str, index: int, entry: dict, materials: list, layers,
                  seen: dict) -> None:
        material = entry.get("material")
        if (isinstance(material, str) and self.regexes["word"].fullmatch(material)
                and material not in materials):
            self.bad(_join(at, "material"), f"{_shown(material)} is not one of this machine's "
                     f"materials ({_listed(materials)})")
        layer = entry.get("layer_height_mm")
        if layers and _finite_number(layer) and layer > 0 and not layers[0] <= layer <= layers[1]:
            self.bad(_join(at, "layer_height_mm"), f"{layer} is outside this machine's layer "
                     f"heights, {layers[0]} to {layers[1]}")

        key = tuple(entry.get(name) for name in MACHINE_FIT_KEY)
        if all(isinstance(part, str) or _finite_number(part) for part in key):
            if key in seen:
                self.bad(at, "has the material, nozzle, layer height and orientation of "
                         f"fit[{seen[key]}]; one key holds one entry")
            else:
                seen[key] = index

        clearance = entry.get("clearance")
        if not isinstance(clearance, dict):
            return
        numbers = {"outer_offset": entry.get("outer_offset"),
                   "inner_offset": entry.get("inner_offset"),
                   **{f"clearance.{grade}": clearance.get(grade) for grade in MACHINE_FIT_GRADES}}
        if all(number is None for number in numbers.values()):
            self.bad(at, "measures nothing; leave the entry out until something has been "
                     "measured")
        for name, number in numbers.items():
            made = self.day(_as_dict(number).get("measured_on"))
            until = self.day(_as_dict(number).get("valid_until"))
            if made and until and until < made:
                self.bad(f"{at}.{name}", f"valid_until {until} is before measured_on {made}; "
                         "a measurement cannot expire before it was made")


def check_machine_v1(path: Path, where: str, machine: dict) -> list:
    """Check one version 1 machine record: structure, then the rules across fields."""
    record = _MachineV1(path)
    record.obj(where, machine, "machine")
    record.rules(where, machine)
    return record.errors


def machine_schema_v1_document() -> dict:
    """The JSON Schema for a version 1 machine record, generated from the tables above."""
    defs, put = _schema_defs(MACHINE_V1_OBJECTS, MACHINE_V1_OPTIONAL_KEYS, MACHINE_V1_PATTERNS,
                             {}, MACHINE_V1_ENUMS, MACHINE_V1_TEXT_LIMITS)
    put("positive", {"type": "number", "exclusiveMinimum": 0})
    put("nonnegative", {"type": "number", "minimum": 0})
    put("number", {"type": "number"})
    put("boolean", {"type": "boolean"})
    put("tier", {"type": "integer", "minimum": 0, "maximum": 3})
    put("version_one", {"const": 1})
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "openbuildcore/machine.v1.schema.json",
        "title": "OpenBuildCore machine record, schema version 1",
        "$comment": ("Generated from the tables in scripts/validate.py by "
                     "`python scripts/validate.py --write-machine-v1-schema`. Edit the "
                     "tables, not this file (ADR-0011)."),
        "description": ("One machine record, version 1 (ADR-0011): an entry of the machines "
                        "list in a machines file. The file's own schema_version stays 0, and "
                        "a version 0 record is described by machine.schema.json. What the "
                        "fields mean: " + " ".join(MACHINE_V1_MEANINGS) + " This schema is "
                        "the shape. scripts/validate.py enforces it, and these rules beyond "
                        "it: " + " ".join(MACHINE_V1_RULES_BEYOND_SCHEMA)),
        "$ref": "#/$defs/machine",
        "$defs": defs,
    }


def machine_schema_v1_text() -> str:
    """The version 1 machine schema file's exact text."""
    return json.dumps(machine_schema_v1_document(), indent=2, ensure_ascii=False) + "\n"


def _v0_unknown_fields(schema: dict, node: dict, value, where: str) -> list:
    """The fields of `value` that the version 0 schema closes an object against."""
    if "$ref" in node:
        node = schema["$defs"][node["$ref"].rsplit("/", 1)[-1]]
    if not isinstance(value, dict):
        return []
    properties = node.get("properties", {})
    found = []
    for key, item in value.items():
        if key in properties:
            found.extend(_v0_unknown_fields(schema, properties[key], item, _join(where, key)))
        elif node.get("additionalProperties") is False:
            found.append(f"{where}: unknown field {_shown(key)}; schema/machine.schema.json "
                         "does not allow it in a version 0 record")
    return found


def check_machine_v0(path: Path, where: str, machine: dict, schema: dict) -> list:
    """Check one version 0 machine record.

    These are version 0's rules. The sourcing checks are as they were. The
    unknown-field check is new in the validator and old in the schema:
    machine.schema.json always closed these objects, and nothing read it, so a
    field it forbids passed (the shipped K2 record carried three under
    `constraints`). The schema is now read for exactly that.
    """
    errors = []
    machine_id = machine.get("machine_id", "")
    if not isinstance(machine_id, str) or not MACHINE_ID_RE.match(machine_id):
        errors.append(f"{path.name}: {where}: malformed machine_id '{machine_id}'")

    for field in ("make", "model", "process", "envelope_mm", "materials"):
        if field not in machine:
            errors.append(f"{path.name}: {where}: missing '{field}'")

    envelope = machine.get("envelope_mm") or {}
    for axis in ("x", "y", "z"):
        value = envelope.get(axis)
        if not isinstance(value, (int, float)) or value <= 0:
            errors.append(f"{path.name}: {where}: envelope_mm.{axis} must be > 0")

    if not (machine.get("source") or {}).get("citation"):
        errors.append(
            f"{path.name}: {where}: no source.citation. Capabilities are physical "
            "facts about hardware; an uncited one is a guess wearing a number."
        )

    errors.extend(check_axis_calibration(path, where, machine))

    throughput = machine.get("measured_throughput")
    if throughput is not None:
        rate = throughput.get("cubic_mm_per_hour")
        if not isinstance(rate, (int, float)) or rate <= 0:
            errors.append(
                f"{path.name}: {where}: measured_throughput.cubic_mm_per_hour must be > 0")
        if not throughput.get("how_measured"):
            errors.append(
                f"{path.name}: {where}: measured_throughput has no how_measured. "
                "Set it only from a print you timed, and say how."
            )

    # check_axis_calibration has already named an axis the record should not have.
    known = dict(machine)
    if isinstance(known.get("axis_calibration"), dict):
        known["axis_calibration"] = {axis: entry for axis, entry
                                     in known["axis_calibration"].items()
                                     if axis in ("x", "y", "z")}
    errors.extend(f"{path.name}: {problem}"
                  for problem in _v0_unknown_fields(schema, schema, known, where))
    return errors


def check_machines(path: Path) -> list:
    """Machines describe physical hardware, so the checks are about sourcing.

    The one that earns its place is `measured_throughput`: a rate with no
    `how_measured` is indistinguishable from a number somebody recalled, and
    it would silently become a print-time estimate the user trusts.

    The file's own `schema_version` describes the file (owner, note, machines)
    and is still 0. Each machine record carries its own, and that one is the
    switch (ADR-0011): a version 0 record is checked by version 0's rules, a
    version 1 record by version 1's, and any other version is refused by name.
    One file may hold both.
    """
    try:
        doc, duplicates, _ = _read_json(path)
    except UnicodeDecodeError:
        return [f"{path.name}: is not UTF-8 text"]
    except json.JSONDecodeError as exc:
        return [f"{path.name}: invalid JSON: {exc}"]
    except RecursionError:
        return [f"{path.name}: nests too deeply to read"]
    except ValueError as exc:
        return [f"{path.name}: cannot be read as JSON: {exc}"]
    if not isinstance(doc, dict):
        return [f"{path.name}: the top level is {_json_type(doc)}, not an object"]

    errors = [f"{path.name}: the key {_shown(key)} appears twice in one object; a reader sees "
              "the first value and the parser keeps the last, so the file says two things"
              for key in duplicates]
    if doc.get("schema_version") != 0:
        errors.append(f"{path.name}: schema_version must be 0")
    machines = doc.get("machines", [])
    if not isinstance(machines, list):
        return errors + [f"{path.name}: machines is {_json_type(machines)}, not an array"]

    schema_v0 = json.loads((ROOT / "schema" / "machine.schema.json").read_text(encoding="utf-8"))
    seen = set()
    for index, machine in enumerate(machines):
        where = f"machines[{index}]"
        if not isinstance(machine, dict):
            errors.append(f"{path.name}: {where}: is {_json_type(machine)}, not an object")
            continue
        machine_id = machine.get("machine_id")
        if isinstance(machine_id, str) and MACHINE_ID_RE.match(machine_id):
            if machine_id in seen:
                errors.append(f"{path.name}: {where}: duplicate machine_id '{machine_id}'")
            seen.add(machine_id)

        if "schema_version" not in machine:
            errors.append(f"{path.name}: {where}: has no schema_version, so nothing says which "
                          f"rules apply; this validator knows versions {MACHINE_VERSIONS}")
            continue
        version = machine["schema_version"]
        if type(version) is not int:
            errors.append(f"{path.name}: {where}: schema_version {_shown(version)} is "
                          f"{_json_type(version)}, not an integer; this validator knows "
                          f"versions {MACHINE_VERSIONS}")
        elif version == 1:
            errors.extend(check_machine_v1(path, where, machine))
        elif version == 0:
            errors.extend(check_machine_v0(path, where, machine, schema_v0))
        else:
            errors.append(f"{path.name}: {where}: schema_version {_shown(version)} is not a "
                          f"version this validator knows (it knows {MACHINE_VERSIONS}); "
                          "refusing rather than guessing which rules apply")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parts", type=Path, default=ROOT.parent / "OpenPartsCore")
    parser.add_argument("--inventory", type=Path, default=None,
                        help="left out: the inventory in the store OBC_STORE names, else "
                             "the shipped example")
    parser.add_argument("--machines", type=Path, default=None,
                        help="left out: the machines file in the store OBC_STORE names, "
                             "else the shipped example")
    parser.add_argument("--write-v1-schema", action="store_true",
                        help="write schema/project.v1.schema.json from the version 1 tables "
                             "and exit")
    parser.add_argument("--write-machine-v1-schema", action="store_true",
                        help="write schema/machine.v1.schema.json from the machine record's "
                             "version 1 tables and exit")
    parser.add_argument("--write-inventory-v1-schema", action="store_true",
                        help="write schema/inventory.v1.schema.json from the inventory's "
                             "version 1 tables and exit")
    parser.add_argument("--write-inventory-proposal-v1-schema", action="store_true",
                        help="write schema/inventory-proposal.v1.schema.json from the "
                             "proposal's version 1 tables and exit")
    parser.add_argument("--alternates", action="store_true",
                        help="print where every wired pin goes on each alternate, not only "
                             "the pins that need wiring by hand (ADR-0024)")
    args = parser.parse_args()

    if args.write_inventory_proposal_v1_schema:
        target = ROOT / "schema" / "inventory-proposal.v1.schema.json"
        target.write_text(proposal_schema_v1_text(), encoding="utf-8", newline="\n")
        print(f"wrote {target.relative_to(ROOT).as_posix()}")
        return 0

    if args.write_inventory_v1_schema:
        target = ROOT / "schema" / "inventory.v1.schema.json"
        target.write_text(inventory_schema_v1_text(), encoding="utf-8", newline="\n")
        print(f"wrote {target.relative_to(ROOT).as_posix()}")
        return 0

    if args.write_machine_v1_schema:
        target = ROOT / "schema" / "machine.v1.schema.json"
        target.write_text(machine_schema_v1_text(), encoding="utf-8", newline="\n")
        print(f"wrote {target.relative_to(ROOT).as_posix()}")
        return 0

    if args.write_v1_schema:
        target = ROOT / "schema" / "project.v1.schema.json"
        target.write_text(schema_v1_text(), encoding="utf-8", newline="\n")
        print(f"wrote {target.relative_to(ROOT).as_posix()}")
        return 0

    try:
        inventory = store.resolve("inventory", args.inventory)
        machines = store.resolve("machines", args.machines)
    except store.StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    notice = store.example_notice(inventory, machines)
    if notice:
        print(notice, file=sys.stderr)

    provides = load_provides(args.parts)
    pins = load_pins(args.parts)
    functions = load_pin_functions(args.parts)
    ids, capabilities = set(provides), set().union(*provides.values())
    failures, counts = [], {key: 0 for key in WIRE_END_COUNTS}
    swaps = []

    projects = sorted((ROOT / "data" / "projects").glob("*.json"))
    if not projects:
        print("no projects found under data/projects", file=sys.stderr)
        return 1
    for path in projects:
        found = check_project(path, ids, capabilities, provides, pins, counts)
        failures.extend(found)
        if not found:
            project = json.loads(path.read_text(encoding="utf-8"))
            if project.get("schema_version") == 1:
                swaps.extend((path.name, row) for row in alternate_pin_map(project, functions))

    if inventory.path.exists():
        failures.extend(check_inventory(inventory.path, ids))
    machine_count = 0
    if machines.path.exists():
        failures.extend(check_machines(machines.path))
        machine_count = len(
            json.loads(machines.path.read_text(encoding="utf-8")).get("machines", []))

    for failure in failures:
        print(f"FAIL {failure}")
    print(
        f"{len(projects)} project(s) checked against {len(ids)} registry part(s) "
        f"and {len(capabilities)} capability token(s), plus {machine_count} machine(s); "
        f"{'all valid' if not failures else str(len(failures)) + ' problem(s)'}"
    )
    print(
        f"wire ends: {counts['checked']} checked against their part's pin list, "
        f"{counts['unchecked']} unchecked (the part's record lists no pins), "
        f"{counts['unlisted']} unlisted (the part's list leaves pins out, and does not "
        "name this one)"
    )
    tally = {outcome: 0 for outcome in ALTERNATE_OUTCOMES}
    for _, row in swaps:
        tally[row["outcome"]] += 1
    print(
        f"alternates: {tally['mapped']} wired pin(s) map to one pin of the alternate by a "
        f"shared function; {tally['none']} share a function with none, {tally['several']} "
        f"with several, {tally['clash']} clash, {tally['not compared']} not compared"
    )
    for name, row in swaps:
        if args.alternates or row["outcome"] != "mapped":
            print(f"  {alternate_line(name, row)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
