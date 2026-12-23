#!/usr/bin/env python3
"""build-steps: a project's assembly steps, in order, for whoever guides the build.

`plan-build` (ADR-0014) is read before anything is bought or printed, and gives
a step's text only where the step carries a hazard. This is read at the bench:
every step the manifest has, with its parts by name, its tools, its check and
its hazards (ADR-0040).

It asks the preview's own checks on every call, the manifest validator and the
refusal list, so a project the preview declines gives no steps here either.
There is no option that skips them.

Where the manifest leaves a step's parts, tools, pictures or what its check is
held against null, the step gives null and names it in `none_named`: nobody
wrote it down, which is not a statement that none is needed. An empty `hazards`
list is a statement: the step has none (ADR-0008).

It is a read: no file is written, no network is reached and no clock is read.
The inventory and the machines are not read either, because no step depends on
what anyone owns.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import advisor  # noqa: E402
import plan_build  # noqa: E402
import swap_part  # noqa: E402
import validate  # noqa: E402

# How `manifest_sha256` is taken: the file's own bytes, line endings included,
# as Accelerapp takes the manifest hash that a saved bus scan carries. One file
# then has one hash in both. The refusal list's hash has another basis
# (plan_build.HASH_BASIS).
HASH_BASIS = "SHA-256 of the manifest file's own bytes"

# How many characters of that hash `record_project` ends in. It is a short
# name for a person to read; the record keeps the whole hash beside it.
RECORD_HASH_CHARS = 12

# How a decline's reason ends: what is then not given.
NO_STEPS = "no steps are given"


def parts_of(project: dict, registry: dict) -> dict:
    """Each ref of a version 1 manifest with the part it names: a bom line, by
    the registry's name for it, or a printed part. The validator keeps refs
    unique across the two lists."""
    parts = {line["ref"]: {
        "ref": line["ref"], "listed_in": "bom", "part_id": line["part_id"],
        "name": registry[line["part_id"]]["name"], "role": line["role"],
        "qty": line["qty"], "optional": line["optional"],
    } for line in project["bom"] or []}
    for part in project["printed_parts"] or []:
        parts[part["ref"]] = {"ref": part["ref"], "listed_in": "printed_parts",
                              **{key: part[key] for key in ("model", "file", "material")}}
    return parts


def none_named(step: dict) -> list:
    """The step's fields the manifest leaves null. `reading` is not among them:
    it is null for every check that is not a meter reading."""
    fields = [field for field in ("parts", "tools", "pictures") if step[field] is None]
    return fields + (["check.against"] if step["check"]["against"] is None else [])


def steps_of(project: dict, registry: dict, written_for: dict | None = None) -> dict:
    """Every step in order, or the reason there is none.

    written_for is the part a swap replaced. Each step whose parts name its ref
    was written for that part, so the step carries it (ADR-0029).
    """
    named = plan_build.names_of(project, "steps")
    if named["status"] != "recorded":
        return named
    parts = parts_of(project, registry)
    marked = plan_build.steps_naming(project, written_for["ref"]) if written_for else []
    return {"status": "recorded", "items": [{
        "n": step["n"],
        "record_step": f"step-{step['n']}",
        "text": step["text"],
        "parts": None if step["parts"] is None else [parts[ref] for ref in step["parts"]],
        "tools": step["tools"],
        "pictures": step["pictures"],
        "check": step["check"],
        "reading": step["reading"],
        "hazards": step["hazards"],
        "none_named": none_named(step),
        "written_for": written_for if step["n"] in marked else None,
    } for step in named["items"]]}


def read_project(manifest_path: Path, data: bytes, registry: dict, parts_dir: Path,
                 swap: tuple | None) -> tuple[dict | None, dict | None]:
    """The manifest in data, swapped when a swap is asked for, with None; or
    None, with the decline. It is validated either way, and a swap both before
    and after."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, plan_build.manifest_invalid(
            manifest_path, [f"{manifest_path.name}: is not UTF-8 text"])
    if swap is None:
        return plan_build.read_manifest(manifest_path, registry, text)
    try:
        return json.loads(swap_part.swap_text(manifest_path, text, *swap, parts_dir)), None
    except swap_part.SwapRefused as refused:
        return None, plan_build.swap_refused(*swap, refused.reasons, NO_STEPS)


def read_registry(parts_dir: Path) -> dict:
    """The part registry. Where the folder has none, advisor ends the program;
    here it is an error a caller can catch, because the MCP server is one."""
    try:
        return advisor.load_registry(parts_dir)
    except SystemExit as exc:
        raise ValueError(str(exc)) from None


def build_steps(manifest_path: Path, parts_dir: Path, spec_path: Path, *,
                from_catalogue: bool = False, swap: tuple | None = None) -> dict:
    """The steps of one project: a dict with `status` "answered" or "declined".

    from_catalogue says where the manifest came from, as preview_file takes it:
    a manifest from anywhere else must declare its categories itself. swap is
    (ref, alternate): that bom line's part swapped for one of its alternates,
    as preview_swapped swaps it (ADR-0026).

    A declined result has the reasons and the refusal block and nothing of the
    build: no step, no hash and no name for a record.
    """
    manifest_path = Path(manifest_path)
    result = {"project": manifest_path.stem, "name": None, "status": "declined"}
    if swap is not None:
        result["swap"] = {"ref": swap[0], "from": None, "to": swap[1], "basis": None,
                          "steps": None}
    registry = read_registry(parts_dir)
    # Read once, so the hash is of the very bytes the steps come from.
    data = manifest_path.read_bytes()
    project, decline = read_project(manifest_path, data, registry, parts_dir, swap)
    if decline:
        result["refusal"], result["declined"] = plan_build.refusal_unread(
            spec_path, decline, NO_STEPS)
        return result
    result["name"] = project["name"]
    result["refusal"], result["declined"] = plan_build.refusal_of(
        project, from_catalogue, spec_path, NO_STEPS)
    if result["declined"]:
        return result

    written_for = None
    if swap is not None:
        ref = swap[0]
        shipped = next(line["part_id"] for line in json.loads(data.decode("utf-8"))["bom"]
                       if line["ref"] == ref)
        written_for = {"ref": ref, "part_id": shipped, "name": registry[shipped]["name"]}
        result["swap"].update({"from": shipped, "basis": plan_build.SWAP_BASIS,
                               "steps": plan_build.steps_naming(project, ref)})
    sha256 = hashlib.sha256(data).hexdigest()
    result.update({
        "status": "answered",
        "manifest_sha256": sha256,
        "manifest_hash_basis": HASH_BASIS,
        "record_project": f"{manifest_path.stem}/{sha256[:RECORD_HASH_CHARS]}",
        "tools": plan_build.names_of(project, "tools"),
        "hazards": plan_build.hazards_of(project),
        "steps": steps_of(project, registry, written_for),
    })
    return result


def part_line(part: dict) -> str:
    if part["listed_in"] == "printed_parts":
        named = {"model": part["model"], "file": (part["file"] or {}).get("path"),
                 "material": part["material"]}
        return ", ".join([f"{part['ref']}: a printed part",
                          *(f"{key} {value}" for key, value in named.items() if value)])
    return (f"{part['ref']}: {part['qty']} x {part['name']} ({part['part_id']})"
            + (f", {part['role']}" if part["role"] else "")
            + (", optional" if part["optional"] else ""))


def step_lines(step: dict) -> list:
    out = [f"  step {step['n']} ({step['record_step']} in a build record): {step['text']}"]
    old = step["written_for"]
    if old:
        out.append(f"    written for {old['ref']} as {old['name']} ({old['part_id']}): "
                   "check it against the part you have")
    out.extend(f"    part {part_line(part)}" for part in step["parts"] or [])
    if step["tools"]:
        out.append("    tools: " + ", ".join(step["tools"]))
    if step["pictures"]:
        out.append("    pictures: " + ", ".join(picture["path"] for picture in step["pictures"]))
    check, reading = step["check"], step["reading"]
    out.append(f"    check: {check['kind']}, passes: {check['pass']}"
               + (f", against {check['against']}" if check["against"] else "")
               + (f"; {reading['quantity']} {reading['min']} to {reading['max']} "
                  f"{reading['unit']}" if reading else ""))
    out.append(f"    hazards: {plan_build.hazard_names(step['hazards'])}")
    if step["none_named"]:
        out.append("    none named: " + ", ".join(step["none_named"]))
    return out


def as_text(lines: list) -> str:
    """The lines joined. A line break is the one control character a manifest's
    text may hold, and what follows one is indented past every line written
    here, so a step's own text cannot pass for the next step."""
    return "\n".join(line.replace("\n", "\n        ") for line in lines)


def render(result: dict) -> str:
    """The steps as text a person reads. `--json` gives the data itself."""
    out = [f"{result['project']}: {result['name'] or '(not read)'}"]
    swap = result.get("swap")
    if swap and swap["from"]:
        out.append(f"  swapped: {swap['ref']} {swap['from']} -> {swap['to']}")
        out.append(f"    {swap['basis']}")
        out.append(f"    steps naming {swap['ref']}, written for {swap['from']}: "
                   + (", ".join(str(n) for n in swap["steps"]) or "none"))
    elif swap:
        # As typed, so quoted as the validator quotes a value: ASCII and short.
        out.append(f"  swap asked: {validate._shown(swap['ref'])} -> "
                   f"{validate._shown(swap['to'])}")
    out.extend(plan_build.refusal_lines(result))
    if result["status"] == "declined":
        return as_text(out)

    out.append(f"  manifest: sha256 {result['manifest_sha256']} "
               f"({result['manifest_hash_basis']})")
    out.append(f"  build record: project {result['record_project']}")
    tools, hazards, steps = result["tools"], result["hazards"], result["steps"]
    out.append("  tools: " + (", ".join(tools["items"]) if tools["status"] == "recorded"
                              else f"{tools['status']}: {tools['reason']}"))
    out.append("  hazards: " + (
        f"level {hazards['level']}; project: {plan_build.hazard_names(hazards['project'])}"
        if hazards["status"] == "recorded" else f"{hazards['status']}: {hazards['reason']}"))
    if steps["status"] != "recorded":
        out.append(f"  steps: {steps['status']}: {steps['reason']}")
    for step in steps.get("items", ()):
        out.extend(step_lines(step))
    return as_text(out)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="A project's assembly steps, in order, with each step's parts, tools, "
                    "check and hazards. It is a read: nothing is written.")
    parser.add_argument("project", nargs="?", default=None,
                        help="the id of a project in this repository's catalogue")
    parser.add_argument("--manifest", type=Path, default=None,
                        help="a manifest file from anywhere else, in place of an id. It is "
                             "not read as a catalogue project, whatever its trust field says")
    parser.add_argument("--spec", type=Path, default=plan_build.DEFAULT_SPEC,
                        help="ProjectBINGO's v3/specs/REFUSAL-CATEGORIES.md. Without a "
                             "readable one every project is declined")
    parser.add_argument("--parts", type=Path, default=advisor.DEFAULT_PARTS)
    parser.add_argument("--swap", default=None, metavar="REF=ALTERNATE",
                        help="the steps with bom line REF's part swapped for ALTERNATE, one "
                             "of its alternates; each step written for the old part says so")
    parser.add_argument("--json", action="store_true", help="the steps as data")
    args = parser.parse_args()

    if (args.project is None) == (args.manifest is None):
        print("give a project id or --manifest FILE, one of the two", file=sys.stderr)
        return 2
    swap = None
    if args.swap is not None:
        try:
            swap = plan_build.parse_swap(args.swap)
        except ValueError as exc:
            print(f"--swap: {exc}", file=sys.stderr)
            return 2
        if args.manifest is not None:
            print("--swap takes a project id, not --manifest: swap a file with "
                  "swap_part.py and give what it prints", file=sys.stderr)
            return 2
    try:
        manifest_path = args.manifest or plan_build.catalogue_manifest(args.project)
        result = build_steps(manifest_path, args.parts, args.spec,
                             from_catalogue=args.manifest is None, swap=swap)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        # A step may be in any script, and a console may not have the letters.
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")
        print(render(result))
    return 0 if result["status"] == "answered" else 1


if __name__ == "__main__":
    sys.exit(main())
