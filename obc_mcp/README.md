# obc_mcp — MCP surface

Exposes the build advisor to any MCP client, so an agent can answer "what can I build with what I own" without shelling out to the CLI.

## Install and register

```
pip install -r obc_mcp/requirements.txt
claude mcp add openbuildcore --scope user -- python -m obc_mcp.server
```

Verified connected against a real client, not just imported.

Environment: `OBC_STORE`, the full path of the user's store, the folder that holds `machines.json` and `inventory.json` (ADR-0013; make one with `python scripts/store.py init <folder>`). `OPC_DIR` (default `../OpenPartsCore`). `OBC_INVENTORY` and `OBC_MACHINES` still name one file each when no store is configured; either of them set beside `OBC_STORE` is refused. With none of them set the server reads `example/inventory.json` and `example/machines.json`.

`OBC_REFUSAL_SPEC` is the full path of ProjectBINGO's `REFUSAL-CATEGORIES.md`, which `plan_build` and `build_steps` read on every call (default `../ProjectBINGO/v3/specs/REFUSAL-CATEGORIES.md`, a ProjectBINGO checkout beside this repository). It is the server's `--spec`, as `OPC_DIR` is its `--parts`, and whoever starts the server sets it: no tool takes the path as an argument. Set it where ProjectBINGO is not beside this repository, as in OBC Master, which keeps it at `distribution/ProjectBINGO`; otherwise every preview is declined. A variable that is set is the only place looked. A file it names that cannot be read declines every preview, and so does an empty value; the sibling checkout is not tried instead.

## Whose data an answer is about

Every answer that read the inventory or the machines carries a `data_source` block, so a caller can tell the user's records from the shipped example without knowing how the server was started:

```
"data_source": {
  "inventory": {"path": "...", "origin": "example", "example": true, "present": true},
  "machines":  {"path": "...", "origin": "example", "example": true, "present": true},
  "example_data": true,
  "note": "This was computed from the example files shipped with OpenBuildCore. They are not the user's records: ..."
}
```

`origin` is `store`, `variable` or `example`. `example_data` is true when any file read is the shipped example, and `note` is then a sentence saying so; otherwise `note` is null. `present` is false for a store with no machines file, which means no machines are declared and is answered with an empty list. A store that is not where `OBC_STORE` says is a tool error, never an answer from the example.

To carry the block, `inventory`, `what_can_i_build`, `list_machines` and `can_print` return an object (`data_source` plus `items`, `results` or `machines`) where they used to return a bare list. The other tools already returned an object and gain the key. `list_projects` gives no user data and is unchanged; `build_steps` reads none, and its answer has no such block. `plan_build` carries the block on a preview and not on a decline, which holds nothing computed from either file.

## Tools

| Tool | Does |
|---|---|
| `inventory` | What the user owns — ids, quantities, capabilities |
| `list_projects` | Known projects and their requirements |
| `what_can_i_build` | Every project evaluated against the inventory. With a version 1 inventory each entry of `allocated` carries `qty_estimated`, each result `rests_on_estimate`, and each gap `probably_have` (ADR-0020). `ranking` puts the projects in order, nearest to built first, each with the values it was sorted by (ADR-0033), and with a version 1 inventory `rests_on_estimate`, which does not move it (ADR-0035) |
| `gaps` | One project's shortfalls, with registry-derived suggestions, and with a version 1 inventory the same `qty_estimated`, `rests_on_estimate` and `probably_have` keys (ADR-0020). With `swap`, spelled `REF=ALTERNATE` as `plan_build` takes it, they are the shortfalls of the project with that part swapped for one of its alternates, and the answer carries `swap`: the project, the ref, the part swapped out, the alternate, and the preview's sentence on what has not been reviewed (ADR-0041) |
| `shopping_list` | Gaps aggregated, with an explicit sequential/simultaneous basis. With `swap` the list is for one project with a part swapped, so `project_ids` has to name exactly one project, and the answer carries the same `swap`; a swap that cannot be made refuses the call, and no list for the shipped part is given in its place (ADR-0041) |
| `sourcing_export` | The shopping list as files to save and upload: the full list, a readable text, and one BOM file each for DigiKey and Mouser, from the sources a manifest's author wrote down. `as_of` and `max_age_days` are required; a hint older than that is flagged and left out of the upload files. Returns text, writes nothing, looks nothing up, holds no price (ADR-0012). With `swap`, for one project as for `shopping_list`: the readable text says what was swapped, and the alternate is listed with no source and left out of the upload files, since a swap drops the line's hints (ADR-0025, ADR-0041) |
| `plan_build` | A preview of one catalogue project before anything is bought or printed (ADR-0014): what it needs against what is held, what to buy and where its author last saw it, the tools and skills it names, what is printed, every step with a hazard, and the wiring, with how many wire ends a part record backs (ADR-0028) and a Mermaid diagram of it (ADR-0030), and each I2C bus with each module's addresses and default, flagging a pair whose defaults are the same as `clash` and a pair whose defaults differ, or where one is not stated, but whose addresses overlap as `could clash`, and refusing nothing (ADR-0034), and each module's `clock`, each clock pin with its nets, with `clock_flags` for a bus where no net is common to all the wired clocks (`split`), a module with no clock pin wired (`not wired`), or a clock pin on a bus's data net, with whose data is there (`on a data net`) (ADR-0036), and each module's `address_pins`, each address-select pin with its nets, any of them on a wire meaning the module's default may not hold (`default` keeps the record's value; the text view says so), so that a pair with one default that includes the module is `could clash`, not `clash` (ADR-0038), and `voltage`: each net with the range each pin's record gives it, the range they all hold (`shared`), and a net whose pins hold none flagged `no shared voltage`, refusing nothing (ADR-0037); a board pad whose record states what it carries is listed under `pads`, never in `shared`, and flagged when it holds no voltage of that range or none in common with another pad on its net (ADR-0043). The project's refusal categories are checked on every call against ProjectBINGO's list, read from its file each time; when the list cannot be read, or the project declares a category the list refuses network-wide or an id the list does not hold, the answer is `status: "declined"` with the reasons and nothing of the build. The answer is what `scripts/plan_build.py <project-id> --json` prints, plus `data_source` on a preview. Its `have_and_need` carries the keys `gaps` does (ADR-0020). Takes a project id from `list_projects`, never a file path; `as_of` and `max_age_days` are required. An optional `swap`, REF=ALTERNATE as `--swap` takes it, previews the project with one bom line's part swapped for one of its alternates, with a `swap` block that says where each wired pin went and whether its voltage range on the alternate is narrower (ADR-0032), which steps to re-read and which printed parts the project names, none of which a swap changes (ADR-0026, ADR-0027, ADR-0028, ADR-0029, ADR-0031); a swap the project does not allow is declined (`swap-refused`), and one that is not REF=ALTERNATE is an error. Writes nothing, estimates nothing |
| `build_steps` | A catalogue project's assembly steps, in order (ADR-0040): each with its parts by name, its tools, its pictures, its check and its hazards. `none_named` says which of its `parts`, `tools`, `pictures` and `check.against` the manifest leaves null. A version 0 manifest has no steps, and the answer says so; a project `plan_build` declines gives none either. With them come the manifest's SHA-256 and the names a build record in Oh-Ben-Claw takes. `swap` is `plan_build`'s: the steps then name the alternate, and each step written for the shipped part says so. Takes no date, and reads neither the inventory nor the machines |
| `list_machines` | The machines the user owns, with envelope, materials and constraints |
| `can_print` | Which machines can make a part this size, and what stops the others |
| `can_print_design` | The same, for an OpenDesignCore design, read from its provenance record |

## Why everything executes

OpenDesignCore ADR-0009 draws the line at the store boundary: effects confined to a peer's own content-addressed stores execute, anything reaching beyond stops at a proposal. Nothing here writes to a store, moves hardware, or reaches a fabricator — so all eleven tools execute, and there is nothing to propose.

**There is deliberately no tool that edits inventory or machines.** Both are the user's own record of physical objects. An agent quietly deciding you own three more resistors than you do would poison every answer downstream, and the error would only surface at the bench. The same applies to a build volume nobody measured.

`can_print` will often decline to estimate time. That is the design (ADR-0005): a time estimate appears only when the machine record carries a throughput its owner measured, and everything else answers "requires slicing" rather than returning a modelled number an agent would present as a measurement.

## Note on the SDK

Written against **MCP Python SDK 2.x**, where `MCPServer` replaced `FastMCP`. `requirements.txt` pins `mcp>=2.0,<3`: 2.0.0 is the first release with `from mcp.server import MCPServer` (measured, and held by `tests/test_sdk_pin.py`), and a 3.x is checked before it is admitted. If the import fails, the server says which case it is: SDK missing, too old or too new for that range, or in range and broken for another reason. `mcp.server.fastmcp` no longer exists — AdvancedStudio's `studio-mcp` still imports it and does not start against 2.0.0. The package here is named `obc_mcp` rather than `mcp` so it cannot shadow the SDK.

From SDK 2.1 on, an ordinary exception counts as a crash: the caller reads only which tool failed, and the rest is in the server's log. So every refusal here is raised as a `ToolError`, whose text reaches the caller. Anything else that gets out of a tool is a fault.
