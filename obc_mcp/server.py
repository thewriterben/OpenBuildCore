"""OpenBuildCore stdio MCP server.

Exposes the build advisor to any MCP client, so an agent can answer "what can
I build with what I own" without shelling out to the CLI.

Every tool here **reads**. Nothing in this repo writes to a store, moves
hardware, or reaches a fabricator, so OpenDesignCore ADR-0009's execute-vs-
propose line puts all of it on the execute side. There is deliberately **no
tool that edits inventory**: inventory is the user's own record of physical
objects, and an agent quietly deciding you own three more resistors than you
do would poison every answer downstream.

The package is named `obc_mcp`, not `mcp`, because the latter shadows the SDK.

The inventory and the machines file are found by `scripts/store.py`
(ADR-0013): in the user's store when OBC_STORE names one, else the example
files shipped here. Every answer computed from either carries `data_source`,
which gives each file's path and says whether it is example data. An agent
must read it before telling a person what they own: with nothing configured
the answer describes the example, not them.

Run:
    python -m obc_mcp.server
    OBC_STORE=<folder> OPC_DIR=<dir> python -m obc_mcp.server

Requires:  pip install -r obc_mcp/requirements.txt
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import advisor  # noqa: E402
import build_steps as build_steps_lib  # noqa: E402
import machines as machines_lib  # noqa: E402
import plan_build as plan_build_lib  # noqa: E402
import store  # noqa: E402

# The server's `--spec`: the full path of ProjectBINGO's REFUSAL-CATEGORIES.md,
# for a checkout that is not beside this repository. Whoever starts the server
# sets it. No tool takes the path as an argument, since a caller that names its
# own refusal list has a way round the check (ADR-0014).
SPEC_ENV = "OBC_REFUSAL_SPEC"

try:
    # SDK 2.x. `mcp.server.fastmcp` was the 1.x entry point and no longer
    # exists -- AdvancedStudio's studio-mcp still imports it and is broken
    # against 2.0 on this machine. Reported in the platform wiki.
    # The range is stated once, in requirements.txt; tests/test_sdk_pin.py
    # holds its lower bound to the first release that has MCPServer.
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError as exc:  # pragma: no cover
    from obc_mcp import sdk_pin

    raise SystemExit(
        sdk_pin.import_failure_message(exc, sdk_pin.installed_version())
    ) from exc

server = MCPServer("openbuildcore")


@contextlib.contextmanager
def _refusing(*kinds: type[BaseException]):
    """The code inside refuses with `kinds`; the caller gets a ToolError.

    From SDK 2.1 on, an ordinary exception counts as a crash: its text stays on
    the server, and the caller reads only which tool failed. A SystemExit, with
    which some of the scripts stop a command line, gets no answer at all and
    ends the server. So every call here that refuses on purpose is made inside
    this, with the exceptions it refuses with, and its reason arrives.

    Any other exception is a fault and stays one. So does a file that is not
    JSON or not UTF-8, which Python reports as a kind of ValueError.
    """
    try:
        yield
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise
    except kinds as reason:
        raise ToolError(str(reason)) from reason


def _source(kind: str) -> store.Source:
    # A store that is misconfigured reaches the caller as the refusal it is.
    with _refusing(store.StoreError):
        return store.resolve(kind)


def _data_source(*kinds: str) -> dict:
    """Which files an answer was computed from, and whether they are examples."""
    return store.describe(*(_source(kind) for kind in kinds))


def _parts_dir() -> Path:
    return Path(os.getenv("OPC_DIR", str(advisor.DEFAULT_PARTS)))


def _load():
    inventory_path = _source("inventory").path
    with _refusing(ValueError, SystemExit):
        registry = advisor.load_registry(_parts_dir())
        held = advisor.read_inventory(inventory_path, registry)
        projects = advisor.load_projects(ROOT / "data" / "projects")
    return registry, held, projects


def _machines_or_none():
    """None when the user has declared no machines.

    Passed straight through to the advisor, where it becomes "unknown" rather
    than "cannot". An agent must not conclude a part is unmakeable because
    nobody has written down what they own.
    """
    path = _source("machines").path
    if not path.exists():
        return None
    with _refusing(SystemExit):
        return machines_lib.load_machines(path)


@server.tool()
def inventory() -> dict:
    """What the user owns: part ids, quantities, names and capabilities.

    Read-only. This server cannot change inventory; a person edits the file.

    `data_source` says which file `items` was read from. When its
    `example_data` is true the items are the shipped example, not the user's.

    `items` is what the file stands behind, and it is what the other tools
    match against. A version 1 inventory file says more, and it comes back
    apart: `probably_have` are parts identified by inference only, which are
    not owned until a person confirms them, and `unidentified` are things held
    that nobody has named, with what each might be. In an item, `qty_estimated`
    is how many of `qty` are an estimate and not a count; it is null for a
    version 0 file, which does not say. Text read off a label is never returned.
    """
    inventory_path = _source("inventory").path
    parts_dir = Path(os.getenv("OPC_DIR", str(advisor.DEFAULT_PARTS)))
    with _refusing(ValueError, SystemExit):
        registry = advisor.load_registry(parts_dir)
        held = advisor.read_inventory(inventory_path, registry)
    estimated = held["estimated"]

    def described(part_id: str, qty: int) -> dict:
        return {
            "part_id": part_id,
            "qty": qty,
            "name": registry[part_id]["name"],
            "capabilities": sorted(advisor.capabilities_of(registry[part_id])),
        }

    return {
        "data_source": _data_source("inventory"),
        "schema_version": held["schema_version"],
        "items": [
            {**described(part_id, qty),
             "qty_estimated": None if estimated is None else estimated[part_id]}
            for part_id, qty in sorted(held["owned"].items())
        ],
        "probably_have": [described(part_id, qty)
                          for part_id, qty in sorted(held["probably_have"].items())],
        "unidentified": held["unidentified"],
    }


@server.tool()
def list_projects() -> list:
    """Every known project, with its requirements and difficulty.

    `schema_version` says which manifest shape the project is written in
    (ADR-0008). A difficulty nobody stated is null in both versions: version 1
    writes null, and version 0 leaves the key out.
    """
    _, _, projects = _load()
    return [
        {
            "id": project["id"],
            "name": project["name"],
            "schema_version": advisor.manifest_version(project),
            "description": project.get("description", ""),
            "difficulty": project.get("difficulty"),
            "requires": project.get("requires", []),
        }
        for project in projects
    ]


@server.tool()
def what_can_i_build() -> dict:
    """Evaluate every project against the inventory and the user's machines.

    Allocation is exclusive: one unit of one part satisfies at most one
    requirement, so a single board cannot be both nodes of a two-node mesh.

    Each result carries **two** booleans, and they must not be collapsed:
    `buildable` is a shopping question, `makeable` is about the machines in
    the room. A project short a LoRa radio is fixed by buying one; a project
    needing a 260 mm bracket on a 220 mm bed is not fixed by buying anything.
    `makeable` is null when the user has declared no machines - that is
    "unknown", never "cannot".

    The evaluations are under `results`. `data_source` says which inventory
    and machines file they were judged against, and whether either is the
    shipped example rather than the user's.

    `ranking` answers "what should I build?" (ADR-0033): every project once,
    in order, each entry with `rank` from 1, `project`, `name`, `status` and
    the values it was sorted by. Ready projects come first, then those with
    every part held but the machines unknown, then those short of parts, and
    last those with a made part no declared machine can make. Within a
    status: fewest `lines_missing` (gaps plus filament classes with no
    spool), then fewest `units_short`, then most `inventory_lines_used`,
    then project id. With a version 1 inventory each entry also carries the
    result's `rests_on_estimate`, which does not move it (ADR-0035).

    With a version 1 inventory each answer also says what it rests on
    (ADR-0020). An estimated unit (weighed, read from a label, guessed from a
    picture) still satisfies a requirement, so `buildable` is as it was; but
    every entry of `allocated`, in `satisfied`, `gaps` and `optional`, carries
    `qty_estimated`, how many of its `qty` rest on an estimate and not a count.
    Counted units are taken first, so units rest on an estimate only once a
    part's counted units run out across the project. The result's
    `rests_on_estimate` is true when any need does (an optional line never
    makes it true). If the project is also `buildable`, it is buildable if
    the estimates hold; if it has gaps it is not buildable either way.
    Each gap carries `probably_have`, a list of {part_id, qty} for inferred
    parts that would meet it: they are not owned, never allocated and never
    make a project buildable. With a version 0 inventory none of these keys
    is present.
    """
    registry, held, projects = _load()
    machines = _machines_or_none()
    results = [advisor.evaluate(p, held["owned"], registry, machines,
                                **advisor.matcher_inputs(held)) for p in projects]
    return {
        "data_source": _data_source("inventory", "machines"),
        "results": results,
        "ranking": advisor.rank(results),
    }


@server.tool()
def gaps(project_id: str, swap: str = "") -> dict:
    """What a specific project is missing, with registry-derived suggestions.

    Parts to be made appear under `fabricate`, not under `gaps`, because they
    cannot be bought. Reporting one as a shortfall would put it on a shopping
    list where it would sit unbought forever.

    A version 1 project also reports `filament`, one line per material class
    its printed parts need, matched to spools by their registry identity, and
    `optional`, the parts its bill of materials marks optional. A missing
    filament class keeps it from being buildable; an optional part never does.

    With a version 1 inventory each answer also says what it rests on
    (ADR-0020). An estimated unit (weighed, read from a label, guessed from a
    picture) still satisfies a requirement, so `buildable` is as it was; but
    every entry of `allocated`, in `satisfied`, `gaps` and `optional`, carries
    `qty_estimated`, how many of its `qty` rest on an estimate and not a count.
    Counted units are taken first, so units rest on an estimate only once a
    part's counted units run out across the project. The result's
    `rests_on_estimate` is true when any need does (an optional line never
    makes it true). If the project is also `buildable`, it is buildable if
    the estimates hold; if it has gaps it is not buildable either way.
    Each gap carries `probably_have`, a list of {part_id, qty} for inferred
    parts that would meet it: they are not owned, never allocated and never
    make a project buildable. With a version 0 inventory none of these keys
    is present.

    `swap` is `plan_build`'s: REF=ALTERNATE, such as
    U2=electronic/sparkfun-15440-bme280-qwiic. With it the answer is for the
    project with that line's part swapped for one of the alternates the line
    lists: the manifest `plan_build` previews with the same `swap`, so what is
    missing is worked out for the part the preview was made for (ADR-0041).
    The answer then carries `swap`: the `project`, the `ref`, the part the
    line shipped with (`from`), the alternate (`to`) and what a swapped answer
    rests on (`basis`). A swap that is refused is refused here too, with its
    reasons, and nothing is answered for the part as shipped in its place.
    Left out, the answer is for the project as shipped and has no `swap` key.
    """
    registry, held, projects = _load()
    match = next((p for p in projects if p["id"] == project_id), None)
    if match is None:
        known = ", ".join(p["id"] for p in projects)
        raise ToolError(f"unknown project '{project_id}'. Known: {known}")
    [match], swapped = _swapped([match], project_id, swap)
    return {**advisor.evaluate(match, held["owned"], registry, _machines_or_none(),
                              **advisor.matcher_inputs(held)),
            **swapped, "data_source": _data_source("inventory", "machines")}


@server.tool()
def shopping_list(project_ids: str = "", simultaneous: bool = False, swap: str = "") -> dict:
    """Aggregate gaps into one buyable list.

    `simultaneous` decides the quantity and is never guessed at: sequential
    builds reuse parts so the quantity is the worst single shortfall, while
    simultaneous builds sum. The basis is returned so a caller never has to
    infer which question was answered.

    Parts to be made are absent by construction: nobody sells them, and
    listing one would read as an ordering oversight.

    Filament no spool in stock supplies is listed apart, under `filament`,
    without a quantity: its mass is not estimated yet, so the basis above
    cannot apply to it.

    Quantities are what they were: an estimate does not change what is short,
    and an inferred part is not subtracted from it.

    `swap` is `plan_build`'s: REF=ALTERNATE, such as
    U2=electronic/sparkfun-15440-bme280-qwiic. With it the list is made for
    the project with that line's part swapped, the manifest `plan_build`
    previews with the same `swap`, so the list follows the preview (ADR-0041).
    A ref is one project's own, so with `swap` `project_ids` has to name
    exactly one project; none, or more than one, is refused. The answer then
    carries `swap`: the `project`, the `ref`, the part the line shipped with
    (`from`), the alternate (`to`) and what a swapped answer rests on
    (`basis`). A swap that is refused is refused here too, with its reasons,
    and no list is made for the part as shipped in its place. Left out, the
    list is for the projects as shipped and has no `swap` key.
    """
    registry, held, projects = _load()
    chosen = _chosen(projects, project_ids)
    chosen, swapped = _swapped(chosen, project_ids, swap)
    machines = _machines_or_none()
    results = [advisor.evaluate(p, held["owned"], registry, machines,
                                  **advisor.matcher_inputs(held)) for p in chosen]
    return {
        "basis": "simultaneous" if simultaneous else "sequential",
        "items": advisor.shopping_list(results, simultaneous),
        "filament": advisor.filament_shopping(results),
        **swapped,
        "data_source": _data_source("inventory", "machines"),
    }


def _chosen(projects: list, project_ids: str) -> list:
    """The projects a comma-separated list names; all of them when it is empty."""
    if not project_ids.strip():
        return projects
    wanted = {p.strip() for p in project_ids.split(",") if p.strip()}
    chosen = [p for p in projects if p["id"] in wanted]
    unknown = wanted - {p["id"] for p in chosen}
    if unknown:
        raise ToolError(f"unknown project(s): {', '.join(sorted(unknown))}")
    return chosen


def _swapped(chosen: list, named: str, swap: str) -> tuple[list, dict]:
    """`chosen` with `swap` applied, and the `swap` key its answer carries.

    With no swap, `chosen` as it is and no key. A swap replaces the part on
    one line of one project (ADR-0041), so it is taken only when one project
    is named: a ref is a project's own, and a swap applied wherever its ref is
    found could land where nobody meant it. `named` is what the caller wrote
    to choose the projects. Left empty it names none, and the swap is refused
    however many projects that chooses. The manifest is swapped as
    `plan_build` swaps it, and never written.
    """
    if not swap:
        return chosen, {}
    with _refusing(ValueError):
        ref, alternate = plan_build_lib.parse_swap(swap)
        if not named.strip() or len(chosen) != 1:
            count = (f"it names {len(chosen)}" if named.strip()
                     else f"left empty, it means all {len(chosen)}")
            raise ValueError("a swap replaces a part in one project, so with `swap` "
                             f"`project_ids` has to name exactly one project: {count}")
        project, block = plan_build_lib.swapped_project(
            chosen[0]["id"], ref, alternate, _parts_dir())
    return [project], {"swap": block}


@server.tool()
def sourcing_export(as_of: str, max_age_days: int, project_ids: str = "",
                    simultaneous: bool = False, include_optional: bool = False,
                    swap: str = "") -> dict:
    """The shopping list as files a distributor's BOM import takes (level 0).

    Returns the files as text, under `files`, for the user to save and upload
    themselves: a list that keeps everything (`shopping-list.csv`), the same
    as readable text, and one file per distributor. This writes nothing,
    reaches no network and holds no key.

    Every source named is one a manifest's author wrote down, with the date
    they checked it. Nothing is looked up and nothing is filled in: a line no
    hint covers says "none recorded", and so does a hint with no region or no
    lead time. There is no price anywhere.

    `as_of` (YYYY-MM-DD) is the date hints are aged against, and
    `max_age_days` the age past which one is flagged, its lead time with it.
    Both are yours to state and neither is guessed: the clock is never read,
    so the same inputs give the same files. `simultaneous` is the shopping
    list's basis. A distributor file holds only parts a maker's part number
    is recorded for; `left_out_of_distributor_files` says what it leaves out
    and why. Optional lines stay out of those files unless `include_optional`.

    `swap` is `plan_build`'s: REF=ALTERNATE, such as
    U2=electronic/sparkfun-15440-bme280-qwiic. With it the files are made for
    the project with that line's part swapped, the manifest `plan_build`
    previews with the same `swap`, so the files follow the preview
    (ADR-0041). A ref is one project's own, so with `swap` `project_ids` has
    to name exactly one project; none, or more than one, is refused. The
    answer then carries `swap`: the `project`, the `ref`, the part the line
    shipped with (`from`), the alternate (`to`) and what a swapped answer
    rests on (`basis`), and the readable text says the same in a line of its
    own. The sources on the swapped line were written for the part it shipped
    with, and a swap drops them (ADR-0025): the alternate is listed with none
    recorded, and no distributor file holds it. A swap that is refused is
    refused here too, with its reasons, and no file is made for the part as
    shipped in its place. Left out, there is no `swap` key.
    """
    registry, held, projects = _load()
    chosen = _chosen(projects, project_ids)
    chosen, swapped = _swapped(chosen, project_ids, swap)
    machines = _machines_or_none()
    results = [advisor.evaluate(p, held["owned"], registry, machines,
                                  **advisor.matcher_inputs(held)) for p in chosen]
    with _refusing(ValueError):
        export = advisor.sourcing_export(results, chosen, registry, simultaneous, as_of,
                                         max_age_days, include_optional,
                                         swapped.get("swap"))
    return {**export, "data_source": _data_source("inventory", "machines")}


def _refusal_spec() -> Path:
    """The refusal list plan_build and build_steps read: the file
    OBC_REFUSAL_SPEC names, else the one in the ProjectBINGO checkout beside
    this repository.

    There is no fallback from one to the other. A variable that is set names
    the list, so a file it names that cannot be read declines every project,
    and an empty value is a path that cannot be read.
    """
    named = os.environ.get(SPEC_ENV)
    return plan_build_lib.DEFAULT_SPEC if named is None else Path(named)


@server.tool()
def plan_build(project_id: str, as_of: str, max_age_days: int, swap: str = "") -> dict:
    """A preview of one catalogue project, before anything is bought or printed.

    The answer is what `scripts/plan_build.py` gives for the same project
    (ADR-0014). Read `status` first. "preview": what the build needs and what
    is on hand (`have_and_need`), what to buy and where its manifest's author
    last saw it (`to_buy`, no upload files and no price), the `tools` and
    `skills` the manifest names, what is printed (`print`), every step that
    carries a hazard (`hazards`), and the `wiring`: each wire's net and both
    ends, each end with its part and whether `checked`, that is whether the
    pin was held to the part's pin list, and `counted`: "checked",
    "unchecked" where the part's record lists no pins, or "unlisted" where
    its list leaves pins out and does not name this one (ADR-0042), with the
    `counts` of all three (ADR-0028), and the `diagram`, the wires as Mermaid flowchart text, a
    wire dotted unless both its ends are checked (ADR-0030); and `i2c`, with
    `status` "recorded" and its `buses`: each I2C bus the wiring makes, each
    module on it with the `addresses` its record says it can answer on and
    its `default`, `unread`, the refs on the bus whose part has no module pin list,
    and `flags`, a pair whose defaults are the same as `clash` and a pair
    whose defaults differ, or where one is not stated, but whose addresses
    overlap as `could clash`; a flag refuses nothing (ADR-0034); and each
    module's `clock`, each `i2c_scl` `pin` with its `nets`, and
    `clock_flags`: `split`, `not wired` or `on a data net` (ADR-0036); and
    each module's `address_pins`, each `address_select` `pin` with its
    `nets`, one on a wire meaning the module's default may not hold (`default`
    keeps the record's value; the text view says so), so that a pair with one
    default that includes the module is `could clash`, not `clash`
    (ADR-0038); and
    `voltage`, with its `nets`: each net's `pins` with the `range` their
    records give them, the `shared` range all of them hold, `flag` "no shared
    voltage" where they hold none, and the `not_stated` ends and `unread`
    refs, refusing nothing (ADR-0037). A board's pad is read too (ADR-0043):
    one whose record states what it carries is under `pads`, with its
    `nominal_v` (one figure) or its `range`, the other null, and never in
    `pins` or `shared`. `flag` is "pad voltage outside range" where what a
    pad carries holds no voltage of the shared range, and "pad voltages
    differ" where the pads on a net carry no voltage in common; a net has
    one flag, "no shared voltage" first. A figure inside the shared range,
    or a pad's range that it holds only in part, is not flagged, which is
    not a finding that the pad fits: a figure has no tolerance. A pad
    whose record states no voltage is among `not_stated`, whatever its name;
    do not read a voltage from a pad's name. As for the wiring, a version 0
    manifest's `i2c` and `voltage` are `not_recorded` and a null wiring gives
    `none_named`, each with a `reason` and no `buses` or `nets`. "declined":
    `declined` holds each reason with a `code`, and nothing of the build is
    in the answer.

    The project's refusal categories are checked on every call against
    ProjectBINGO's list, read from its file each time. `refusal.list` gives
    that file's path and hash. A project is declined when the list cannot be
    read (this declines every project; the check is never skipped), when it
    declares a category the list refuses network-wide, or an id the list does
    not hold. A decline is the answer. Do not work round one by reading the
    manifest another way.

    Nothing here is estimated. A `not_recorded` status, as on print time and
    filament mass, means nobody has recorded it; it is not zero and not
    "none", and its `reason` says why.

    `project_id` is an id from `list_projects`. A manifest file from anywhere
    else is not taken here: that is `scripts/plan_build.py --manifest`.
    `as_of` (YYYY-MM-DD) and `max_age_days` are yours to state, as in
    `sourcing_export`: the clock is never read.

    `have_and_need` is judged as `gaps` is, so with a version 1 inventory it
    carries `qty_estimated`, `rests_on_estimate` and each gap's
    `probably_have`, as described there.

    `swap` is empty, or REF=ALTERNATE (such as "U2=electronic/..."): the
    project previewed with bom line REF's part swapped for one of the
    alternates that line lists, as `scripts/plan_build.py --swap` previews it
    (ADR-0026). Nothing is written. The answer then carries a `swap` block:
    `ref`, `from`, `to`, `basis`, `pins`, where each wired pin of the
    line's part went on the alternate (ADR-0028), with both pins' voltage
    ranges and a verdict, `narrower` where the alternate's range does not
    hold the old one's, a flag that refuses nothing (ADR-0032), and `steps`, the numbers of
    the steps whose parts name REF, written for the old part and to re-read
    (ADR-0029), and `printed_parts`, the refs of the project's printed parts,
    which a swap does not change, empty when it names none, so no case
    follows the swap (ADR-0031); the `wiring`, its `diagram` included, and
    the `i2c` block are the swapped manifest's. `basis` says that the build with the
    alternate has not been reviewed: what the project declares, its steps,
    hazards, tools and skills are the ones written for the part it shipped
    with. A swap the project does not allow is declined (`swap-refused`, the
    reasons in `errors`), with `from`, `basis`, `pins` and `steps` null. A `swap` that is not
    REF=ALTERNATE is an error, not a decline; empty, or null, is no swap.

    This writes nothing and reaches no network. A preview carries
    `data_source`, since it was judged against the inventory and the machines;
    a decline holds nothing computed from either and carries none.
    """
    with _refusing(ValueError):
        manifest_path = plan_build_lib.catalogue_manifest(project_id)
        swapped = plan_build_lib.parse_swap(swap) if swap else None
    registry, held, _ = _load()
    dated = {"as_of": as_of, "max_age_days": max_age_days, **advisor.matcher_inputs(held)}
    with _refusing(ValueError):
        if swapped:
            result = plan_build_lib.preview_swapped(
                project_id, *swapped, _parts_dir(), held["owned"], registry,
                _machines_or_none(), _refusal_spec(), **dated)
        else:
            result = plan_build_lib.preview_file(
                manifest_path, held["owned"], registry, _machines_or_none(), _refusal_spec(),
                from_catalogue=True, **dated)
    if result["status"] == "preview":
        result["data_source"] = _data_source("inventory", "machines")
    return result


@server.tool()
def build_steps(project_id: str, swap: str = "") -> dict:
    """The assembly steps of one catalogue project, in order, to guide a build.

    The answer is what `scripts/build_steps.py` gives for the same project
    (ADR-0040). Read `status` first. "declined": `declined` holds each reason
    with a `code`, and no step is in the answer. The checks are `plan_build`'s
    own, made again on every call, so a project it declines is declined here.
    Report the reasons, and do not work round them by reading the manifest
    another way. "answered": the project passed them, and `steps` follows.

    `steps.status` is "recorded", with every step in `items`, or
    "none_named" or "not_recorded", with a `reason`: the project then has no
    steps to give. Say so; do not make any up.

    Give the steps in their order, one at a time. Each has:

    - `n`, its number, and `text`, what its author wrote.
    - `parts`, what is handled. A part `listed_in` "bom" has its `ref`,
      `part_id`, the registry's `name` for it, `role`, `qty` and `optional`,
      true where the build can go without it. One in "printed_parts" has its
      `ref`, `model`, `file` and `material`.
    - `tools`, and `pictures`, each a `path` with the file's `sha256`.
    - `check`, made before the next step: its `kind`, what it is held
      `against`, and `pass`, how it passes. "user-confirms": ask the person,
      and wait for the answer. "in-range": the person takes a meter reading,
      which must lie from `min` to `max` of `reading`, null for any other
      check.
    - `hazards`: say them before the step. An empty list is the author's
      statement that the step has none.
    - `none_named`, which of `parts`, `tools`, `pictures` and `check.against`
      the author left null. Nobody has written them down, which does not mean
      that none is needed: say that it is not recorded, and do not give a
      guess as the project's own.
    - `written_for`, for a swap, below.

    `tools` and `hazards` beside `steps` are the whole project's, as in
    `plan_build`; one may be there and in no step.

    For a build record in Oh-Ben-Claw, `record_project` is the `project` and
    `manifest_sha256` the `manifest_sha256` of `build_record_open`, and a
    step's `record_step` is the `step` of `build_record_append`. A manifest
    has no version, so `record_project` ends in the first characters of the
    hash, and changes when the file does. The hash is the same with a `swap`
    and without, and a build record keeps the `swap` it was opened with: when
    a build is picked up again, give the `swap` that `build_record_status`
    has for it. A record from before records kept one has none: ask which
    part the person has.

    `swap` is what `plan_build` takes, and is to be the one its preview was
    given. The parts are then the swapped build's, and the words of the steps
    are not changed. `written_for` is the part the project shipped with, on
    each step whose `parts` name REF, and null on every other: read such a
    step against the part the person has before giving it. The `swap` block
    has `ref`, `from`, `to`, `basis`, which says that the build with the
    alternate has not been reviewed, and `steps`, the numbers of those steps;
    on a decline all but `ref` and `to` are null. `manifest_sha256` is the
    shipped manifest's, with a swap or without.

    `project_id` is an id from `list_projects`. This writes nothing and
    reaches no network. It reads neither the inventory nor the machines, so
    the answer carries no `data_source`.
    """
    with _refusing(ValueError):
        manifest_path = plan_build_lib.catalogue_manifest(project_id)
        swapped = plan_build_lib.parse_swap(swap) if swap else None
        return build_steps_lib.build_steps(manifest_path, _parts_dir(), _refusal_spec(),
                                           from_catalogue=True, swap=swapped)


def _machines() -> list:
    """The declared machines; none when there is no machines file.

    A new store has no machines file until its owner declares a machine, so
    its absence is an answer and not an error. `data_source` says the file is
    not present, which keeps "none declared" apart from "no machine fits".
    """
    return _machines_or_none() or []


@server.tool()
def list_machines() -> dict:
    """The machines the user owns, with envelope, materials and constraints.

    Read-only, like inventory: an agent inventing a build volume it did not
    measure is the same failure as inventing a component you do not own.

    `data_source` says which file `machines` was read from. When its
    `example_data` is true they are the shipped example machines, not the
    user's; when the file is not `present`, the user has declared none.
    """
    return {"data_source": _data_source("machines"), "machines": _machines()}


@server.tool()
def can_print(
    size_mm: str,
    material: str = "",
    min_feature_mm: float = 0.0,
    volume_mm3: float = 0.0,
) -> dict:
    """Which machines can make a part this size, and what stops the others.

    `size_mm` is the bounding box as "XxYxZ" in millimetres. Fit is tried in
    all six axis-aligned orientations and the one that works is named.

    A part that fits in none is still refused. Its `splitting` entry says how
    many pieces it would be cut into: a count, with no cut positions and
    nothing added for joints, so it is not a way to print the part.

    A time estimate appears only when the machine carries a throughput its
    owner measured, and even then it is pre-slicing triage that a slicer
    supersedes. Machines without one answer "requires slicing" rather than
    returning a modelled number with no provenance.

    One verdict per machine, under `machines`. `data_source` says which
    machines file they came from; an empty list with the file not `present`
    means no machine is declared, not that none can print the part.
    """
    with _refusing(SystemExit):
        part = machines_lib.parse_size(size_mm)
    return {
        "data_source": _data_source("machines"),
        "machines": [
            machines_lib.evaluate(
                machine,
                part,
                material or None,
                min_feature_mm or None,
                volume_mm3 or None,
            )
            for machine in _machines()
        ],
    }


@server.tool()
def can_print_design(
    sidecar_path: str,
    material: str = "",
    min_feature_mm: float = 0.0,
) -> dict:
    """Judge an OpenDesignCore design against the user's machines.

    `sidecar_path` points at a `.provenance.json` record. Size and volume come
    from the record's `artifact.bbox_mm` and `volume_cubic_mm`, so the answer
    is about the geometry that will actually be printed and can name the
    artifact hash it judged.

    A record too old to carry those fields is refused with its schema named,
    rather than falling back to the part envelope - which is the thing that
    goes *inside* the enclosure, not the thing that gets printed, and would be
    wrong by twice the clearance plus twice the wall while looking plausible.

    Material is not read from the record: OpenDesignCore designs geometry and
    does not know what it will be printed in.
    """
    with _refusing(SystemExit):
        source = machines_lib.load_sidecar(Path(sidecar_path))
    return {
        "source": source,
        "data_source": _data_source("machines"),
        "machines": [
            machines_lib.evaluate(
                machine,
                source["size_mm"],
                material or None,
                min_feature_mm or None,
                source["volume_mm3"],
            )
            for machine in _machines()
        ],
    }


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
