#!/usr/bin/env python3
"""Which of your machines can make this, and what stops the others.

    python scripts/machines.py list
    python scripts/machines.py can-print --size 40x30x12 --material petg
    python scripts/machines.py can-print --size 40x30x12 --material petg --volume-mm3 9000
    python scripts/machines.py fit --machine k2-plus --material pla --nozzle-mm 0.4 \
        --layer-mm 0.2 --orientation xy

can-print answers four questions per machine, each deterministic:

* Fit - does the part fit the build envelope, in any axis-aligned orientation?
  A part that fails flat may fit stood on end, so all six permutations are
  tried and the one that works is named. A part that fits in none is still
  refused, and is told how many pieces it would be cut into: a count, with no
  cut positions and nothing added for joints.
* Material - can the machine actually run it? Declared per machine.
* Feature size - is the smallest declared feature above the machine's floor
  (an explicit min_feature_mm, else the nozzle diameter)?
* Time - only when the machine carries a throughput its owner measured.
  Otherwise the answer is "requires slicing", because a slicer is the only
  honest source and a volumetric guess would be a number with no provenance.

Rotation here is axis-aligned only. Arbitrary orientations can fit parts that
these six cannot, and finding them is a slicer's or a human's job.

`fit` is a different question from the first one above: not whether a part
goes on the bed, but what the machine's fit record (version 1 of the machine
record, ADR-0011) holds for one material, nozzle, layer height and print
orientation. Every number comes back unmeasured, valid or expired, and those
are three answers, not two.

The machines file is the one in the user's store (OBC_STORE, ADR-0013) unless
--machines names another. With neither, it is the example shipped here, and
a note on stderr says so.

Output is ASCII: these strings land in Windows consoles under cp1252.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path

import store

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MACHINES = store.EXAMPLE["machines"]

AXIS_NAMES = ("x", "y", "z")


def load_machines(path: Path) -> list:
    if not path.exists():
        raise SystemExit(
            f"no machines file at {path}. Copy example/machines.json and edit it, "
            "or pass --machines."
        )
    doc = json.loads(path.read_text(encoding="utf-8"))
    machines = doc.get("machines", [])
    if not machines:
        raise SystemExit(f"{path} declares no machines")
    return machines


def fit_orientation(part_mm: tuple, envelope: dict) -> tuple | None:
    """First axis-aligned orientation that fits, or None.

    Returned as the permutation actually used, so the caller can say "stand it
    on end" rather than just "yes".
    """
    limits = (envelope["x"], envelope["y"], envelope["z"])
    for permutation in itertools.permutations(range(3)):
        oriented = tuple(part_mm[i] for i in permutation)
        if all(oriented[axis] <= limits[axis] for axis in range(3)):
            return permutation
    return None


def describe_orientation(permutation: tuple, part_mm: tuple) -> str:
    oriented = tuple(round(part_mm[i], 2) for i in permutation)
    if permutation == (0, 1, 2):
        return f"as modelled ({oriented[0]} x {oriented[1]} x {oriented[2]} mm)"
    mapping = ", ".join(
        f"part {AXIS_NAMES[src]} -> bed {AXIS_NAMES[dst]}"
        for dst, src in enumerate(permutation)
    )
    return f"rotated ({mapping})"


SPLIT_ASSUMES = (
    "a count, not a cut plan: straight cuts on a grid, every piece printed in "
    "the same orientation, nothing added for joints. Where the cuts go, and "
    "whether the part may be cut at all, is the design's question."
)


def pieces_along(size_mm: float, limit_mm: float) -> int:
    """Whole pieces no longer than `limit_mm` that a length `size_mm` cuts into.

    Counted on the decimal each number was written as, not on its binary
    float: 2.1 / 0.7 is 3.0000000000000004 as floats, and rounding that up
    says four pieces where there are three.
    """
    return max(1, math.ceil(Fraction(str(size_mm)) / Fraction(str(limit_mm))))


def split_cuts(part_mm: tuple, envelope: dict) -> tuple:
    """How many pieces a part that fits in no orientation would be cut into.

    Returns (permutation, cuts). `permutation` is the orientation the count is
    made in, in fit_orientation's form: permutation[axis] is the index of the
    part dimension laid along that bed axis. `cuts` is three whole numbers,
    the pieces along bed x, y and z; their product is the piece count.

    The orientation is the one of the six that needs the fewest pieces.
    """
    limits = (envelope["x"], envelope["y"], envelope["z"])
    best = None
    for permutation in itertools.permutations(range(3)):
        cuts = tuple(
            pieces_along(part_mm[permutation[axis]], limits[axis])
            for axis in range(3)
        )
        # Strictly fewer, so a tie keeps the earlier orientation and "as
        # modelled", which permutations() yields first, wins one.
        if best is None or math.prod(cuts) < math.prod(best[1]):
            best = (permutation, cuts)
    return best


def splitting(part_mm: tuple, envelope: dict, fits: bool) -> dict:
    """The splitting answer of can-print (ADR-0011).

    A part that fits needs no split, and says so. One that fits in no
    orientation gets a piece count and what that count assumes. It is never a
    reason to call the part printable: the blocker stays.
    """
    if fits:
        return {"needed": False, "pieces": 1}
    permutation, cuts = split_cuts(part_mm, envelope)
    return {
        "needed": True,
        "pieces": math.prod(cuts),
        "cuts": dict(zip(AXIS_NAMES, cuts)),
        "orientation": describe_orientation(permutation, part_mm),
        "assumes": SPLIT_ASSUMES,
    }


def feature_floor_mm(machine: dict) -> float | None:
    """Smallest feature the machine can be expected to render.

    An explicit min_feature_mm wins. Otherwise the nozzle diameter, which is a
    genuine physical floor for FDM: a feature thinner than one extrusion width
    has nowhere to go. If neither is declared there is no floor to check
    against, and the check is skipped rather than assumed.
    """
    constraints = machine.get("constraints") or {}
    if constraints.get("min_feature_mm"):
        return float(constraints["min_feature_mm"])
    if constraints.get("nozzle_diameter_mm"):
        return float(constraints["nozzle_diameter_mm"])
    return None


def estimate_hours(machine: dict, volume_mm3: float | None) -> dict:
    """Time, only from a measured figure. Never from a model."""
    throughput = machine.get("measured_throughput")
    if not throughput:
        return {
            "known": False,
            "reason": "no measured throughput on this machine - print time requires slicing",
        }
    if volume_mm3 is None:
        return {"known": False, "reason": "no part volume supplied (--volume-mm3)"}
    hours = volume_mm3 / float(throughput["cubic_mm_per_hour"])
    return {
        "known": True,
        "hours": hours,
        "basis": throughput["how_measured"],
        "caveat": (
            "pre-slicing triage only: bulk volume over one measured rate, "
            "ignoring travel, infill pattern, supports and cooling. A slicer "
            "supersedes this number entirely."
        ),
    }


def evaluate(machine: dict, part_mm: tuple, material: str | None,
             min_feature_mm: float | None, volume_mm3: float | None) -> dict:
    blockers, notes = [], []

    permutation = fit_orientation(part_mm, machine["envelope_mm"])
    if permutation is None:
        envelope = machine["envelope_mm"]
        blockers.append(
            f"does not fit: part {part_mm[0]} x {part_mm[1]} x {part_mm[2]} mm "
            f"vs envelope {envelope['x']} x {envelope['y']} x {envelope['z']} mm, "
            "in any axis-aligned orientation"
        )
    else:
        notes.append("fits " + describe_orientation(permutation, part_mm))

    if material:
        supported = [m.lower() for m in machine.get("materials", [])]
        if material.lower() not in supported:
            blockers.append(
                f"cannot run {material}: declares "
                f"{', '.join(supported) or 'no materials'}"
            )

    floor = feature_floor_mm(machine)
    if min_feature_mm is not None:
        if floor is None:
            notes.append("no feature floor declared - feature size unchecked")
        elif min_feature_mm < floor:
            blockers.append(
                f"smallest feature {min_feature_mm} mm is below this machine's "
                f"floor {floor} mm"
            )

    return {
        "machine_id": machine["machine_id"],
        "name": f"{machine['make']} {machine['model']}",
        "process": machine["process"],
        "can_print": not blockers,
        "blockers": blockers,
        "notes": notes,
        "splitting": splitting(part_mm, machine["envelope_mm"], permutation is not None),
        "time": estimate_hours(machine, volume_mm3),
    }


def parse_size(text: str) -> tuple:
    parts = text.lower().replace(" ", "").split("x")
    if len(parts) != 3:
        raise SystemExit(f"--size must be XxYxZ in mm, got '{text}'")
    try:
        return tuple(float(p) for p in parts)
    except ValueError as exc:
        raise SystemExit(f"--size must be numeric, got '{text}'") from exc


SIDECAR_PREFIX = "odc/provenance/"


def load_sidecar(path: Path) -> dict:
    """Take a part's dimensions from an OpenDesignCore provenance record.

    Better than a hand-typed --size for the reason provenance exists at all:
    the numbers came from the geometry that will be printed, and the answer can
    name the artifact it judged.

    The requirement checked here is the *field*, not a version number. A record
    that carries artifact.bbox_mm works whatever its schema says; one that does
    not is refused with the schema named, so the user knows which record they
    handed over rather than being told a dimension nobody measured.

    Material is deliberately not read from the sidecar. OpenDesignCore designs
    geometry and does not know what it will be printed in, so material stays a
    caller's declaration.
    """
    if not path.exists():
        raise SystemExit(f"no sidecar at {path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path} is not valid JSON: {exc}") from exc

    schema = doc.get("schema", "")
    if not schema.startswith(SIDECAR_PREFIX):
        raise SystemExit(
            f"{path} is not an OpenDesignCore provenance record "
            f"(schema '{schema or 'absent'}', expected one starting '{SIDECAR_PREFIX}')"
        )

    artifact = doc.get("artifact") or {}
    bbox = artifact.get("bbox_mm")
    if not bbox:
        raise SystemExit(
            f"{path} is schema '{schema}', which does not record the artifact's own "
            "dimensions - only its inputs. Re-run the design with a tool version "
            "that emits odc/provenance/0.2 or later (OpenDesignCore ADR-0010). "
            "Refusing rather than guessing a size from the part envelope, which is "
            "the part that goes inside, not the thing that gets printed."
        )

    try:
        size_mm = tuple(float(bbox[axis]) for axis in ("x", "y", "z"))
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(f"{path}: artifact.bbox_mm is malformed: {bbox}") from exc

    volume = artifact.get("volume_cubic_mm")
    return {
        "size_mm": size_mm,
        "volume_mm3": float(volume) if volume is not None else None,
        "schema": schema,
        "model": doc.get("model", "unknown"),
        "artifact_sha256": artifact.get("sha256", "unknown"),
        "voxel_size_mm": doc.get("voxel_size_mm"),
    }


def calibration_state(machine: dict) -> dict:
    """Whether this machine's axes have been verified, and how recently.

    Deliberately three states rather than two. "Unknown" is not "bad": a
    machine nobody has measured might be perfect, and measuring it is exactly
    how you would find out. What unknown *does* mean is that a material
    shrinkage figure taken here would be part material and part machine, filed
    under the material's name — so tooling declines to write one into a slicer
    profile, while still recording the measurement. That is OpenDesignCore
    ADR-0009's line: measuring is fine, writing something that shapes every
    future print is not.
    """
    calibration = machine.get("axis_calibration")
    if not calibration:
        return {
            "state": "unknown",
            "axes": [],
            "reason": "no axis calibration recorded. A shrinkage figure measured here would "
                      "mix material with machine error under the material's name.",
        }

    # Only the three axes. From version 1 of the record axis_calibration also
    # holds `skew`, which is an angle between two axes and has no residual_pct.
    verified = [a for a in AXIS_NAMES if a in calibration]
    if not verified:
        return {
            "state": "unknown",
            "axes": [],
            "reason": "no axis scale recorded. A shrinkage figure measured here would "
                      "mix material with machine error under the material's name.",
        }
    missing = [a for a in AXIS_NAMES if a not in calibration]
    if missing:
        return {
            "state": "partial",
            "axes": verified,
            "reason": f"axes {', '.join(verified)} verified; {', '.join(missing)} not. "
                      "A part is measured on all three.",
        }

    worst = max(abs(float(calibration[a]["residual_pct"])) for a in verified)
    return {
        "state": "verified",
        "axes": verified,
        "worst_residual_pct": worst,
        "reason": f"all three axes verified, worst residual {worst:.3f}%.",
    }


def skew_state(machine: dict) -> dict:
    """The skew this machine's record holds, by plane.

    A plane that is absent was not measured. A plane whose angle is 0 was
    measured and found square. The two are different answers and are kept apart.
    `corrected_by` is the name the printer's firmware saved a correction under,
    or None: a start G-code has to load it, so a recorded correction says what
    is available, not what a given print used.
    """
    skew = (machine.get("axis_calibration") or {}).get("skew") or {}
    planes = {
        plane: {
            "angle_deg": entry["angle_deg"],
            "measured_on": entry["measured_on"],
            "corrected_by": (entry.get("correction") or {}).get("firmware_profile"),
        }
        for plane, entry in skew.items()
    }
    return {"state": "measured" if planes else "unmeasured", "planes": planes}


FIT_GRADES = ("press", "snug", "sliding", "loose")
FIT_NUMBERS = ("outer_offset", "inner_offset", *(f"clearance.{grade}" for grade in FIT_GRADES))


def _fit_number(measurement: dict | None, today: date) -> dict:
    """One number of a fit entry, as a reader may use it on the day `today`.

    `value_mm` is the number only while it is valid. Past its valid_until the
    number moves to `expired_value_mm` and `value_mm` is None, so a reader that
    takes `value_mm` without looking at the state cannot use an expired number.
    """
    if measurement is None:
        return {"state": "unmeasured", "value_mm": None}
    expired = today > date.fromisoformat(measurement["valid_until"])
    answer = {
        "state": "expired" if expired else "valid",
        "value_mm": None if expired else measurement["value_mm"],
        "measured_on": measurement["measured_on"],
        "valid_until": measurement["valid_until"],
        "how_measured": measurement["how_measured"],
    }
    if expired:
        answer["expired_value_mm"] = measurement["value_mm"]
    return answer


def fit_lookup(machine: dict, material: str, nozzle_diameter_mm: float,
               layer_height_mm: float, orientation: str, today: date) -> dict:
    """The fit this machine's record holds for one key, as of `today`.

    The key is the one the record is kept by: material, nozzle, layer height
    and the plane the fitted cross-section is printed in. `today` is an
    argument, never read from the clock here, so the same question on the same
    day has the same answer.

    Every number comes back in one of three states: "unmeasured" (nobody has
    measured it, which is not a clearance of zero), "valid", or "expired"
    (measured, and past the day it was to be trusted until). A version 0
    record has no fit block, so every number of it is unmeasured.
    """
    def same(a, b) -> bool:
        return math.isclose(float(a), float(b), rel_tol=0.0, abs_tol=1e-9)

    found = None
    for entry in machine.get("fit") or []:
        if (entry["material"] == material and entry["orientation"] == orientation
                and same(entry["nozzle_diameter_mm"], nozzle_diameter_mm)
                and same(entry["layer_height_mm"], layer_height_mm)):
            found = entry
            break

    numbers = {}
    for name in FIT_NUMBERS:
        measurement = None
        if found is not None:
            holder, _, grade = name.partition(".")
            measurement = found[holder][grade] if grade else found[holder]
        numbers[name] = _fit_number(measurement, today)
    return {
        "machine_id": machine["machine_id"],
        "key": {"material": material, "nozzle_diameter_mm": nozzle_diameter_mm,
                "layer_height_mm": layer_height_mm, "orientation": orientation},
        "as_of": today.isoformat(),
        "state": "unmeasured" if found is None else "measured",
        "numbers": numbers,
    }


def fit_summary(machine: dict, today: date) -> str:
    """One line on what the fit block holds, as of `today`."""
    entries = machine.get("fit") or []
    if not entries:
        return "not measured"
    states = [
        number["state"]
        for entry in entries
        for number in fit_lookup(machine, entry["material"], entry["nozzle_diameter_mm"],
                                 entry["layer_height_mm"], entry["orientation"],
                                 today)["numbers"].values()
    ]
    return (f"{len(entries)} key(s) measured; {states.count('valid')} number(s) valid, "
            f"{states.count('expired')} expired as of {today.isoformat()}")


def render_fit(answer: dict) -> None:
    key = answer["key"]
    print(f"  {answer['machine_id']}: {key['material']}, {key['nozzle_diameter_mm']} mm nozzle, "
          f"{key['layer_height_mm']} mm layers, printed in {key['orientation']}, "
          f"as of {answer['as_of']}")
    if answer["state"] == "unmeasured":
        print("       no fit has been measured for this key. That is not a clearance of zero.")
        return
    for name, number in answer["numbers"].items():
        if number["state"] == "unmeasured":
            print(f"       {name:<18} not measured")
        elif number["state"] == "expired":
            print(f"       {name:<18} EXPIRED on {number['valid_until']} "
                  f"(was {number['expired_value_mm']} mm, measured {number['measured_on']}); "
                  "measure it again before using it")
        else:
            print(f"       {name:<18} {number['value_mm']} mm "
                  f"(measured {number['measured_on']}, valid until {number['valid_until']})")


def render_list(machines: list, today: date) -> None:
    for machine in machines:
        envelope = machine["envelope_mm"]
        print(f"  {machine['machine_id']:<20} {machine['make']} {machine['model']} "
              f"[{machine['process']}, tier {machine.get('tier', '?')}]")
        print(f"       envelope {envelope['x']} x {envelope['y']} x {envelope['z']} mm; "
              f"materials: {', '.join(machine.get('materials', [])) or 'none declared'}")
        throughput = machine.get("measured_throughput")
        print("       throughput: "
              + (f"{throughput['cubic_mm_per_hour']} mm3/h (measured)" if throughput
                 else "not measured - print time requires slicing"))
        skew = skew_state(machine)
        print("       skew: " + ("; ".join(
            f"{plane} {entry['angle_deg']} deg, measured {entry['measured_on']}, "
            + (f"corrected by firmware profile '{entry['corrected_by']}' when a print loads it"
               if entry["corrected_by"] else "not corrected")
            for plane, entry in skew["planes"].items()) or "not measured"))
        print(f"       fit: {fit_summary(machine, today)}")
        if "TODO(source)" in (machine.get("source") or {}).get("citation", ""):
            print("       !! citation carries a TODO(source): some values are placeholders")


def render_results(results: list) -> None:
    for result in results:
        mark = "CAN PRINT" if result["can_print"] else "CANNOT"
        print(f"[{mark}] {result['name']}  ({result['machine_id']})")
        for note in result["notes"]:
            print(f"    ok   {note}")
        for blocker in result["blockers"]:
            print(f"    NO   {blocker}")
        split = result["splitting"]
        if split["needed"]:
            cuts = split["cuts"]
            print(f"    split {split['pieces']} piece(s): {cuts['x']} x {cuts['y']} x "
                  f"{cuts['z']} along bed x, y, z, part {split['orientation']}")
            print(f"          {split['assumes']}")
        time = result["time"]
        if time["known"]:
            print(f"    time ~{time['hours']:.1f} h - {time['caveat']}")
        else:
            print(f"    time unknown: {time['reason']}")
        print()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Which of your machines can make this, and what stops the others.")
    parser.add_argument("command", choices=["list", "can-print", "fit"])
    parser.add_argument("--machines", type=Path, default=None,
                        help="the machines file; left out, the one in the store "
                             "OBC_STORE names, else the shipped example")
    parser.add_argument("--size", help="part bounding box, XxYxZ in mm")
    parser.add_argument("--from-sidecar", type=Path, default=None,
                        help="take size and volume from an OpenDesignCore provenance record")
    parser.add_argument("--material", help="material token, e.g. petg")
    parser.add_argument("--min-feature-mm", type=float, default=None)
    parser.add_argument("--volume-mm3", type=float, default=None,
                        help="part volume; used only when a machine has measured throughput")
    parser.add_argument("--machine", help="fit: the machine_id to look up")
    parser.add_argument("--nozzle-mm", type=float, default=None, help="fit: nozzle diameter")
    parser.add_argument("--layer-mm", type=float, default=None, help="fit: layer height")
    parser.add_argument("--orientation", choices=["xy", "xz", "yz"],
                        help="fit: the plane the fitted cross-section is printed in")
    parser.add_argument("--today", type=date.fromisoformat, default=None,
                        help="the day to judge a fit measurement's valid_until against, "
                             "YYYY-MM-DD; today when left out")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    try:
        source = store.resolve("machines", args.machines)
    except store.StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    notice = store.example_notice(source)
    if notice:
        print(notice, file=sys.stderr)
    machines = load_machines(source.path)
    # The one place the clock is read. Everything below is given the day.
    today = args.today or date.today()

    if args.command == "list":
        if args.json:
            print(json.dumps(machines, indent=2))
        else:
            render_list(machines, today)
        return 0

    if args.command == "fit":
        wanted = {"--machine": args.machine, "--material": args.material,
                  "--nozzle-mm": args.nozzle_mm, "--layer-mm": args.layer_mm,
                  "--orientation": args.orientation}
        absent = [flag for flag, value in wanted.items() if value is None]
        if absent:
            print(f"fit needs {', '.join(absent)}: a fit is kept per machine, material, "
                  "nozzle, layer height and orientation, and none of them is guessed",
                  file=sys.stderr)
            return 2
        machine = next((m for m in machines if m["machine_id"] == args.machine), None)
        if machine is None:
            print(f"no machine '{args.machine}' in {source.path}", file=sys.stderr)
            return 2
        answer = fit_lookup(machine, args.material, args.nozzle_mm, args.layer_mm,
                            args.orientation, today)
        if args.json:
            print(json.dumps(answer, indent=2))
        else:
            render_fit(answer)
        usable = [n for n in answer["numbers"].values() if n["state"] == "valid"]
        return 0 if usable else 1

    if args.size and args.from_sidecar:
        print("give --size or --from-sidecar, not both: they are two answers to "
              "the same question and silently preferring one would hide a "
              "disagreement between the design and what was typed", file=sys.stderr)
        return 2

    source = None
    if args.from_sidecar:
        source = load_sidecar(args.from_sidecar)
        part = source["size_mm"]
        volume = args.volume_mm3 if args.volume_mm3 is not None else source["volume_mm3"]
    elif args.size:
        part = parse_size(args.size)
        volume = args.volume_mm3
    else:
        print("can-print needs --size XxYxZ (mm) or --from-sidecar <file>", file=sys.stderr)
        return 2

    results = [
        evaluate(m, part, args.material, args.min_feature_mm, volume)
        for m in machines
    ]
    if args.json:
        print(json.dumps({"source": source, "machines": results}, indent=2))
        return 0

    if source:
        print(f"Part from {source['model']} artifact sha256:{source['artifact_sha256'][:12]} "
              f"({source['schema']})")
        print(f"  {part[0]} x {part[1]} x {part[2]} mm"
              + (f", {volume} mm3" if volume is not None else "")
              + (f", voxel {source['voxel_size_mm']} mm" if source["voxel_size_mm"] else ""))
        print()

    render_results(results)
    capable = [r for r in results if r["can_print"]]
    print(f"{len(capable)} of {len(results)} machine(s) can make this part.")
    return 0 if capable else 1


if __name__ == "__main__":
    sys.exit(main())
