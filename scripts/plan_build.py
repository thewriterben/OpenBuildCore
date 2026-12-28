#!/usr/bin/env python3
"""plan-build: a preview of one build, before anything is bought or printed.

    python scripts/plan_build.py <project-id> --as-of YYYY-MM-DD --max-age-days N
    python scripts/plan_build.py --manifest FILE --as-of YYYY-MM-DD --max-age-days N
        [--spec FILE] [--inventory F] [--machines F] [--parts DIR] [--json]
    python scripts/plan_build.py <project-id> --swap REF=ALTERNATE --as-of ... (as above)

The preview joins what this repository already answers: what the build needs
and what is on hand (advisor.py), what must be bought and where its author last
saw it for sale (sourcing.py), the steps that carry a hazard, the tools and
skills the manifest names, and the refusal categories the project declares.
What a manifest cannot supply is reported as not recorded, with the reason,
and never estimated: print time and filament mass are the two today.

It is a read. Nothing here opens a file for writing, reaches a network or
changes the inventory.

It is also where a declared refusal category is checked against the list
(ADR-0014). The list is ProjectBINGO's, in `v3/specs/REFUSAL-CATEGORIES.md`,
and no copy of it is kept here (ADR-0007): the file is read on every run and
its hash is shown in the preview. A preview is declined, with the reason in
the result, when

* the list cannot be read, or its table is not in the form expected (the
  check is never skipped, so this declines every project);
* the manifest does not pass the validator;
* the project declares a category the list refuses network-wide;
* the project declares an id that is neither on the list nor `none`;
* nobody declared anything and the project is not from the catalogue;
* a swap was asked for and swap_part refused it.

`--swap REF=ALTERNATE` previews a catalogue project with one bom line's part
replaced by one of its alternates, as swap_part.py prints it (ADR-0026). The
swapped manifest is still the catalogue's, so what it declares, its steps and
its hazards are the ones written for the project as shipped; the preview says
so in its `swap` block. Nothing is written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import advisor  # noqa: E402
import machines as machines_lib  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402

ROOT = advisor.ROOT
CATALOGUE = ROOT / "data" / "projects"
# A sibling, as advisor.DEFAULT_PARTS is. There is no fallback: a spec that is
# not there declines the preview.
DEFAULT_SPEC = ROOT.parent / "ProjectBINGO" / "v3" / "specs" / "REFUSAL-CATEGORIES.md"

NONE = "none"
# The table plan-build expects in the spec, and the stances it knows how to
# read. A stance in any other words is not guessed at: the table is then not
# in the expected form, and every preview is declined.
TABLE_HEADER = ("category id", "covers", "default network stance")
STANCE_REFUSED = "refuse network-wide"
STANCE_CONDITIONAL = ("refuse unless", "node opt-in")
HASH_BASIS = "SHA-256 of the file with CRLF line endings read as LF, as it is committed"

_SEPARATOR_RE = re.compile(r":?-{3,}:?")
_CATEGORY_RE = validate.V1_RE["policy_category"]


class RefusalListError(Exception):
    """The refusal list could not be read, or is not in the expected form."""


def _cells(line: str) -> list | None:
    """The cells of one Markdown table row, or None when the line is not one."""
    inner = line.strip()
    if len(inner) < 2 or not (inner.startswith("|") and inner.endswith("|")):
        return None
    return [cell.strip() for cell in inner[1:-1].split("|")]


def read_refusal_list(spec_path: Path) -> dict:
    """ProjectBINGO's refusal categories, read from its spec, with the file's hash.

    Raises RefusalListError, naming the file, when the file cannot be read or
    its table is not the one expected. Nothing is repaired: a row that cannot
    be read is a reason to stop, since a category dropped in silence would
    read as a category permitted.
    """
    spec_path = Path(spec_path)

    def bad(message: str) -> RefusalListError:
        return RefusalListError(f"{spec_path}: {message}")

    try:
        raw = spec_path.read_bytes()
    except OSError as exc:
        raise RefusalListError(
            f"the refusal list cannot be read at {spec_path}: {exc.strerror or exc}") from None
    committed = raw.replace(b"\r\n", b"\n")
    try:
        lines = committed.decode("utf-8").split("\n")
    except UnicodeDecodeError:
        raise bad("is not UTF-8 text") from None

    heads = [index for index, line in enumerate(lines)
             if [cell.lower() for cell in _cells(line) or []] == list(TABLE_HEADER)]
    if len(heads) != 1:
        raise bad(f"expected one table headed {' | '.join(TABLE_HEADER)}, found {len(heads)}")
    separator = _cells(lines[heads[0] + 1]) if heads[0] + 1 < len(lines) else None
    if (separator is None or len(separator) != len(TABLE_HEADER)
            or not all(_SEPARATOR_RE.fullmatch(cell) for cell in separator)):
        raise bad("the category table's header is not followed by a separator row")

    categories: dict[str, dict] = {}
    for number, line in enumerate(lines[heads[0] + 2:], start=heads[0] + 3):
        cells = _cells(line)
        if cells is None:
            break
        where = f"line {number} of the category table"
        if len(cells) != len(TABLE_HEADER):
            raise bad(f"{where} has {len(cells)} cells, not {len(TABLE_HEADER)}")
        id_cell, covers, stance_cell = cells
        category = id_cell[1:-1] if re.fullmatch(r"`[^`]+`", id_cell) else None
        if category is None or category == NONE or not _CATEGORY_RE.fullmatch(category):
            raise bad(f"{where}: {id_cell!r} is not a category id in backticks")
        if category in categories:
            raise bad(f"{where}: the category {category} is listed twice")
        if not covers:
            raise bad(f"{where}: {category} does not say what it covers")
        stance = stance_cell[2:-2].strip() if re.fullmatch(r"\*\*.+\*\*", stance_cell) \
            else stance_cell
        if stance == STANCE_REFUSED:
            refused = True
        elif any(stance == form or stance.startswith(form + " ") for form in STANCE_CONDITIONAL):
            refused = False
        else:
            raise bad(f"{where}: the stance of {category}, {stance_cell!r}, is not one "
                      f"plan-build reads ({STANCE_REFUSED!r}, or one that starts "
                      + " or ".join(repr(form) for form in STANCE_CONDITIONAL) + ")")
        categories[category] = {"id": category, "covers": covers, "stance": stance,
                                "refused_network_wide": refused}
    if not categories:
        raise bad("the category table has no rows")

    return {
        "path": str(spec_path),
        "sha256": hashlib.sha256(committed).hexdigest(),
        "hash_basis": HASH_BASIS,
        "categories": categories,
    }


def declaration_of(project: dict, from_catalogue: bool) -> tuple[list | None, str | None, str]:
    """What the project declares, who declared it, and on what basis.

    A list in the manifest is the declaration. With no list (the field absent,
    or null), only the catalogue has said anything: a manifest loaded from this
    repository's catalogue declares `none` by being there (ADR-0007, ADR-0008).
    A manifest from anywhere else with no list has no declaration at all, and
    it is not read as `none`, whatever its own `trust` field says: that field
    is a claim a file makes about itself (ADR-0008).
    """
    declared = project.get("policy_categories")
    if declared is not None:
        return list(declared), "manifest", "the manifest's policy_categories"
    version = advisor.manifest_version(project)
    if from_catalogue and (version == 0 or project.get("trust") == "catalogue"):
        return [NONE], "catalogue", (
            "the manifest lists no category and is in this repository's catalogue, "
            "whose entries declare none by being there (ADR-0007, ADR-0008)")
    return None, None, (
        "the manifest lists no category and was not loaded from this repository's "
        "catalogue, so nobody has declared anything for it")


def listed_category_decline(row: dict) -> dict | None:
    """Why a category that IS on the list declines the preview, or None when it does not."""
    if row["refused_network_wide"]:
        return {
            "code": "category-refused-network-wide",
            "category": row["id"],
            "reason": (f"the project declares {row['id']} ({row['covers']}), which the "
                       f"list refuses network-wide"),
        }
    # On the list with any other stance (the spec's "refuse unless ..." and
    # "node opt-in" rows): the preview goes ahead and shows the category with
    # the spec's stance word for word. Benji's choice, 2026-12-16 (ADR-0014).
    # Those stances say which node of a network takes a job, and a preview
    # on one bench has no node to ask.
    return None


def check_declaration(project: dict, from_catalogue: bool,
                      refusal_list: dict | None) -> tuple[dict, list]:
    """The preview's refusal block, and every reason the declaration declines it.

    `refusal_list` is None when the list could not be read. The declared ids
    are then shown as written and none is checked; the caller has already
    declined for the unreadable list.
    """
    declared, declared_by, basis = declaration_of(project, from_catalogue)
    block = {
        "list": None if refusal_list is None else {
            "path": refusal_list["path"],
            "sha256": refusal_list["sha256"],
            "hash_basis": refusal_list["hash_basis"],
            "categories_listed": len(refusal_list["categories"]),
        },
        "declared": declared,
        "declared_by": declared_by,
        "basis": basis,
        "categories": None,
    }
    declines: list[dict] = []
    if declared is None:
        declines.append({
            "code": "no-declaration",
            "reason": (f"{basis}. A person has to declare the refusal categories of a "
                       "project that is not from the catalogue: the ones that apply, or "
                       f"[\"{NONE}\"]. An absent or null list is not read as {NONE}"),
        })
        return block, declines
    if refusal_list is None:
        return block, declines

    block["categories"] = []
    for category in declared:
        row = refusal_list["categories"].get(category)
        if category == NONE:
            block["categories"].append({"id": NONE, "on_list": None, "verdict": "none-declared"})
        elif row is None:
            block["categories"].append({"id": category, "on_list": False,
                                        "verdict": "not-on-list"})
            declines.append({
                "code": "category-not-on-list",
                "category": category,
                "reason": (f"the project declares {category!r}, which is neither on the "
                           f"refusal list nor {NONE}. An id the list does not hold is "
                           "not read as permitted: it may be a misspelling of one it does"),
            })
        else:
            decline = listed_category_decline(row)
            block["categories"].append({
                "id": category, "on_list": True, "covers": row["covers"],
                "stance": row["stance"],
                "verdict": decline["code"] if decline else "listed-not-refused-network-wide",
            })
            if decline:
                declines.append(decline)
    return block, declines


def _not_recorded(reason: str) -> dict:
    return {"status": "not_recorded", "reason": reason}


def hazards_of(project: dict) -> dict:
    """The project's safety block and every step that carries a hazard.

    No record is not the same as no hazard, so a manifest that records neither
    steps nor a safety block says exactly that.
    """
    if advisor.manifest_version(project) == 0:
        return _not_recorded("a version 0 manifest has no steps and no safety block, so "
                             "it records no hazards; that is not a statement that the "
                             "build has none")
    safety, steps = project.get("safety"), project.get("steps") or []
    if safety is None and not steps:
        return _not_recorded("the manifest's safety is null and it has no steps, so it "
                             "records no hazards; that is not a statement that the build "
                             "has none")
    return {
        "status": "recorded",
        "level": (safety or {}).get("level"),
        "project": list((safety or {}).get("hazards") or []),
        "steps": [{"n": step.get("n"), "text": step.get("text"), "hazards": step["hazards"]}
                  for step in steps if step.get("hazards")],
    }


def names_of(project: dict, field: str) -> dict:
    """The tools or the skills a manifest names."""
    if advisor.manifest_version(project) == 0:
        return _not_recorded(f"a version 0 manifest has no {field} field")
    named = project.get(field)
    if named is None:
        return {"status": "none_named", "reason": f"the manifest's {field} is null"}
    return {"status": "recorded", "items": list(named)}


def printing_of(project: dict, result: dict) -> dict:
    """What is printed or made, and the two amounts no manifest records."""
    printed = [{key: part.get(key) for key in ("ref", "model", "file", "material")}
               for part in project.get("printed_parts") or []]
    if not printed and not result["fabricate"]:
        nothing = {"status": "nothing_to_make",
                   "reason": "the manifest names no part to print or make"}
        return {"printed_parts": [], "time": nothing, "filament_mass_g": nothing}
    return {
        "printed_parts": printed,
        "time": _not_recorded(
            "print time is never modelled from a part's size (ADR-0005): it comes from "
            "slicing the part for one machine, and no manifest carries a slice record"),
        "filament_mass_g": _not_recorded(advisor.MASS_BASIS),
    }


def wiring_of(project: dict, registry: dict) -> dict:
    """The manifest's wires, each end with the part its ref names, and the counts.

    An end is `checked` when the validator has held it to that part's pin
    list. It is not where the part's record lists no pins (ADR-0023), or where
    the record's list leaves pins out and does not name this one (ADR-0042):
    the pin is then the manifest's word, which nobody has compared with a
    record. `counted` says which of the three it is, in the validator's words
    (validate.WIRE_END_COUNTS), and the counts are the ones the validator
    keeps for the same ends.
    """
    if advisor.manifest_version(project) == 0:
        return _not_recorded("a version 0 manifest has no wiring field")
    wiring = project.get("wiring")
    if wiring is None:
        return {"status": "none_named", "reason": "the manifest's wiring is null"}
    parts = {line["ref"]: line["part_id"] for line in project.get("bom") or []}
    counts = {key: 0 for key in validate.WIRE_END_COUNTS}

    def end_of(end: str) -> dict:
        ref, pin = end.split(".", 1)
        part = parts[ref]
        names = validate.pins_of(registry[part]) if part in registry else None
        counted = validate.wire_end_count(pin, names)
        counts[counted] += 1
        return {"end": end, "ref": ref, "pin": pin, "part_id": part,
                "checked": counted == "checked", "counted": counted}

    wires = [{"net": wire["net"], "from": end_of(wire["from"]), "to": end_of(wire["to"])}
             for wire in wiring]
    return {"status": "recorded", "wires": wires, "counts": counts,
            "diagram": diagram_of(wires)}


# What net_voltage flags a net with (net_flag). Each refuses nothing.
NO_SHARED_VOLTAGE = "no shared voltage"
PAD_VOLTAGES_DIFFER = "pad voltages differ"
PAD_VOLTAGE_OUTSIDE = "pad voltage outside range"
VOLTAGE_FLAGS = (NO_SHARED_VOLTAGE, PAD_VOLTAGES_DIFFER, PAD_VOLTAGE_OUTSIDE)


def voltage_of(project: dict, registry: dict) -> dict:
    """Each net the manifest's wiring makes, with the voltage its pins' records
    state for it, and a flag where they do not agree (ADR-0037, ADR-0043).

    A wire joins its two ends, so every pin on a net is at one voltage. The
    nets are in the order the wires first name them, each with `pins`: each
    end on the net, in the order the wires first name it, whose module record
    gives the pin a voltage range, with that `range`, [min_v, max_v], the
    range the pin works at. `shared` is the range all of them hold, the
    highest min_v to the lowest max_v; None when they hold no voltage in
    common, or when no pin on the net states a range.

    `pads` holds each end on a board whose record states what the pad
    carries (validate.pin_voltages_of): its `nominal_v` where the record
    names one figure, as for a 5 V pad, or its `range`, the other of the two
    being None. What a pad carries is not a range a pin works at, and a
    figure has no tolerance, so a pad is never part of `shared`.

    `flag` is one of VOLTAGE_FLAGS, or None (net_flag). "no shared voltage":
    no one voltage is in every pin's range. Only then (Benji's choice): a
    shared range of one voltage is still one the build can meet. "pad voltage
    outside range": what a pad carries holds no voltage of the shared range,
    so a figure is outside it (Benji's choice) or a pad's range is wholly
    outside it. "pad voltages differ": two pads on the net carry no voltage
    in common, as two figures that are not equal. A figure inside the shared
    range is not flagged, and neither is a pad's range that the shared range
    holds in part. Neither silence is a finding that the pad fits: nobody
    stated how far a pad's voltage is from its figure.

    `not_stated` names each end whose record states no voltage for its pin:
    a ground or no_connect pin, a board pad whose source states none, or a
    pad that a board's list does not name. `unread` names each ref whose part
    has no record or whose record lists no pins. Neither is judged (Benji's
    choice), and nothing is taken from a pin's or a net's name. A flag refuses
    nothing.
    """
    if advisor.manifest_version(project) == 0:
        return _not_recorded("a version 0 manifest has no wiring field")
    wiring = project.get("wiring")
    if wiring is None:
        return {"status": "none_named", "reason": "the manifest's wiring is null"}
    parts = {line["ref"]: line["part_id"] for line in project.get("bom") or []}
    nets = {}
    for wire in wiring:
        for end in (wire["from"], wire["to"]):
            nets.setdefault(wire["net"], {}).setdefault(end, None)
    return {"status": "recorded",
            "nets": [net_voltage(net, ends, parts, registry) for net, ends in nets.items()]}


def net_voltage(net: str, ends, parts: dict, registry: dict) -> dict:
    """One net of voltage_of: its pins' ranges and the range they share, what
    its pads carry, and its flag."""
    pins, pads, not_stated, unread = [], [], [], {}
    for end in ends:
        ref, pin = end.split(".", 1)
        record = registry.get(parts[ref])
        voltages = validate.pin_voltages_of(record) if record else None
        if voltages is None:
            unread.setdefault(ref, None)
            continue
        if voltages.get(pin) is None:
            not_stated.append(end)
            continue
        kind, stated = voltages[pin]
        if kind == validate.WORKS_AT:
            pins.append({"end": end, "part_id": parts[ref], "range": list(stated)})
        else:
            ranged = isinstance(stated, tuple)
            pads.append({"end": end, "part_id": parts[ref],
                         "nominal_v": None if ranged else stated,
                         "range": list(stated) if ranged else None})
    low = max((p["range"][0] for p in pins), default=None)
    high = min((p["range"][1] for p in pins), default=None)
    apart = bool(pins) and low > high
    shared = [low, high] if pins and not apart else None
    spans = [pad_span(pad) for pad in pads]
    differ = bool(spans) and max(lo for lo, _ in spans) > min(hi for _, hi in spans)
    outside = bool(shared) and any(pad_outside(pad, shared) for pad in pads)
    return {"net": net, "pins": pins, "pads": pads, "shared": shared,
            "flag": net_flag(apart, differ, outside),
            "not_stated": not_stated, "unread": list(unread)}


def pad_span(pad: dict) -> tuple:
    """The lowest and the highest voltage a pad's record says it carries, for
    asking whether two stated voltages have one in common, and for nothing
    else: a figure gives itself twice, which claims no tolerance and is never
    given out as a range (OpenPartsCore ADR-0012)."""
    if pad["range"] is None:
        return (pad["nominal_v"], pad["nominal_v"])
    return tuple(pad["range"])


def pad_outside(pad: dict, shared: list) -> bool:
    """Whether what a pad carries holds no voltage of a shared range. The
    range's ends are in it, as ranges that meet at one voltage share it
    (ADR-0037). A pad's range that the shared range holds in part is not
    outside: the record does not say which of its voltages the pad carries."""
    low, high = pad_span(pad)
    return high < shared[0] or low > shared[1]


def net_flag(apart: bool, differ: bool, outside: bool) -> str | None:
    """The flag of one net, one of VOLTAGE_FLAGS, or None (ADR-0043).

    apart: the pins' ranges hold no voltage in common. differ: the pads on
    the net carry no voltage in common. outside: what some pad carries holds
    no voltage of the range the pins share; never true together with apart,
    since pins that are apart share no range. A net can meet more than one
    of the three and carries one flag: this function says which.
    """
    if apart:
        return NO_SHARED_VOLTAGE  # ADR-0037's flag, whatever the pads carry
    if differ:
        return PAD_VOLTAGES_DIFFER  # before outside (Benji's choice): its line names every pad
    if outside:
        return PAD_VOLTAGE_OUTSIDE
    return None


def flag_words(net: dict) -> str:
    """What a flagged net's line says after the net's name (voltage_lines)."""
    pins = ", ".join(f"{p['end']} {validate.volts(p['range'])}" for p in net["pins"])

    def named(pads) -> str:
        return ", ".join(
            f"{pad['end']} "
            + (validate.volts(pad["range"]) if pad["range"] else f"{pad['nominal_v']:g} V")
            for pad in pads)

    if net["flag"] == NO_SHARED_VOLTAGE:
        return ("no voltage is in every pin's range: " + pins
                + (f"; pads: {named(net['pads'])}" if net["pads"] else ""))
    if net["flag"] == PAD_VOLTAGES_DIFFER:
        return ("the pads carry no voltage in common: " + named(net["pads"])
                + (f"; pins: {pins}" if pins else ""))
    return (f"a pad's voltage is outside the range the pins share, "
            f"{validate.volts(net['shared'])}: "
            + named(pad for pad in net["pads"] if pad_outside(pad, net["shared"]))
            + f"; pins: {pins}")


def voltage_lines(voltage: dict) -> list:
    """The voltage block as the text view's lines: one for each flagged net and
    none otherwise (Benji's choice), so a preview with no flag reads as before."""
    if voltage["status"] != "recorded":
        return []
    return [f"  voltage: {net['net']}: {flag_words(net)}"
            + (f"; not read, no pin list: {', '.join(net['unread'])}"
               if net["unread"] else "")
            for net in voltage["nets"] if net["flag"]]


def i2c_of(project: dict, registry: dict) -> dict:
    """The I2C buses the manifest's wiring makes, each module on them with the
    address it should answer on, and each pair that can clash (ADR-0034).

    A bus is a net that a wired pin whose record gives it the function i2c_sda
    is on; the modules on it are the refs with such a pin there, in the order
    the wires first name them. A board's pads are read for their names only,
    not their functions (ADR-0042), so a board is never one of them. Each module carries its
    record's `module.i2c`: `addresses`, every address it can answer on, and
    `default`, the one with nothing strapped; both are None when the record
    states none. Which address a module is strapped to is in no record, so
    with nothing strapped and none of its address pins on a wire, the default
    is the address a scan of the bus should find. Each module also carries
    `address_pins`: each address_select pin of its record, in the record's
    order, with the `nets` the wires put it on, in the order the wires name
    them; None when its record lists no address_select pin. When any of them
    is on a wire, whatever its other functions (Benji's choice of every wired
    one), the default may not hold (Benji's choice of withdrawing it,
    ADR-0038): the text view says so where the default is stated, and names
    the pin and its nets without judging their names (Benji's choice), so a
    pin wired to ground counts as any other. `unread` names each other ref wired to the bus's net whose part
    has no record or no module pin list, as the board has none: whether it
    answers on the bus is not known.

    Each pair of modules on a bus is flagged "clash" when their defaults are the
    same and neither has an address pin on a wire, so they collide with nothing
    strapped, and "could clash" when the defaults differ, one is not stated or
    one may not hold, but their addresses overlap, so strapping could make them
    collide (Benji's choice of the two levels). A flag refuses nothing.

    Each module also carries `clock`: each i2c_scl pin of its record, in the
    record's order, with the `nets` the wires put it on, in the order the wires
    name them; None when its record lists no i2c_scl pin. `clock_flags`, apart
    from the address `flags` (Benji's choice), names each clock wired wrong
    (Benji's choice of the three): "split" when no net is common to the clocks
    of all the modules on a bus with a wired clock, "not wired" when none of a
    module's clock pins is on a wire, and "on a data net" when a clock pin is
    on a net that is a bus's data net, naming the modules whose data is there,
    as when SDA and SCL are swapped on some of the modules, each of which then
    lands on a bus apart where no pair shows it. Which side of such a swap is
    wrong cannot be told, so both are flagged. A record
    does not say which clock pin goes with which data pin, so a module with two
    is judged by whether any of its clock nets is shared. A swap on every
    module of a bus looks like a bus wired right, unless the clocks then land
    on another bus's data net: the board's end is not read and net names are
    not judged. A clock flag refuses nothing either.
    """
    if advisor.manifest_version(project) == 0:
        return _not_recorded("a version 0 manifest has no wiring field")
    wiring = project.get("wiring")
    if wiring is None:
        return {"status": "none_named", "reason": "the manifest's wiring is null"}
    parts = {line["ref"]: line["part_id"] for line in project.get("bom") or []}
    buses, unlisted, pin_nets = {}, {}, {}
    for wire in wiring:
        for end in (wire["from"], wire["to"]):
            ref, pin = end.split(".", 1)
            pin_nets.setdefault((ref, pin), {}).setdefault(wire["net"], None)
    for wire in wiring:
        for end in (wire["from"], wire["to"]):
            ref, pin = end.split(".", 1)
            record = registry.get(parts[ref])
            functions = validate.pin_functions_of(record) if record else None
            if not functions:
                unlisted.setdefault(wire["net"], {}).setdefault(ref, None)
            if not functions or "i2c_sda" not in functions.get(pin, ()):
                continue
            i2c = record["module"].get("i2c")
            buses.setdefault(wire["net"], {}).setdefault(ref, {
                "ref": ref, "pin": pin, "part_id": parts[ref],
                "addresses": sorted(i2c["addresses_7bit"]) if i2c else None,
                "default": i2c.get("default_7bit") if i2c else None,
                "clock": pins_of("i2c_scl", ref, functions, pin_nets),
                "address_pins": pins_of("address_select", ref, functions, pin_nets),
            })
    return {"status": "recorded", "buses": [
        {"net": net, "modules": list(modules.values()),
         "flags": address_flags(list(modules.values())),
         "clock_flags": clock_flags(list(modules.values()),
                                    {bus: list(on) for bus, on in buses.items()}),
         "unread": list(unlisted.get(net, {}))}
        for net, modules in buses.items()]}


def pins_of(function: str, ref: str, functions: dict, pin_nets: dict) -> list | None:
    """Each of a module's pins with `function`, in its record's order, with the
    nets the wires put it on; None when its record lists no such pin."""
    pins = [pin for pin, has in functions.items() if function in has]
    if not pins:
        return None
    return [{"pin": pin, "nets": list(pin_nets.get((ref, pin), {}))} for pin in pins]


def strapped(module: dict) -> bool:
    """Whether any of a module's address pins is on a wire, so its default may
    not hold (ADR-0038)."""
    return any(pin["nets"] for pin in module.get("address_pins") or ())


def clock_nets_of(module: dict) -> list:
    """Every net a module's clock pins are on, in order, without repeats."""
    return list(dict.fromkeys(net for clock in module["clock"] or () for net in clock["nets"]))


def clock_flags(modules: list, data_nets: dict) -> list:
    """Each clock wired wrong on one bus, as i2c_of describes. `data_nets`
    gives each bus's data net and the refs whose data is on it."""
    flags = []
    wired = [m for m in modules if clock_nets_of(m)]
    if len(wired) > 1 and not set.intersection(*(set(clock_nets_of(m)) for m in wired)):
        flags.append({"flag": "split", "refs": [m["ref"] for m in wired],
                      "nets": list(dict.fromkeys(n for m in wired for n in clock_nets_of(m)))})
    for m in modules:
        if m["clock"] is None:
            continue
        if not clock_nets_of(m):
            flags.append({"flag": "not wired", "refs": [m["ref"]],
                          "pins": [clock["pin"] for clock in m["clock"]]})
        on_data = [clock for clock in m["clock"]
                   if any(net in data_nets for net in clock["nets"])]
        if on_data:
            flags.append({"flag": "on a data net", "refs": [m["ref"]],
                          "pins": [clock["pin"] for clock in on_data],
                          "nets": list(dict.fromkeys(net for clock in on_data
                                                     for net in clock["nets"]
                                                     if net in data_nets))})
            flags[-1]["data"] = list(dict.fromkeys(
                ref for net in flags[-1]["nets"] for ref in data_nets[net]))
    return flags


def address_flags(modules: list) -> list:
    """Each pair of modules on one bus that can clash, as i2c_of describes."""
    flags = []
    for i, first in enumerate(modules):
        for second in modules[i + 1:]:
            refs = [first["ref"], second["ref"]]
            if (first["default"] is not None and first["default"] == second["default"]
                    and not strapped(first) and not strapped(second)):
                flags.append({"refs": refs, "flag": "clash",
                              "addresses": [first["default"]]})
                continue
            shared = sorted(set(first["addresses"] or ()) & set(second["addresses"] or ()))
            if shared:
                flags.append({"refs": refs, "flag": "could clash", "addresses": shared})
    return flags


def _hex(address: int) -> str:
    return f"0x{address:02X}"


def i2c_lines(i2c: dict) -> list:
    """The i2c block as the text view's lines."""
    if i2c["status"] != "recorded":
        return [f"  i2c: {i2c['status']}: {i2c['reason']}"]
    if not i2c["buses"]:
        return ["  i2c: no wired pin is an I2C data pin in its part record"]

    def module(m: dict) -> str:
        if m["addresses"] is None:
            return f"{m['ref']} address not stated"
        can = ", ".join(_hex(a) for a in m["addresses"])
        default = ("default not stated" if m["default"] is None
                   else _hex(m["default"]) + (" may not hold" if strapped(m) else ""))
        return f"{m['ref']} {default} (can be {can})"

    count = len(i2c["buses"])
    out = [f"  i2c: {count} bus{'es' if count != 1 else ''}; with nothing strapped, "
           "a scan should find each default"]
    for bus in i2c["buses"]:
        out.append(f"    {bus['net']}: " + ", ".join(module(m) for m in bus["modules"])
                   + ("" if bus["flags"] else "; no clash")
                   + (f"; not read, no module pin list: {', '.join(bus['unread'])}"
                      if bus["unread"] else ""))
        out.extend(address_pin_line(m) for m in bus["modules"] if strapped(m))
        for flag in bus["flags"]:
            first, second = flag["refs"]
            shared = ", ".join(_hex(a) for a in flag["addresses"])
            out.append(f"      clash: {first} and {second} both answer on {shared} "
                       "with nothing strapped" if flag["flag"] == "clash" else
                       f"      could clash: {first} and {second} can both answer on "
                       f"{shared}, by strapping")
        out.extend(clock_line(flag, bus["modules"]) for flag in bus["clock_flags"])
    return out


def address_pin_line(module: dict) -> str:
    """A module's wired address pins as a line of the text view, each with its
    nets, whose names are not judged (ADR-0038)."""
    wired = [pin for pin in module["address_pins"] if pin["nets"]]
    pins = ", ".join(f"{pin['pin']} is on {' and '.join(pin['nets'])}" for pin in wired)
    return (f"      address pin{'s' if len(wired) > 1 else ''} wired: "
            f"{module['ref']}'s {pins}")


def clock_line(flag: dict, modules: list) -> str:
    """One clock flag as a line of the text view."""
    if flag["flag"] == "split":
        clocks = {m["ref"]: clock_nets_of(m) for m in modules}
        on = ", ".join(f"{ref} on {' and '.join(clocks[ref])}" for ref in flag["refs"])
        return f"      clock split: {on}"
    ref, pins = flag["refs"][0], " and ".join(flag["pins"])
    pin, verb = ("pins", "are") if len(flag["pins"]) > 1 else ("pin", "is")
    if flag["flag"] == "not wired":
        return f"      clock not wired: {ref}'s clock {pin} {pins} {verb} on no wire"
    data = flag["data"]
    whose = (f"{data[0]} has its" if len(data) == 1
             else f"{', '.join(data[:-1])} and {data[-1]} have their")
    return (f"      clock on a data net: {ref}'s clock {pin} {pins} {verb} on "
            f"{' and '.join(flag['nets'])}, where {whose} data")


def diagram_of(wires: list) -> str:
    """The wires drawn as Mermaid flowchart text (ADR-0030).

    One box per ref, labelled with the ref and the part it names, in the order
    the wires first name them; one line per wire, labelled with its net and both
    pins. A wire is drawn solid only when both its ends are checked against a pin
    list, and dotted otherwise, so the picture claims no more than the counts do.
    Every label is quoted and every box id is the ref behind a prefix, so a ref
    such as `end` cannot be read as a Mermaid keyword; the manifest's patterns
    for refs, pins, nets and part ids allow no quote or bar.
    """
    lines = ["flowchart LR",
             "  %% solid: both ends checked against a pin list; dotted: one or both not"]
    parts: dict = {}
    for wire in wires:
        for end in (wire["from"], wire["to"]):
            parts.setdefault(end["ref"], end["part_id"])
    for ref, part in parts.items():
        lines.append(f'  ref_{ref}["{ref}: {part}"]')
    for wire in wires:
        start, finish = wire["from"], wire["to"]
        link = "---" if start["checked"] and finish["checked"] else "-.-"
        lines.append(f'  ref_{start["ref"]} {link}|"{wire["net"]}: {start["pin"]} to '
                     f'{finish["pin"]}"| ref_{finish["ref"]}')
    return "\n".join(lines)


def _declined(project_id, name, refusal: dict, declines: list) -> dict:
    return {"preview": "plan-build", "project": project_id, "name": name,
            "status": "declined", "declined": declines, "refusal": refusal}


# How the reason ends when a caller gives nothing: what is then not given.
NOT_PREVIEWED = "no project is previewed"


def _read_list(spec_path: Path, so: str) -> tuple[dict | None, list]:
    try:
        return read_refusal_list(spec_path), []
    except RefusalListError as exc:
        return None, [{
            "code": "refusal-list-unreadable",
            "reason": (f"{exc}. The declared categories cannot be checked against the "
                       f"list, and the check is never skipped, so {so}"),
        }]


def refusal_of(project: dict, from_catalogue: bool, spec_path: Path,
               so: str = NOT_PREVIEWED) -> tuple[dict, list]:
    """The refusal check on a manifest the validator has passed: the refusal
    block, and every reason the project is declined, empty when it is not.

    build_steps asks here too, so it gives no steps for a project the preview
    declines (ADR-0040). so says what the caller does not give without a list.
    """
    refusal_list, declines = _read_list(spec_path, so)
    refusal, more = check_declaration(project, from_catalogue, refusal_list)
    return refusal, declines + more


def refusal_unread(spec_path: Path, decline: dict,
                   so: str = NOT_PREVIEWED) -> tuple[dict, list]:
    """The same pair for a manifest that was not read as a build: decline, and
    a list that cannot be read too, with the list's block as far as it was read."""
    refusal_list, declines = _read_list(spec_path, so)
    declines.append(decline)
    return {"list": None if refusal_list is None else {
        "path": refusal_list["path"], "sha256": refusal_list["sha256"],
        "hash_basis": refusal_list["hash_basis"],
        "categories_listed": len(refusal_list["categories"]),
    }, "declared": None, "declared_by": None,
        "basis": "the manifest was not read", "categories": None}, declines


def manifest_invalid(manifest_path: Path, errors: list) -> dict:
    """The decline of a manifest the validator does not pass."""
    return {
        "code": "manifest-invalid",
        "reason": (f"{manifest_path.name} does not pass the manifest validator, so "
                   "nothing in it is read as a build"),
        "errors": errors,
    }


def read_manifest(manifest_path: Path, registry: dict,
                  text: str | None = None) -> tuple[dict | None, dict | None]:
    """A manifest the validator passes, with None; or None, with the decline.

    When text is given, it is read in place of the file's contents, under the
    file's name, as validate.check_project checks it.
    """
    provides = {part: frozenset(advisor.capabilities_of(entry))
                for part, entry in registry.items()}
    capabilities = set().union(*provides.values())
    pins = {part: names for part, entry in registry.items()
            if (names := validate.pins_of(entry)) is not None}
    errors = validate.check_project(manifest_path, set(registry), capabilities, provides,
                                    pins, text=text)
    if errors:
        return None, manifest_invalid(manifest_path, errors)
    return json.loads(manifest_path.read_text(encoding="utf-8") if text is None else text), None


def preview(project: dict, owned: dict, registry: dict, machines: list | None,
            spec_path: Path, *, as_of: str, max_age_days: int,
            from_catalogue: bool = False, estimated: dict | None = None,
            probably_have: dict | None = None) -> dict:
    """The preview of one project: a dict with `status` "preview" or "declined".

    `project` is a manifest the validator has passed; preview_file() runs the
    validator and then calls this. `owned`, `registry` and `machines` are what
    advisor.evaluate() takes. `as_of` and `max_age_days` are what the sourcing
    export takes: stated by the caller, never read from the clock (ADR-0012).
    `estimated` and `probably_have` are what a version 1 inventory adds, passed
    to advisor.evaluate() as it takes them (ADR-0020); None leaves the answer as
    it was. `from_catalogue` says the manifest was loaded from this repository's
    catalogue, which is the caller's knowledge and not the file's claim.

    A declined preview holds the reasons and the refusal block and nothing of
    the build.
    """
    refusal, declines = refusal_of(project, from_catalogue, spec_path)
    if declines:
        return _declined(project.get("id"), project.get("name"), refusal, declines)

    result = advisor.evaluate(project, owned, registry, machines,
                             estimated=estimated, probably_have=probably_have)
    export = advisor.sourcing_export([result], [project], registry, False, as_of, max_age_days)
    counts = export["counts"]
    return {
        "preview": "plan-build",
        "project": project["id"],
        "name": project["name"],
        "schema_version": advisor.manifest_version(project),
        "status": "preview",
        "declined": [],
        "refusal": refusal,
        "have_and_need": result,
        "to_buy": {
            "sourcing_level": export["level"],
            "as_of": export["as_of"],
            "max_age_days": export["max_age_days"],
            "lines": export["lines"],
            "counts": {key: counts[key] for key in (
                "lines", "lines_with_source", "lines_without_source", "hints",
                "hints_not_fresh")},
        },
        "tools": names_of(project, "tools"),
        "skills": names_of(project, "skills"),
        "print": printing_of(project, result),
        "hazards": hazards_of(project),
        "wiring": wiring_of(project, registry),
        "i2c": i2c_of(project, registry),
        "voltage": voltage_of(project, registry),
    }


def _not_read(project_id: str, spec_path: Path, decline: dict) -> dict:
    """A preview declined before the manifest was read as a build."""
    return _declined(project_id, None, *refusal_unread(spec_path, decline))


def preview_file(manifest_path: Path, owned: dict, registry: dict, machines: list | None,
                 spec_path: Path, *, as_of: str, max_age_days: int,
                 from_catalogue: bool = False, estimated: dict | None = None,
                 probably_have: dict | None = None, text: str | None = None) -> dict:
    """Validate a manifest file, then preview it. An invalid manifest is declined.

    When text is given it is the manifest, read as if it were the file's
    contents and under the file's name; the file is not read (ADR-0026).
    """
    manifest_path = Path(manifest_path)
    project, decline = read_manifest(manifest_path, registry, text)
    if decline:
        return _not_read(manifest_path.stem, spec_path, decline)
    return preview(project, owned, registry, machines, spec_path, as_of=as_of,
                   max_age_days=max_age_days, from_catalogue=from_catalogue,
                   estimated=estimated, probably_have=probably_have)


def catalogue_manifest(project_id: str) -> Path:
    """The manifest file of a project in this repository's catalogue, by its id.

    Raises ValueError, naming the id and the ids the catalogue holds, when the
    id is not one of them. An id is a name and never a path: one that does not
    have a project id's form is unknown, whatever file it would point at. The
    command line and obc_mcp's tool both find a catalogue project here, so
    `from_catalogue` is only ever said of a file this found.
    """
    path = CATALOGUE / f"{project_id}.json"
    if not validate.PROJECT_ID_RE.fullmatch(project_id) or not path.is_file():
        known = ", ".join(sorted(found.stem for found in CATALOGUE.glob("*.json")))
        raise ValueError(f"unknown project {project_id!r}. Known: {known}")
    return path


SWAP_BASIS = ("the alternate is one the catalogue lists, but the build with it has not "
              "been reviewed: what it declares, its steps, hazards, tools and skills are "
              "the ones written for the project as shipped (ADR-0026)")


def parse_swap(text: str) -> tuple[str, str]:
    """REF=ALTERNATE as --swap and the MCP tool's `swap` take it: (ref, alternate).

    Raises ValueError, quoting what was typed as the validator quotes a value,
    when either side is empty or there is a second "=".
    """
    ref, _, alternate = text.partition("=")
    if not ref or not alternate or "=" in alternate:
        raise ValueError("a swap is REF=ALTERNATE, such as U2=electronic/..., not "
                         f"{validate._shown(text)}")
    return ref, alternate


def swap_refused(ref: str, alternate: str, reasons: list,
                 so: str = "nothing is previewed") -> dict:
    """The decline of a swap the project does not allow."""
    return {
        "code": "swap-refused",
        "reason": (f"{validate._shown(ref)} cannot be swapped for "
                   f"{validate._shown(alternate)}, so {so}"),
        "errors": reasons,
    }


def steps_naming(project: dict, ref: str) -> list:
    """The numbers of the steps whose parts name ref: the ones written for the
    part a swap of ref replaces (ADR-0029). A step whose parts is null names
    no part, so it is not one of them."""
    return [step["n"] for step in project.get("steps") or []
            if ref in (step["parts"] or [])]


def preview_swapped(project_id: str, ref: str, alternate: str, parts_dir: Path,
                    owned: dict, registry: dict, machines: list | None, spec_path: Path, *,
                    as_of: str, max_age_days: int, estimated: dict | None = None,
                    probably_have: dict | None = None) -> dict:
    """The preview of a catalogue project with bom line ref's part swapped for alternate.

    The manifest is the one catalogue_manifest finds, swapped as swap_part.py
    swaps it and never written; it is previewed as the catalogue's (ADR-0026).
    The result carries a `swap` block: ref, from, to, basis, and pins, where
    each wired pin of the line's part went on the alternate, as
    validate.alternate_pin_map maps it (ADR-0028), with both pins' voltage
    ranges and validate.swap_voltage's verdict (ADR-0032), and steps, the numbers of the
    steps whose parts name ref: their text was written for the old part and is
    not rewritten, so they are the ones to re-read (ADR-0029), and printed_parts,
    the refs of the manifest's printed parts, which a swap does not change: an
    empty list says the project names none, so no case follows the swap
    (ADR-0031). A refused swap is a declined preview (`swap-refused`, with
    swap_part's reasons), whose block has from, basis, pins, steps and
    printed_parts null. Raises
    ValueError for an id the catalogue does not hold. registry is what
    advisor.load_registry(parts_dir) gives: the swap is checked against
    parts_dir and the preview against registry, so the two must agree.
    """
    import swap_part  # here, not above: swap_part imports this module

    path = catalogue_manifest(project_id)
    swap = {"ref": ref, "from": None, "to": alternate, "basis": None, "pins": None,
            "steps": None, "printed_parts": None}
    original = path.read_text(encoding="utf-8")
    try:
        text = swap_part.swap_text(path, original, ref, alternate, parts_dir)
    except swap_part.SwapRefused as refused:
        result = _not_read(project_id, spec_path,
                           swap_refused(ref, alternate, refused.reasons))
    else:
        manifest = json.loads(original)
        swap["from"] = next(line["part_id"] for line in manifest["bom"]
                            if line["ref"] == ref)
        swap["basis"] = SWAP_BASIS
        # swap_text has refused any wired pin that does not map to one pin, so
        # every row here is "mapped".
        # Each row also carries both pins' voltage ranges and a verdict, which
        # flags and never refuses (ADR-0032).
        domains = validate.load_pin_domains(parts_dir)
        swap["pins"] = [{"pin": row["pin"], "to": row["to"], "net": row["net"],
                         **validate.swap_voltage(row, domains)}
                        for row in validate.alternate_pin_map(
                            manifest, validate.load_pin_functions(parts_dir))
                        if row["ref"] == ref and row["alternate"] == alternate]
        swap["steps"] = steps_naming(manifest, ref)
        # A swap rewrites a bom line, its requirement and its wire ends, never a
        # printed part, so these are the shipped ones: none named means no case
        # follows the swap (ADR-0031).
        swap["printed_parts"] = [part["ref"]
                                 for part in manifest.get("printed_parts") or []]
        result = preview_file(path, owned, registry, machines, spec_path, as_of=as_of,
                              max_age_days=max_age_days, from_catalogue=True,
                              estimated=estimated, probably_have=probably_have, text=text)
    result["swap"] = swap
    return result


def swapped_project(project_id: str, ref: str, alternate: str,
                    parts_dir: Path) -> tuple[dict, dict]:
    """A catalogue project with one bom line's part swapped, and what was swapped.

    For the answers that say what a build still needs (ADR-0041): the swap a
    preview takes, applied the way preview_swapped applies it, so that a list
    is made for the part the preview was made for. Returns the swapped
    manifest, the dict advisor.load_projects gives for a shipped one, and the
    `swap` block such an answer carries: the project, the ref, the part the
    line shipped with, the alternate, and what a swapped answer rests on.
    Nothing is written.

    Raises ValueError, with swap_part's reasons, when the swap is refused: a
    list for the part as shipped would answer a question nobody asked.
    """
    import swap_part  # here, not above: swap_part imports this module

    path = catalogue_manifest(project_id)
    original = path.read_text(encoding="utf-8")
    try:
        text = swap_part.swap_text(path, original, ref, alternate, parts_dir)
    except swap_part.SwapRefused as refused:
        refusal = swap_refused(ref, alternate, refused.reasons,
                               so="what the build needs is not worked out")
        raise ValueError("\n".join([refusal["reason"], *refusal["errors"]])) from None
    shipped = next(line["part_id"] for line in json.loads(original)["bom"]
                   if line["ref"] == ref)
    return json.loads(text), {"project": project_id, "ref": ref, "from": shipped,
                              "to": alternate, "basis": SWAP_BASIS}


def refusal_lines(result: dict) -> list:
    """The refusal list that was read and, for a declined result, every reason."""
    spec = result["refusal"]["list"]
    out = ["  refusal list: " + (f"{spec['path']}  sha256 {spec['sha256']}" if spec
                                 else "NOT READ")]
    if result["status"] == "declined":
        out.append("  DECLINED")
        for decline in result["declined"]:
            out.append(f"    - {decline['reason']}.")
            out.extend(f"        {error}" for error in decline.get("errors", ()))
    return out


def hazard_names(items: list) -> str:
    return ", ".join(f"{h['kind']} ({h['level']})" for h in items) or "none"


def render(result: dict) -> str:
    """The preview as text a person reads. `--json` gives the data itself."""
    out = [f"{result['project']}: {result['name'] or '(not read)'}"]
    swap = result.get("swap")
    if swap:
        if swap["from"]:
            out.append(f"  swapped: {swap['ref']} {swap['from']} -> {swap['to']}")
            out.append(f"    {swap['basis']}")
            out.append(f"    {swap['ref']} pins: " + (", ".join(
                f"{row['pin']} -> {row['to']}" for row in swap["pins"]) or "none wired"))
            if swap["pins"]:
                out.append(f"    {swap['ref']} voltage, by each pin's domain in its record:")
                out.extend(f"      {validate.voltage_line(row)}" for row in swap["pins"])
            out.append(f"    steps naming {swap['ref']}, written for {swap['from']}: " + (
                ", ".join(str(n) for n in swap["steps"]) or "none"))
            if swap["printed_parts"]:
                out.append("    printed parts, not changed by the swap: "
                           + ", ".join(swap["printed_parts"]))
            else:
                out.append("    printed parts: none named, so no case follows the swap")
        else:
            # As typed, so quoted as the validator quotes a value: ASCII and short.
            out.append(f"  swap asked: {validate._shown(swap['ref'])} -> "
                       f"{validate._shown(swap['to'])}")
    out.extend(refusal_lines(result))
    if result["status"] == "declined":
        return "\n".join(out)

    refusal = result["refusal"]
    out.append(f"  declares: {', '.join(refusal['declared'])} (by the {refusal['declared_by']})")
    for category in refusal["categories"]:
        if category.get("stance"):
            out.append(f"    {category['id']}: on the list, stance: {category['stance']}")
    need = result["have_and_need"]
    out.append(f"  parts: {advisor.status_of(need)}")
    if need.get("rests_on_estimate"):
        out.append("    " + advisor.estimate_verdict(need))
    for record in need["satisfied"] + need["gaps"]:
        rough = [f"{a['qty_estimated']} of {a['qty']}x {a['part_id']}"
                 for a in record["allocated"] if a.get("qty_estimated")]
        if rough:
            out.append(f"    {record['requirement']}: an estimate, not a count: "
                       + ", ".join(rough))
    for gap in need["gaps"]:
        for held in gap.get("probably_have") or ():
            out.append(f"    {gap['requirement']}: probably have {held['qty']}x "
                       f"{held['part_id']} (inferred, not counted)")
    for line in result["to_buy"]["lines"]:
        sources = ", ".join(f"{hint['source']} (checked {hint['checked_on']}, "
                            f"{hint['freshness']})" for hint in line["hints"])
        amount = "amount not estimated" if line["qty"] is None else f"{line['qty']}x"
        out.append(f"    to buy: {amount} {line['requirement']}  "
                   f"{sources or 'no source recorded'}")
    for field in ("tools", "skills"):
        named = result[field]
        out.append(f"  {field}: " + (", ".join(named["items"]) if named["status"] == "recorded"
                                    else f"{named['status']}: {named['reason']}"))
    printing = result["print"]
    out.append(f"  print time: {printing['time']['status']}: {printing['time']['reason']}")
    out.append(f"  filament mass: {printing['filament_mass_g']['status']}: "
               f"{printing['filament_mass_g']['reason']}")
    hazards = result["hazards"]
    if hazards["status"] != "recorded":
        out.append(f"  hazards: {hazards['status']}: {hazards['reason']}")
    else:
        out.append(f"  hazards: level {hazards['level']}; "
                   f"project: {hazard_names(hazards['project'])}")
        for step in hazards["steps"]:
            out.append(f"    step {step['n']}: {hazard_names(step['hazards'])}: {step['text']}")
    # Before the wiring, so the text still ends with the diagram (ADR-0030).
    out.extend(i2c_lines(result["i2c"]))
    out.extend(voltage_lines(result["voltage"]))
    wiring = result["wiring"]
    if wiring["status"] != "recorded":
        out.append(f"  wiring: {wiring['status']}: {wiring['reason']}")
    else:
        counts = wiring["counts"]
        out.append(f"  wiring: {len(wiring['wires'])} wires; {counts['checked']} ends checked "
                   f"against a pin list, {counts['unchecked']} unchecked"
                   + (f", {counts['unlisted']} not named by a list that leaves pins out"
                      if counts["unlisted"] else ""))
        ends = [end for wire in wiring["wires"] for end in (wire["from"], wire["to"])]
        no_list = sorted({(end["ref"], end["part_id"]) for end in ends
                          if end["counted"] == "unchecked"})
        if no_list:
            out.append("    no pin list for: " + ", ".join(f"{ref} ({part})"
                                                        for ref, part in no_list))
        unlisted = sorted({(end["ref"], end["part_id"], end["pin"]) for end in ends
                           if end["counted"] == "unlisted"})
        if unlisted:
            out.append("    not named by a list that leaves pins out: "
                       + ", ".join(f"{ref}.{pin} ({part})" for ref, part, pin in unlisted))
        for wire in wiring["wires"]:
            out.append(f"    {wire['net']}: {wire['from']['end']} -> {wire['to']['end']}")
        out.append("    diagram (Mermaid):")
        out.extend(f"      {line}" for line in wiring["diagram"].split("\n"))
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="A preview of one build, before anything is bought or printed. "
                    "It is a read: nothing is written.")
    parser.add_argument("project", nargs="?", default=None,
                        help="the id of a project in this repository's catalogue")
    parser.add_argument("--manifest", type=Path, default=None,
                        help="a manifest file from anywhere else, in place of an id. It is "
                             "not read as a catalogue project, whatever its trust field says")
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC,
                        help="ProjectBINGO's v3/specs/REFUSAL-CATEGORIES.md. Without a "
                             "readable one every preview is declined")
    parser.add_argument("--inventory", type=Path, default=None,
                        help="what you own; left out, the inventory in the store OBC_STORE "
                             "names, else the shipped example")
    parser.add_argument("--machines", type=Path, default=None,
                        help="machines you own; left out, the store's, else the shipped example")
    parser.add_argument("--parts", type=Path, default=advisor.DEFAULT_PARTS)
    parser.add_argument("--as-of", required=True, metavar="YYYY-MM-DD",
                        help="the date sourcing hints are aged against; stated, never the clock")
    parser.add_argument("--max-age-days", required=True, type=int, metavar="N",
                        help="a hint checked more than N days before --as-of is flagged")
    parser.add_argument("--swap", default=None, metavar="REF=ALTERNATE",
                        help="preview a catalogue project with bom line REF's part swapped "
                             "for ALTERNATE, one of its alternates (ADR-0026)")
    parser.add_argument("--json", action="store_true", help="the preview as data")
    args = parser.parse_args()

    if (args.project is None) == (args.manifest is None):
        print("give a project id or --manifest FILE, one of the two", file=sys.stderr)
        return 2
    if args.swap is not None:
        try:
            ref, alternate = parse_swap(args.swap)
        except ValueError as exc:
            print(f"--swap: {exc}", file=sys.stderr)
            return 2
        if args.manifest is not None:
            print("--swap takes a project id, not --manifest: swap a file with "
                  "swap_part.py and preview what it prints", file=sys.stderr)
            return 2
    if args.manifest is not None:
        manifest_path, from_catalogue = args.manifest, False
    else:
        try:
            manifest_path, from_catalogue = catalogue_manifest(args.project), True
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    try:
        inventory_source = store.resolve("inventory", args.inventory)
        machines_source = store.resolve("machines", args.machines)
    except store.StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    notice = store.example_notice(inventory_source, machines_source)
    if notice:
        print(notice, file=sys.stderr)

    registry = advisor.load_registry(args.parts)
    try:
        held = advisor.read_inventory(inventory_source.path, registry)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    machines = (machines_lib.load_machines(machines_source.path)
                if machines_source.path.exists() else None)
    dated = {"as_of": args.as_of, "max_age_days": args.max_age_days,
             **advisor.matcher_inputs(held)}
    try:
        if args.swap is not None:
            result = preview_swapped(args.project, ref, alternate, args.parts, held["owned"],
                                     registry, machines, args.spec, **dated)
        else:
            result = preview_file(manifest_path, held["owned"], registry, machines, args.spec,
                                  from_catalogue=from_catalogue, **dated)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2) if args.json else render(result))
    return 0 if result["status"] == "preview" else 1


if __name__ == "__main__":
    sys.exit(main())
