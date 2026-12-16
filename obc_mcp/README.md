# obc_mcp — MCP surface

Exposes the build advisor to any MCP client, so an agent can answer "what can I build with what I own" without shelling out to the CLI.

## Install and register

```
pip install -r obc_mcp/requirements.txt
claude mcp add openbuildcore --scope user -- python -m obc_mcp.server
```

Verified connected against a real client, not just imported.

Environment: `OBC_INVENTORY` (default `example/inventory.json`), `OBC_MACHINES` (default `example/machines.json`), `OPC_DIR` (default `../OpenPartsCore`).

## Tools

| Tool | Does |
|---|---|
| `inventory` | What the user owns — ids, quantities, capabilities |
| `list_projects` | Known projects and their requirements |
| `what_can_i_build` | Every project evaluated against the inventory |
| `gaps` | One project's shortfalls, with registry-derived suggestions |
| `shopping_list` | Gaps aggregated, with an explicit sequential/simultaneous basis |
| `sourcing_export` | The shopping list as files to save and upload: the full list, a readable text, and one BOM file each for DigiKey and Mouser, from the sources a manifest's author wrote down. `as_of` and `max_age_days` are required; a hint older than that is flagged and left out of the upload files. Returns text, writes nothing, looks nothing up, holds no price (ADR-0012) |
| `list_machines` | The machines the user owns, with envelope, materials and constraints |
| `can_print` | Which machines can make a part this size, and what stops the others |
| `can_print_design` | The same, for an OpenDesignCore design, read from its provenance record |

## Why everything executes

OpenDesignCore ADR-0009 draws the line at the store boundary: effects confined to a peer's own content-addressed stores execute, anything reaching beyond stops at a proposal. Nothing here writes to a store, moves hardware, or reaches a fabricator — so all nine tools execute, and there is nothing to propose.

**There is deliberately no tool that edits inventory or machines.** Both are the user's own record of physical objects. An agent quietly deciding you own three more resistors than you do would poison every answer downstream, and the error would only surface at the bench. The same applies to a build volume nobody measured.

`can_print` will often decline to estimate time. That is the design (ADR-0005): a time estimate appears only when the machine record carries a throughput its owner measured, and everything else answers "requires slicing" rather than returning a modelled number an agent would present as a measurement.

## Note on the SDK

Written against **MCP Python SDK 2.x**, where `MCPServer` replaced `FastMCP`. `requirements.txt` pins `mcp>=2.0,<3`: 2.0.0 is the first release with `from mcp.server import MCPServer` (measured, and held by `tests/test_sdk_pin.py`), and a 3.x is checked before it is admitted. If the import fails, the server says which case it is: SDK missing, too old or too new for that range, or in range and broken for another reason. `mcp.server.fastmcp` no longer exists — AdvancedStudio's `studio-mcp` still imports it and does not start against 2.0.0. The package here is named `obc_mcp` rather than `mcp` so it cannot shadow the SDK.
