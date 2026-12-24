"""Every refusal of obc_mcp reaches its caller with the reason.

From SDK 2.1 on, an ordinary exception counts as a crash: it arrives as "Error
executing tool <name>", without the text that a ToolError keeps. A SystemExit,
with which some of the scripts stop a command line, gets no answer at all and
ends the server. So every refusal below is tried twice: on the tool as a
function, against the stand-in for the SDK that load_server uses, and through a
client in the same process, as an assistant reads it, which needs the SDK.
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]

import plan_build  # noqa: E402
from test_plan_build import AS_OF, MAX_AGE, WithSpec, part, version_0  # noqa: E402
from test_store import environment, load_server  # noqa: E402

try:
    from mcp import Client
except ImportError:
    Client = None

BOARD = version_0()["requires"][0]["part_id"]


class WithRefusals(WithSpec):
    """A catalogue, a registry, an inventory and a refusal list that the tools
    can answer from, and beside them the files that make each tool refuse."""

    def setUp(self):
        super().setUp()
        for folder in ("projects", "parts/data"):
            (self.folder / folder).mkdir(parents=True)
        self.put("projects/cut-down.json", version_0())
        self.put("parts/data/board.json", part(BOARD))
        patcher = mock.patch.object(plan_build, "CATALOGUE", self.folder / "projects")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings = {
            "OPC_DIR": self.folder / "parts",
            "OBC_INVENTORY": self.put("inventory.json", {
                "schema_version": 0, "items": [{"part_id": BOARD, "qty": 1}]}),
            "OBC_MACHINES": self.folder / "no-machines-file.json",
            "OBC_REFUSAL_SPEC": self.spec,
        }

    def put(self, name: str, doc) -> Path:
        return self.write(json.dumps(doc), name)

    def refusals(self) -> tuple:
        """Each as the tool, what it is asked, the settings that differ, and
        words of the reason."""
        nowhere = self.folder / "nowhere"
        dated = {"as_of": AS_OF, "max_age_days": MAX_AGE}
        cut_down = {"project_id": "cut-down"}
        # gaps and the two lists read the catalogue as shipped, which setUp leaves alone.
        shipped = {"project_id": "env-monitor-modules"}
        one_project = "`project_ids` has to name exactly one project: left empty, it means all "
        old_sidecar =self.put("old.provenance.json", {"schema": "odc/provenance/0.1"})
        no_machines = self.put("machines.json", {"schema_version": 0, "machines": []})
        later_version = self.put("later.json", {"schema_version": 9, "items": []})
        unknown_part = self.put("unknown-part.json", {
            "schema_version": 0, "items": [{"part_id": "boards/unknown", "qty": 1}]})
        not_a_date = "as_of must be a date written YYYY-MM-DD, not 'yesterday'"
        no_parts = "OpenPartsCore data not found at "
        return (
            # What the caller asks for.
            ("gaps", {"project_id": "nope"}, {}, "unknown project 'nope'. Known: "),
            ("shopping_list", {"project_ids": "nope"}, {}, "unknown project(s): nope"),
            ("sourcing_export", {**dated, "project_ids": "nope"}, {}, "unknown project(s): nope"),
            ("sourcing_export", {**dated, "as_of": "yesterday"}, {}, not_a_date),
            # A swap: how it is spelt, and the one project it is for (ADR-0041).
            ("gaps", {**shipped, "swap": "U2"}, {}, "a swap is REF=ALTERNATE"),
            ("shopping_list", {"swap": "U2"}, {}, "a swap is REF=ALTERNATE"),
            ("sourcing_export", {**dated, "swap": "U2"}, {}, "a swap is REF=ALTERNATE"),
            ("shopping_list", {"swap": "U2=boards/any"}, {}, one_project),
            ("sourcing_export", {**dated, "swap": "U2=boards/any"}, {}, one_project),
            ("plan_build", {**dated, "project_id": "nope"}, {},
             "unknown project 'nope'. Known: cut-down"),
            ("plan_build", {**dated, **cut_down, "as_of": "yesterday"}, {}, not_a_date),
            ("plan_build", {**dated, **cut_down, "max_age_days": -1}, {},
             "max_age_days must be a whole number of days, 0 or more, not -1"),
            ("plan_build", {**dated, **cut_down, "swap": "U2"}, {}, "a swap is REF=ALTERNATE"),
            ("build_steps", {"project_id": "nope"}, {}, "unknown project 'nope'. Known: cut-down"),
            ("build_steps", {**cut_down, "swap": "U2"}, {}, "a swap is REF=ALTERNATE"),
            ("can_print", {"size_mm": "40x30"}, {}, "must be XxYxZ in mm, got '40x30'"),
            ("can_print", {"size_mm": "axbxc"}, {}, "must be numeric, got 'axbxc'"),
            ("can_print_design", {"sidecar_path": str(nowhere)}, {}, "no sidecar at "),
            ("can_print_design", {"sidecar_path": str(old_sidecar)}, {},
             "does not record the artifact's own dimensions"),
            # What the settings name.
            ("inventory", {}, {"OBC_STORE": nowhere}, "the folder does not exist"),
            ("inventory", {}, {"OBC_INVENTORY": later_version}, "has schema_version 9"),
            ("inventory", {}, {"OPC_DIR": nowhere}, no_parts),
            ("what_can_i_build", {}, {"OBC_INVENTORY": later_version}, "has schema_version 9"),
            ("what_can_i_build", {}, {"OBC_INVENTORY": unknown_part},
             "parts that are not in the registry: boards/unknown"),
            ("list_projects", {}, {"OPC_DIR": nowhere}, no_parts),
            ("build_steps", cut_down, {"OPC_DIR": nowhere}, no_parts),
            ("list_machines", {}, {"OBC_MACHINES": no_machines}, "declares no machines"),
        )


class AsTheServerRaisesThemTests(WithRefusals):

    @classmethod
    def setUpClass(cls):
        cls.server = load_server()

    def test_every_refusal_is_a_tool_error_with_its_reason(self):
        for tool, asked, settings, reason in self.refusals():
            with self.subTest(tool=tool, asked=asked, settings=settings), \
                    environment(**{**self.settings, **settings}):
                with self.assertRaises(self.server.ToolError) as refused:
                    getattr(self.server, tool)(**asked)
                self.assertIn(reason, str(refused.exception))

    def test_a_broken_parts_file_is_a_fault_not_a_refusal(self):
        # Python reports both as a kind of ValueError, which is also what
        # read_inventory refuses with, one line further on.
        for data, fault in ((b"{", json.JSONDecodeError), (b"\xff", UnicodeDecodeError)):
            (self.folder / "parts/data/broken.json").write_bytes(data)
            for tool in ("inventory", "what_can_i_build"):
                with self.subTest(tool=tool, data=data), environment(**self.settings), \
                        self.assertRaises(fault):
                    getattr(self.server, tool)()


@unittest.skipUnless(Client, "needs the MCP SDK, which CI's with-the-sdk job installs")
class AsTheCallerReadsThemTests(WithRefusals):

    @classmethod
    def setUpClass(cls):
        from obc_mcp import server
        cls.server = server.server

    def ask(self, method: str, *args):
        async def ask():
            async with Client(self.server) as client:
                return await getattr(client, method)(*args)
        return asyncio.run(ask())

    def test_every_refusal_arrives_with_its_reason(self):
        for tool, asked, settings, reason in self.refusals():
            with self.subTest(tool=tool, asked=asked, settings=settings), \
                    environment(**{**self.settings, **settings}):
                answer = self.ask("call_tool", tool, asked)
                self.assertTrue(answer.is_error, answer)
                self.assertIn(reason, answer.content[0].text)

    def test_every_tool_is_among_them(self):
        tools = {tool.name for tool in self.ask("list_tools").tools}
        self.assertEqual({tool for tool, *_ in self.refusals()}, tools)


if __name__ == "__main__":
    unittest.main()
