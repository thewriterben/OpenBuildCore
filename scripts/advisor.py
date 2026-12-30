#!/usr/bin/env python3
"""Inventory-driven build advisor: what can I build, and what am I missing?

    python scripts/advisor.py what-can-i-build [--inventory F] [--parts DIR]
    python scripts/advisor.py what-should-i-build [--inventory F] [--parts DIR]
    python scripts/advisor.py gaps <project-id> [--inventory F] [--parts DIR]
    python scripts/advisor.py inventory [--inventory F] [--parts DIR]
    python scripts/advisor.py shopping-list [--for a,b] [--simultaneous]
    python scripts/advisor.py sourcing --as-of YYYY-MM-DD --max-age-days N

`gaps`, `shopping-list` and `sourcing` take `--swap REF=ALTERNATE` and answer
for one project with that bom line's part swapped for one of its alternates
(ADR-0041): the project `gaps` names, or the one `--for` names.

A requirement is exactly one of three kinds:

* `part_id`     -- a specific part, which must resolve in OpenPartsCore
* `capability`  -- any part providing it will do
* `make`        -- a part to be FABRICATED rather than bought

The first two are a shopping question and share one exclusive allocation:
one unit of one part satisfies at most one requirement, so a single ESP32
cannot simultaneously be the camera node and the display node.

The third is a different question and gets a different answer. A project
short a LoRa radio can be fixed by buying one; a project needing a 260 mm
bracket on a 220 mm bed cannot be fixed by buying anything. So made parts
are judged against the machines you own (ADR-0005), reported separately, and
kept off the shopping list -- see ADR-0006.

Suggestions for a missing capability are found by *searching the registry*,
not from a hand-maintained list -- see DECISIONS.md ADR-0002.

A schema version 1 manifest (ADR-0008) is read the same way, with three
additions (ADR-0009): a line naming a part may be met by an alternate its bill
of materials allows; a bill-of-materials line marked optional is reported but
never holds a build up; and the filament its printed parts need is a line of
its own, matched to spools by their identity in OpenPartsCore.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machines as machines_lib  # noqa: E402
import sourcing as sourcing_lib  # noqa: E402
import store  # noqa: E402
import validate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PARTS = ROOT.parent / "OpenPartsCore"
DEFAULT_INVENTORY = store.EXAMPLE["inventory"]


def load_registry(parts_dir: Path) -> dict:
    data_dir = parts_dir / "data"
    if not data_dir.exists():
        raise SystemExit(
            f"OpenPartsCore data not found at {data_dir}. Pass --parts <dir>."
        )
    registry = {}
    for path in sorted(data_dir.rglob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        registry[entry["id"]] = entry
    return registry


def capabilities_of(entry: dict) -> set[str]:
    return set((entry.get("attributes") or {}).get("capabilities") or [])


def read_inventory(path: Path, registry: dict) -> dict:
    """What an inventory file says is held, and how sure the file is of it.

    * `owned`: part id to quantity, the lines the file stands behind. In
      version 1 those are the `decoded_label` and `confirmed_by_user` lines.
    * `probably_have`: part id to quantity for version 1's `inferred` lines. They
      are shown apart and are not owned (the studio plan, section 9.2).
    * `estimated`: for each owned part, how many of `owned` rest on an estimate
      and not a count. None for a version 0 file, which does not say.
    * `unidentified`: version 1's lines with no part id, each as its `item_id`,
      `count`, `candidates` (an empty list when it has none) and `location`.

    A file without a `schema_version` is read as version 0, as it always was.
    Any other version is refused rather than read by the nearest rules. A
    version 1 file is read only when the validator accepts all of it (ADR-0015):
    half of an invalid file is not an inventory. A version 0 file is read only
    when the validator accepts the shape of every line, by the same check.

    A refusal is a ValueError, with one exception kept from before version 1:
    a version 0 line naming a part outside the registry ends with SystemExit.
    """
    doc, problems = validate.read_inventory(path, set(registry))
    if doc is None:
        raise ValueError("the inventory cannot be read: " + "; ".join(problems))
    version = doc.get("schema_version", 0)
    # bool is an int in Python, and true is not a version.
    if type(version) is not int or version not in (0, 1):
        raise ValueError(f"the inventory {path.name} has schema_version "
                         f"{validate._shown(version)}; the advisor reads versions 0 and 1")
    if version == 0:
        return {"schema_version": 0, "owned": _owned_v0(doc, registry), "probably_have": {},
                "estimated": None, "unidentified": []}
    if problems:
        raise _refusal(1, problems)
    return held_in_v1(doc)


def held_in_v1(doc: dict) -> dict:
    """What a valid version 1 inventory document says is held, as `read_inventory` gives it.

    Apart from the file, so that an inventory that exists only as a document,
    such as the one a proposal would make, is read by the same lines.
    """
    owned: dict[str, int] = {}
    probably: dict[str, int] = {}
    estimated: dict[str, int] = {}
    unidentified = []
    for item in doc["items"] or []:
        count = item["quantity"]["count"]
        part_id = item["part_id"]
        if part_id is None:
            unidentified.append({
                "item_id": item["item_id"], "count": count,
                "candidates": item["candidates"] or [], "location": item["location"],
            })
        elif item["confidence"] == "inferred":
            probably[part_id] = probably.get(part_id, 0) + count
        else:
            owned[part_id] = owned.get(part_id, 0) + count
            if validate.inventory_count_is_estimate(item["quantity"]):
                estimated[part_id] = estimated.get(part_id, 0) + count
    return {"schema_version": 1, "owned": owned, "probably_have": probably,
            "estimated": {part_id: estimated.get(part_id, 0) for part_id in owned},
            "unidentified": unidentified}


def load_inventory(path: Path, registry: dict) -> dict:
    """Part id to quantity owned: `read_inventory`'s `owned`, and nothing else.

    The matcher no longer uses this: it reads the whole of `read_inventory`, so
    that an answer can say what rests on an estimate and what is only probably
    held (ADR-0020). It stays for a caller that needs the owned counts alone.
    """
    return read_inventory(path, registry)["owned"]


def _refusal(version: int, problems: list) -> ValueError:
    limit = validate.INVENTORY_PROBLEMS_SHOWN
    shown = "\n  ".join(problems[:limit])
    more = f"\n  and {len(problems) - limit} more" if len(problems) > limit else ""
    return ValueError(f"the inventory is not a valid version {version} file, so none of it is "
                      f"read ({len(problems)} problem(s)):\n  {shown}{more}")


def _owned_v0(doc: dict, registry: dict) -> dict:
    items, problems = validate.inventory_v0_items(doc)
    for index, item in enumerate(items):
        problems.extend(f"items[{index}]: {problem}"
                        for problem in validate.inventory_v0_line_problems(item))
    if problems:
        raise _refusal(0, problems)
    owned: dict[str, int] = {}
    unknown = []
    for item in items:
        part_id = item["part_id"]
        if part_id not in registry:
            unknown.append(part_id)
            continue
        owned[part_id] = owned.get(part_id, 0) + int(item.get("qty", 1))
    if unknown:
        limit = validate.INVENTORY_PROBLEMS_SHOWN
        names = sorted(set(unknown))
        shown = [name if len(name) <= 80 else name[:77] + "..." for name in names[:limit]]
        more = f", and {len(names) - limit} more" if len(names) > limit else ""
        raise SystemExit(
            "Inventory references parts that are not in the registry: "
            + ", ".join(shown) + more
            + "\nAdd them to OpenPartsCore (with a citation) before claiming to own them."
        )
    return owned


def load_projects(projects_dir: Path) -> list[dict]:
    projects = []
    for path in sorted(projects_dir.glob("*.json")):
        project = json.loads(path.read_text(encoding="utf-8"))
        try:
            manifest_version(project)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from None
        projects.append(project)
    return projects


def manifest_version(project: dict) -> int:
    """The schema version a manifest is written in: 0 or 1.

    A manifest without one is version 0 (ADR-0008). Any other value is refused
    rather than read by the nearest rules: a later version read as version 1
    would be answered by rules its author never wrote for.
    """
    version = project.get("schema_version", 0)
    # bool is an int in Python, and true is not a version.
    if type(version) is not int or version not in (0, 1):
        raise ValueError(
            f"project {project.get('id', '?')!r} has schema_version {version!r}; "
            "the advisor reads versions 0 and 1"
        )
    return version


def alternates_for(part_id: str, bom: list) -> list[str]:
    """The parts a version 1 manifest allows in place of `part_id`.

    Read from the bill-of-materials lines that name the part. Where several do,
    only the alternates all of them allow are kept: one line's alternate may be
    wrong for another line's job, and pooling the need into one requirement
    must not widen what any line accepts.
    """
    lines = [line for line in bom if line["part_id"] == part_id]
    if not lines:
        return []
    allowed = list(lines[0].get("alternates") or [])
    for line in lines[1:]:
        allowed = [pid for pid in allowed if pid in (line.get("alternates") or [])]
    return allowed


def take(candidates: list[str], need: int, remaining: dict) -> tuple[list, int]:
    """Take up to `need` units from `remaining`, trying candidates in order.

    Returns what was taken, as (part_id, qty) pairs, and how many are still
    needed. Whatever is taken is gone for every later requirement: this is
    the exclusive half of ADR-0002.
    """
    allocated: list[tuple[str, int]] = []
    for pid in candidates:
        if need == 0:
            break
        got = min(need, remaining.get(pid, 0))
        if got:
            allocated.append((pid, got))
            remaining[pid] -= got
            need -= got
    return allocated, need


def estimated_share(taken_before: int, got: int, owned: int, estimated: int) -> int:
    """How many of `got` units of one part, just allocated, rest on an estimate.

    `owned` units of the part are held, `estimated` of them by an estimate
    (weighed, read from a label, guessed from a picture) and the rest counted.
    `taken_before` units of it went to earlier lines of the same project, so
    this allocation is units `taken_before + 1` to `taken_before + got`.
    The answer is between 0 and `got`.
    """
    counted = owned - estimated
    return max(0, min(got, taken_before + got - counted))


def spool_class(entry: dict) -> str | None:
    """The material class a registry record supplies as filament, or None.

    The class is the word a printed part and a machine use, such as "petg".
    It is read from the record's identity in OpenPartsCore, never from
    anything typed into the inventory (studio plan, section 11): a filament
    reference is an identity, never a source of values (OpenDesignCore
    ADR-0013). None means the record is not a filament spool at all.

    A record is a spool when its identity's form is "filament", and its
    class is the polymer as the vendor names it, lowercased. The review
    status is not read: it judges the data sheet's values (OpenPartsCore
    ADR-0007), not what the product is. Nor is the diameter: no machine
    record states one yet. No vendor word is mapped onto another ("PLA+"
    is not "pla"), since that would claim two products interchangeable
    without a source; a word no manifest uses fails toward "missing".
    """
    identity = (entry.get("attributes") or {}).get("identity") or {}
    if identity.get("form") != "filament":
        return None            # pellets, resin, sheet, or not a material at all
    polymer = identity.get("polymer")
    if not isinstance(polymer, str) or not polymer:
        return None            # a filament with no polymer named matches nothing
    return polymer.lower()     # "PETG" -> "petg", the word manifests and machines use


MASS_BASIS = (
    "not estimated: the slice record gives a print's filament mass, "
    "and no slice record records it yet"
)


def filament_lines(project: dict, stock: dict, registry: dict) -> list[dict]:
    """What a version 1 project's printed parts need of filament.

    `stock` is what is left once the project's parts are allocated, so a spool
    a part line has already taken is not counted twice.

    One line per material class. Filament is a part too (studio plan,
    section 11), so a class no spool supplies is missing, keeps the project
    from being buildable and goes on the shopping list. It is bought, not
    made: the printed part itself is still judged under `fabricate`, and
    ADR-0006's line between the two holds.

    Two things are left unjudged and the line says so. The mass is not
    estimated: the slice record gives it, and a size times a density would be
    the guess ADR-0005 refused for print time. And a spool that is held is not
    judged to hold enough: the inventory counts spools, not what is left on
    them.
    """
    by_material: dict = {}
    for part in project.get("printed_parts") or []:
        by_material.setdefault(part.get("material"), []).append(part["ref"])

    lines = []
    for material, refs in by_material.items():
        line = {
            "requirement": f"filament:{material or 'unstated'}",
            "material": material,
            "printed_parts": refs,
            "mass_g": None,
            "mass_basis": MASS_BASIS,
            "spools": [],
        }
        if material is None:
            # Absence of a choice is not a shortfall: nothing to match yet.
            line["status"] = "unstated"
        else:
            spools = sorted(
                pid for pid, qty in stock.items()
                if qty > 0 and pid in registry
                and spool_class(registry[pid]) == material
            )
            line["spools"] = [{"part_id": pid, "qty": stock[pid]} for pid in spools]
            line["status"] = "held" if spools else "missing"
            if not spools:
                line["suggestions"] = [
                    {"part_id": pid, "name": entry["name"]}
                    for pid, entry in sorted(registry.items())
                    if spool_class(entry) == material
                ][:5]
        lines.append(line)
    return lines


def fabricate(req: dict, machines: list | None) -> dict:
    """Judge one made part against the machines the user owns.

    Kept apart from the shopping half on purpose. A project short a LoRa radio
    is a shopping problem; a project needing a 260 mm bracket on a 220 mm bed
    is not, and no amount of buying fixes it. Collapsing both into "missing"
    would put an unmakeable part on a shopping list, where it would sit
    unbought forever looking like an ordering oversight.

    No machines declared means UNKNOWN, not "cannot". The same rule as an
    undeclared scanner accuracy in OpenDesignCore: absence of evidence is
    recorded as absence, never as a negative finding.
    """
    record = {
        "make": req["make"],
        "size_mm": req["size_mm"],
        "material": req["material"],
        "qty": int(req.get("qty", 1)),
        "note": req.get("note", ""),
    }
    if machines is None:
        record["status"] = "unknown"
        record["reason"] = (
            "no machines declared - cannot say whether this can be made. "
            "Add machines.json, or see machines.py."
        )
        record["machines"] = []
        return record

    size = (req["size_mm"]["x"], req["size_mm"]["y"], req["size_mm"]["z"])
    verdicts = [
        machines_lib.evaluate(
            machine, size, req["material"], req.get("min_feature_mm"), None)
        for machine in machines
    ]
    capable = [v for v in verdicts if v["can_print"]]
    record["status"] = "makeable" if capable else "no_machine"
    record["machines"] = verdicts
    return record


def evaluate(project: dict, owned: dict, registry: dict,
             machines: list | None = None, *, estimated: dict | None = None,
             probably_have: dict | None = None) -> dict:
    """Allocate owned parts to a project's requirements, exclusively.

    Specific-part requirements are settled first: they have exactly one way to
    be satisfied, so letting a capability requirement consume that stock first
    could report a false gap.

    Made parts are evaluated separately against `machines` and never enter the
    parts allocation or the shopping list - see fabricate().

    `estimated` and `probably_have` are what a version 1 inventory adds
    (`read_inventory`'s keys of those names, ADR-0020). Left as None, as for a
    version 0 inventory or a caller that passes only `owned`, the result is
    what it always was, with no new key. Given `estimated` (part id to how many
    owned units rest on an estimate), an estimated unit still satisfies a
    requirement, but each allocated entry says in `qty_estimated` how many of
    its units do, and the result says in `rests_on_estimate` whether a need
    rests on one. Counted units are taken first, so units rest on an estimate
    only once a part's counted units run out across the project. Given
    `probably_have`, each gap lists under `probably_have` the inferred parts
    that would meet it. Inferred parts are never allocated.

    Filament lines do not take spools out of the stock by count (they list the
    spools of a class that are held), so there is no unit of them to be
    counted or estimated, and they carry no `qty_estimated`.

    `requires` is the list of needs in both schema versions (ADR-0008 kept its
    shape for that). A version 1 bill of materials adds no needs of its own:
    its lines say which alternates a needed part may be swapped for, and which
    parts are optional (ADR-0009).
    """
    version = manifest_version(project)
    bom = (project.get("bom") or []) if version == 1 else []
    remaining = dict(owned)
    satisfied, gaps, fabricated = [], [], []
    taken: dict[str, int] = {}

    def allocated_records(pairs: list) -> list:
        """The `allocated` entries, with the estimate share when the inventory says."""
        records = []
        for part_id, qty in pairs:
            record = {"part_id": part_id, "qty": qty}
            if estimated is not None:
                record["qty_estimated"] = estimated_share(
                    taken.get(part_id, 0), qty, owned.get(part_id, 0),
                    estimated.get(part_id, 0))
            taken[part_id] = taken.get(part_id, 0) + qty
            records.append(record)
        return records

    to_make = [r for r in project.get("requires", []) if r.get("make")]
    for req in to_make:
        fabricated.append(fabricate(req, machines))

    requirements = [
        (req, alternates_for(req["part_id"], bom) if req.get("part_id") else [])
        for req in project.get("requires", []) if not req.get("make")
    ]
    # Narrowest first (ADR-0002): a part with no stand-in, then a part with
    # alternates, then a capability that any of several parts meets.
    requirements.sort(
        key=lambda pair: 2 if not pair[0].get("part_id") else 1 if pair[1] else 0
    )

    for req, alternates in requirements:
        label = req.get("part_id") or f"capability:{req['capability']}"

        if req.get("part_id"):
            # The part itself first, then each alternate in the manifest's order.
            candidates = [req["part_id"], *alternates]
        else:
            cap = req["capability"]
            candidates = sorted(
                pid for pid in remaining
                if cap in capabilities_of(registry[pid])
            )

        allocated, need = take(candidates, int(req.get("qty", 1)), remaining)

        record = {
            "requirement": label,
            "note": req.get("note", ""),
            "qty_required": int(req.get("qty", 1)),
            "allocated": allocated_records(allocated),
        }
        if alternates:
            record["alternates"] = alternates
        if need == 0:
            satisfied.append(record)
        else:
            record["qty_short"] = need
            record["suggestions"] = suggest(req, registry, owned, alternates)
            if probably_have is not None:
                record["probably_have"] = inferred_for(
                    probably_have, candidates if req.get("part_id") else sorted(
                        pid for pid in probably_have
                        if pid in registry and req["capability"] in capabilities_of(registry[pid])))
            gaps.append(record)

    # Filament is a need too (studio plan, section 11), so it is matched
    # against what the parts left, before any extra can take a spool.
    filament = filament_lines(project, remaining, registry) if version == 1 else []

    # Optional bill-of-materials lines are settled last, from whatever the
    # needs left, so an extra never takes a part a need could use. A line
    # `requires` also names is a need, and was settled above.
    named = {r["part_id"] for r in project.get("requires", []) if r.get("part_id")}
    optional = []
    for line in bom:
        if not line.get("optional") or line["part_id"] in named:
            continue
        line_alternates = list(line.get("alternates") or [])
        allocated, short = take(
            [line["part_id"], *line_alternates], int(line.get("qty", 1)), remaining)
        record = {
            "ref": line["ref"],
            "part_id": line["part_id"],
            "role": line.get("role"),
            "qty_required": int(line.get("qty", 1)),
            "allocated": allocated_records(allocated),
            "qty_short": short,
        }
        if line_alternates:
            record["alternates"] = line_alternates
        optional.append(record)

    # Two booleans, not one, because they fail differently and are fixed
    # differently: `buildable` is a shopping question, `makeable` is a
    # question about the machines in the room. A project with no made parts
    # is makeable vacuously; one with made parts and no declared machines is
    # None, which is "unknown" and is not treated as a failure.
    if not fabricated:
        makeable = True
    elif any(f["status"] == "unknown" for f in fabricated):
        makeable = None
    else:
        makeable = all(f["status"] == "makeable" for f in fabricated)

    result = {
        "project": project["id"],
        "name": project["name"],
        "buildable": not gaps and all(f["status"] != "missing" for f in filament),
        "makeable": makeable,
        "satisfied": satisfied,
        "gaps": gaps,
        "fabricate": fabricated,
        "filament": filament,
        "optional": optional,
    }
    if estimated is not None:
        # Optional lines never decide `buildable`, so they never decide this.
        result["rests_on_estimate"] = any(
            entry["qty_estimated"] for record in satisfied + gaps
            for entry in record["allocated"])
    return result


def matcher_inputs(held: dict) -> dict:
    """The keyword arguments `evaluate` takes from what `read_inventory` returned.

    Empty for a version 0 inventory, which says nothing of estimates or
    inferred lines, so its answers keep their old shape.
    """
    if held["estimated"] is None:
        return {}
    return {"estimated": held["estimated"], "probably_have": held["probably_have"]}


def inferred_for(probably_have: dict, part_ids: list) -> list[dict]:
    """The inferred parts among `part_ids`, as {part_id, qty}, sorted by part id."""
    return [{"part_id": pid, "qty": probably_have[pid]}
            for pid in sorted(set(part_ids)) if probably_have.get(pid)]


def suggest(req: dict, registry: dict, owned: dict,
            alternates: list = ()) -> list[dict]:
    """Registry-derived suggestions. No hand-maintained lists.

    A missing part is suggested as itself, then as each alternate its
    manifest allows, in the manifest's order.
    """
    if req.get("part_id"):
        return [
            {"part_id": pid,
             "name": registry[pid]["name"] if pid in registry else "(not in registry)"}
            for pid in (req["part_id"], *alternates)
        ]
    cap = req["capability"]
    found = [
        {"part_id": pid, "name": entry["name"]}
        for pid, entry in sorted(registry.items())
        if cap in capabilities_of(entry) and pid not in owned
    ]
    return found[:5]


def shopping_list(results: list, simultaneous: bool) -> list:
    """Aggregate gaps across projects into one buyable list.

    Quantity depends on an assumption nobody should have to guess at:

    * sequential (default) -- you build these one at a time and reuse parts,
      so you need the *worst* single shortfall: max across projects.
    * simultaneous -- all of them exist at once, so shortfalls *sum*.

    Getting this wrong silently is how a shopping list under-orders.
    """
    needed: dict[str, dict] = {}
    for result in results:
        for gap in result["gaps"]:
            entry = needed.setdefault(
                gap["requirement"],
                {
                    "requirement": gap["requirement"],
                    "qty": 0,
                    "unlocks": [],
                    "suggestions": gap["suggestions"],
                },
            )
            entry["qty"] = (
                entry["qty"] + gap["qty_short"]
                if simultaneous
                else max(entry["qty"], gap["qty_short"])
            )
            entry["unlocks"].append(result["project"])
    return sorted(
        needed.values(), key=lambda e: (-len(e["unlocks"]), e["requirement"])
    )


def filament_shopping(results: list) -> list:
    """The filament classes no spool in stock supplies, across projects.

    Kept apart from shopping_list(): ADR-0004's basis, one at a time or all at
    once, is a rule for adding up counts, and a filament line has no count to
    add while its mass is not estimated. So each line names the class, the
    projects it unlocks, and says the amount is unknown.
    """
    needed: dict[str, dict] = {}
    for result in results:
        for line in result["filament"]:
            if line["status"] != "missing":
                continue
            entry = needed.setdefault(
                line["material"],
                {
                    "requirement": line["requirement"],
                    "material": line["material"],
                    "mass_g": None,
                    "mass_basis": line["mass_basis"],
                    "unlocks": [],
                    "suggestions": line["suggestions"],
                },
            )
            entry["unlocks"].append(result["project"])
    return sorted(
        needed.values(), key=lambda e: (-len(e["unlocks"]), e["material"])
    )


def sourcing_export(results: list, projects: list, registry: dict, simultaneous: bool,
                    as_of: str, max_age_days: int,
                    include_optional: bool = False, swap: dict | None = None) -> dict:
    """The shopping list as files a distributor's BOM import takes (ADR-0012).

    Sourcing level 0: the same gaps, on the same basis, with the source each
    manifest's author wrote down for the part and the date they checked it.
    It returns the files' text and writes nothing. `as_of` is the date hints
    are aged against and `max_age_days` the age past which one is flagged;
    both are the caller's to state, and the clock is never read.

    `swap` is the block plan_build.swapped_project gives, when `projects` and
    `results` are of the manifest it swapped (ADR-0041): the export carries
    it, and its readable text says so.
    """
    return sourcing_lib.export(
        shopping_list(results, simultaneous), filament_shopping(results), results,
        projects, registry, simultaneous, as_of, max_age_days, include_optional, swap)


def render_shopping(items: list, simultaneous: bool, filament: list = ()) -> None:
    basis = "all at once" if simultaneous else "one at a time"
    if not items and not filament:
        print("Nothing to buy: every project is buildable from stock.")
        return
    if items:
        print(f"Shopping list (assuming you build them {basis}):\n")
    for item in items:
        unlocks = ", ".join(item["unlocks"])
        print(f"  {item['qty']:>3}x  {item['requirement']}")
        print(f"        unlocks: {unlocks}")
        for suggestion in item["suggestions"][:3]:
            print(f"        e.g. {suggestion['part_id']} - {suggestion['name']}")
        print()
    if filament:
        print("Filament no spool in stock supplies (how much is not estimated):\n")
    for item in filament:
        print(f"         {item['requirement']}")
        print(f"        unlocks: {', '.join(item['unlocks'])}")
        for suggestion in item["suggestions"][:3]:
            print(f"        e.g. {suggestion['part_id']} - {suggestion['name']}")
        print()


def status_of(result: dict) -> str:
    """One label, but never one that hides which half failed."""
    if not result["buildable"]:
        return "MISSING PARTS" if result["makeable"] is not False else "BLOCKED"
    if result["makeable"] is False:
        return "NO MACHINE"
    if result["makeable"] is None:
        return "PARTS OK, MACHINES UNKNOWN"
    return "BUILDABLE"


# The order `rank` puts the statuses in (ADR-0033). Ready first; then every
# part held but the machines unknown, since unknown is not a failure; then
# short of parts, which buying fixes; last, a made part no declared machine
# can make, which no purchase fixes, whether or not parts are short too.
RANK_GROUPS = {
    "BUILDABLE": 0,
    "PARTS OK, MACHINES UNKNOWN": 1,
    "MISSING PARTS": 2,
    "NO MACHINE": 3,
    "BLOCKED": 3,
}


def rank_entry(result: dict) -> dict:
    """One project's place in the ranking, with every value it is sorted by.

    `lines_missing` counts the gaps and the filament classes with no spool:
    each is one thing to go and get, however many units it takes.
    `units_short` adds up the gaps' units; a filament class has no unit
    count, so it adds none. `inventory_lines_used` is how many distinct owned
    parts the needs take; optional lines never decide a build, so they are
    not counted.

    `rests_on_estimate` is copied from the result, so an entry has it exactly
    when the result does: with a version 1 inventory, not a version 0 one
    (ADR-0020). It is shown, not sorted by: an estimate does not move a
    project (ADR-0035).
    """
    used = {
        a["part_id"]
        for record in result["satisfied"] + result["gaps"]
        for a in record["allocated"]
    }
    entry = {
        "project": result["project"],
        "name": result["name"],
        "status": status_of(result),
        "lines_missing": len(result["gaps"]) + sum(
            1 for line in result["filament"] if line["status"] == "missing"),
        "units_short": sum(gap["qty_short"] for gap in result["gaps"]),
        "inventory_lines_used": len(used),
    }
    if "rests_on_estimate" in result:
        entry["rests_on_estimate"] = result["rests_on_estimate"]
    return entry


def rank(results: list[dict]) -> list[dict]:
    """What to build first: `evaluate`'s results in order (ADR-0033).

    By status group (RANK_GROUPS), then fewest lines missing, then fewest
    units short, then most inventory lines used, then project id, so the
    order is total and the same inputs always give the same ranking. Each
    entry carries `rank`, from 1, and the values it was sorted by, and
    `rests_on_estimate` where the result has it, which does not move it.
    """
    entries = sorted(
        (rank_entry(r) for r in results),
        key=lambda e: (RANK_GROUPS[e["status"]], e["lines_missing"],
                       e["units_short"], -e["inventory_lines_used"], e["project"]),
    )
    return [{"rank": number, **entry} for number, entry in enumerate(entries, 1)]


def render_ranking(entries: list[dict]) -> None:
    """The ranking as text: two lines a project, and a third when it rests on
    an estimate, in the words `render` uses for it."""
    for e in entries:
        print(f"{e['rank']:>3}. [{e['status']}] {e['project']}  ({e['name']})")
        print(f"       missing {e['lines_missing']} line(s), {e['units_short']} unit(s) "
              f"short; uses {e['inventory_lines_used']} inventory line(s)")
        if e.get("rests_on_estimate"):
            # `status_of` gives these two labels exactly when parts are short.
            buildable = e["status"] not in ("MISSING PARTS", "BLOCKED")
            print(f"       {estimate_verdict({'buildable': buildable})}")


def estimate_verdict(result: dict) -> str:
    """The line a project that rests on an estimate gets, for the text views."""
    if result["buildable"]:
        return ("buildable if the estimates hold: some of the units it uses are an "
                "estimate, not a count")
    return "some of the units it uses are an estimate, not a count"


def _render_estimate(record: dict) -> None:
    """Say, under a line, how many of its units are an estimate. Silent when none."""
    rough = [f"{a['qty_estimated']} of {a['qty']}x {a['part_id']}"
             for a in record["allocated"] if a.get("qty_estimated")]
    if rough:
        print("           an estimate, not a count: " + ", ".join(rough))


def render(result: dict) -> None:
    print(f"[{status_of(result)}] {result['name']}  ({result['project']})")
    if result.get("rests_on_estimate"):
        print(f"    {estimate_verdict(result)}")
    for item in result["satisfied"]:
        using = ", ".join(f"{a['qty']}x {a['part_id']}" for a in item["allocated"])
        print(f"    ok   {item['requirement']:<34} <- {using}")
        _render_estimate(item)
    for gap in result["gaps"]:
        have = sum(a["qty"] for a in gap["allocated"])
        print(
            f"    NEED {gap['requirement']:<34} "
            f"short {gap['qty_short']} of {gap['qty_required']} (have {have})"
        )
        _render_estimate(gap)
        for held in gap.get("probably_have") or ():
            print(f"           probably have {held['qty']}x {held['part_id']} "
                  "(inferred, not counted)")
        for suggestion in gap["suggestions"]:
            print(f"           consider {suggestion['part_id']} - {suggestion['name']}")
    for line in result["filament"]:
        label, used_by = line["requirement"], ", ".join(line["printed_parts"])
        if line["status"] == "held":
            using = ", ".join(f"{s['qty']}x {s['part_id']}" for s in line["spools"])
            print(f"    ok   {label:<34} <- {using}  (for {used_by})")
            print("           held is not enough: how much it needs is not "
                  "estimated, and spools left are not weighed")
        elif line["status"] == "missing":
            print(f"    NEED {label:<34} no spool of it in stock  (for {used_by})")
            for suggestion in line["suggestions"]:
                print(f"           consider {suggestion['part_id']} - {suggestion['name']}")
        else:
            print(f"    ?    {label:<34} no material chosen yet  (for {used_by})")
    for made in result["fabricate"]:
        size = made["size_mm"]
        label = f"make:{made['make']}"
        dims = f"{size['x']} x {size['y']} x {size['z']} mm, {made['material']}"
        qty = f" x{made['qty']}" if made["qty"] > 1 else ""

        if made["status"] == "makeable":
            capable = [m for m in made["machines"] if m["can_print"]]
            print(f"    ok   {label:<34} {dims}{qty}")
            for verdict in capable[:2]:
                note = verdict["notes"][0] if verdict["notes"] else ""
                print(f"           {verdict['machine_id']} can make it - {note}")
        elif made["status"] == "unknown":
            print(f"    ?    {label:<34} {dims}{qty}")
            print(f"           {made['reason']}")
        else:
            print(f"    NO   {label:<34} {dims}{qty}")
            for verdict in made["machines"]:
                for blocker in verdict["blockers"]:
                    print(f"           {verdict['machine_id']}: {blocker}")
            print("           Not a shopping problem: no machine you own can "
                  "make this, so it is absent from the shopping list.")
    for extra in result["optional"]:
        label = f"{extra['ref']} {extra['part_id']}"
        if extra["qty_short"] == 0:
            using = ", ".join(f"{a['qty']}x {a['part_id']}" for a in extra["allocated"])
            print(f"    opt  {label:<34} <- {using}")
        else:
            print(f"    opt  {label:<34} short {extra['qty_short']} of "
                  f"{extra['qty_required']}: optional, the build does not wait for it")


# The commands that say what a build still needs: the ones a swap changes.
SWAP_COMMANDS = ("gaps", "shopping-list", "sourcing")


def swapped_for(chosen: list, swap: str, named: str | None,
                parts_dir: Path) -> tuple[list, dict]:
    """`chosen` with `--swap` applied, and the `swap` block the answer carries.

    The command line's side of ADR-0041, as `_swapped` is obc_mcp's. A swap
    replaces the part on one line of one project, so it is taken only when one
    project is named: `named` is what the caller wrote to choose the projects,
    and left out it names none, however many projects that chooses. The
    manifest is swapped as `plan_build` swaps it, and never written.

    Raises ValueError for a swap that is misspelt, for one that comes with
    another number of named projects than one, and for one the project does
    not allow, checked in that order.
    """
    import plan_build  # here, not above: plan_build imports this module

    try:
        ref, alternate = plan_build.parse_swap(swap)
    except ValueError as exc:
        raise ValueError(f"--swap: {exc}") from None
    if not named or len(chosen) != 1:
        count = (f"it names {len(chosen)}" if named
                 else f"left out, it means all {len(chosen)}")
        raise ValueError("a swap replaces a part in one project, so with --swap "
                         f"--for has to name exactly one project: {count}")
    project, block = plan_build.swapped_project(chosen[0]["id"], ref, alternate, parts_dir)
    return [project], block


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=["what-can-i-build", "what-should-i-build", "gaps", "inventory",
                 "shopping-list", "sourcing"],
    )
    parser.add_argument("project", nargs="?", default=None)
    parser.add_argument(
        "--inventory", type=Path, default=None,
        help="what you own; left out, the inventory in the store OBC_STORE names, "
             "else the shipped example",
    )
    parser.add_argument("--parts", type=Path, default=DEFAULT_PARTS)
    parser.add_argument(
        "--machines", type=Path, default=None,
        help="machines you own; made parts are checked against these. Left out, "
             "the machines file in the store OBC_STORE names, else the shipped "
             "example. A file that is absent means made parts report 'unknown', "
             "never 'cannot'.",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--for", dest="for_projects", default=None,
        help="comma-separated project ids to shop for (default: all)",
    )
    parser.add_argument(
        "--simultaneous", action="store_true",
        help="you want all the projects to exist at once, so shortfalls sum "
             "instead of being reused across sequential builds",
    )
    parser.add_argument(
        "--as-of", default=None, metavar="YYYY-MM-DD",
        help="sourcing: the date hints are aged against. Stated, never read "
             "from the clock, so the same inputs give the same files",
    )
    parser.add_argument(
        "--max-age-days", type=int, default=None, metavar="N",
        help="sourcing: a hint checked more than N days before --as-of is flagged",
    )
    parser.add_argument(
        "--include-optional", action="store_true",
        help="sourcing: put optional lines that are short in the distributor files too",
    )
    parser.add_argument(
        "--file", default=None, metavar="NAME",
        help="sourcing: print one file's content and nothing else, to redirect "
             "into a file of that name",
    )
    parser.add_argument(
        "--swap", default=None, metavar="REF=ALTERNATE",
        help="gaps, shopping-list, sourcing: answer for one project with bom line "
             "REF's part swapped for ALTERNATE, one of its alternates. The project "
             "is the one gaps names, or the one --for names",
    )
    args = parser.parse_args()

    if args.swap is not None and args.command not in SWAP_COMMANDS:
        # Refused, not left out: the answer would be for the projects as
        # shipped, and nothing in it would say so.
        print(f"--swap is taken by {', '.join(SWAP_COMMANDS[:-1])} and "
              f"{SWAP_COMMANDS[-1]}, not by {args.command}", file=sys.stderr)
        return 2

    try:
        inventory_source = store.resolve("inventory", args.inventory)
        machines_source = store.resolve("machines", args.machines)
    except store.StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    # On stderr, so what a command prints to redirect or to parse is unchanged.
    notice = store.example_notice(inventory_source, machines_source)
    if notice:
        print(notice, file=sys.stderr)

    registry = load_registry(args.parts)
    try:
        held = read_inventory(inventory_source.path, registry)
        projects = load_projects(ROOT / "data" / "projects")
    except ValueError as exc:
        # The command line stops with the message, as the other loaders do.
        # read_inventory and load_projects raise ValueError rather than
        # SystemExit because obc_mcp calls them too: it passes the message on
        # as a tool error, and a SystemExit that got out of a tool would end
        # the server.
        raise SystemExit(str(exc)) from None
    owned = held["owned"]
    inferred = matcher_inputs(held)
    machines = (machines_lib.load_machines(machines_source.path)
                if machines_source.path.exists() else None)

    if args.command == "inventory":
        payload = [
            {"part_id": pid, "qty": qty, "name": registry[pid]["name"],
             "capabilities": sorted(capabilities_of(registry[pid]))}
            for pid, qty in sorted(owned.items())
        ]
        apart = len(held["probably_have"]) + len(held["unidentified"])
        if args.json:
            print(json.dumps(payload, indent=2))
            if apart:
                # On stderr, so the list a caller parses keeps its shape.
                print(f"{apart} inferred or unidentified line(s) are not owned and are not in "
                      "this list; run without --json to see them", file=sys.stderr)
        else:
            for item in payload:
                caps = ", ".join(item["capabilities"]) or "-"
                print(f"  {item['qty']:>3}x {item['part_id']:<28} {item['name']}")
                print(f"       capabilities: {caps}")
                rough = (held["estimated"] or {}).get(item["part_id"])
                if rough:
                    print(f"       {rough} of these are an estimate, not a count")
            if held["probably_have"]:
                print("\nProbably have (inferred, not counted as owned):")
                for pid, qty in sorted(held["probably_have"].items()):
                    print(f"  {qty:>3}x {pid:<28} {registry[pid]['name']}")
            if held["unidentified"]:
                print("\nUnidentified:")
                for line in held["unidentified"]:
                    might = ", ".join(line["candidates"]) or "no candidates"
                    print(f"  {line['count']:>3}x {line['item_id']:<28} might be: {might}")
        return 0

    if args.command == "gaps":
        if not args.project:
            print("gaps needs a project id", file=sys.stderr)
            return 2
        match = next((p for p in projects if p["id"] == args.project), None)
        if match is None:
            print(f"unknown project '{args.project}'. Known: "
                  + ", ".join(p["id"] for p in projects), file=sys.stderr)
            return 2
        swap = None
        if args.swap is not None:
            try:
                [match], swap = swapped_for([match], args.swap, args.project, args.parts)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
        result = evaluate(match, owned, registry, machines, **inferred)
        if swap is not None:
            result["swap"] = swap
        print(json.dumps(result, indent=2) if args.json else "", end="")
        if not args.json:
            if swap is not None:
                print(sourcing_lib.swap_line(swap))
            render(result)
        # Unknown does not fail: absence of declared machines is not a finding.
        return 0 if result["buildable"] and result["makeable"] is not False else 1

    if args.command in ("shopping-list", "sourcing"):
        chosen = projects
        if args.for_projects:
            wanted = {p.strip() for p in args.for_projects.split(",")}
            chosen = [p for p in projects if p["id"] in wanted]
            unknown = wanted - {p["id"] for p in chosen}
            if unknown:
                print(f"unknown project(s): {', '.join(sorted(unknown))}", file=sys.stderr)
                return 2
        swap = None
        if args.swap is not None:
            try:
                chosen, swap = swapped_for(chosen, args.swap, args.for_projects, args.parts)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
        results = [evaluate(p, owned, registry, machines, **inferred) for p in chosen]
        if args.command == "sourcing":
            if args.as_of is None or args.max_age_days is None:
                print("sourcing needs --as-of YYYY-MM-DD and --max-age-days N: "
                      "neither is guessed", file=sys.stderr)
                return 2
            try:
                export = sourcing_export(
                    results, chosen, registry, args.simultaneous, args.as_of,
                    args.max_age_days, args.include_optional, swap)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            if args.file:
                match = next((f for f in export["files"] if f["name"] == args.file), None)
                if match is None:
                    print(f"unknown file '{args.file}'. Known: "
                          + ", ".join(f["name"] for f in export["files"]), file=sys.stderr)
                    return 2
                # Written as bytes: a CSV's line ends are its own, and text
                # mode on Windows would turn each into two carriage returns.
                sys.stdout.buffer.write(match["content"].encode("utf-8"))
            elif args.json:
                print(json.dumps(export, indent=2))
            else:
                print(sourcing_lib.render_text(export), end="")
            return 0
        items = shopping_list(results, args.simultaneous)
        filament = filament_shopping(results)
        if args.json:
            print(json.dumps(
                {"basis": "simultaneous" if args.simultaneous else "sequential",
                 "items": items, "filament": filament,
                 **({} if swap is None else {"swap": swap})}, indent=2))
        else:
            if swap is not None:
                print(sourcing_lib.swap_line(swap))
            render_shopping(items, args.simultaneous, filament)
        return 0

    results = [evaluate(p, owned, registry, machines, **inferred) for p in projects]
    if args.command == "what-should-i-build":
        ranking = rank(results)
        if args.json:
            print(json.dumps(ranking, indent=2))
        else:
            render_ranking(ranking)
        return 0
    if args.json:
        print(json.dumps(results, indent=2))
        return 0
    ready = [r for r in results if r["buildable"] and r["makeable"] is not False]
    blocked = [r for r in results if r not in ready]
    for result in ready + blocked:
        render(result)
        print()

    print(f"{len(ready)} of {len(results)} project(s) ready from this inventory.")
    stuck = [r for r in results if r["buildable"] and r["makeable"] is False]
    if stuck:
        # Said separately because the fix is different in kind: these are not
        # short a part anyone sells.
        print(f"{len(stuck)} have every part but no machine that can make "
              "their custom pieces: " + ", ".join(r["project"] for r in stuck))
    if machines is None and any(r["fabricate"] for r in results):
        print("No machines declared, so parts to be made are reported as "
              "unknown rather than judged. See example/machines.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
