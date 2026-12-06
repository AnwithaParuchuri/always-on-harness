import asyncio
import tempfile
import unittest
from pathlib import Path

from harness.config import Settings
from harness.example_tools import TOOLS
from harness.runtime import ClaudeRuntime, memory_file_guard


class ToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_file_permissions_confine_memory_tools_to_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memory = root / "alice"
            memory.mkdir()
            outside = root / "outside.md"
            outside.touch()
            (memory / "outside.md").symlink_to(outside)
            guard = memory_file_guard(memory)
            self.assertEqual(await guard(
                {"tool_input": {"file_path": str(memory / "MEMORY.md")}}, None, None,
            ), {})
            for path in (outside, memory / ".." / "outside.md", memory / "outside.md",
                         memory / "settings.json", Path("MEMORY.md")):
                decision = await guard({"tool_input": {"file_path": str(path)}}, None, None)
                self.assertEqual(decision["hookSpecificOutput"]["permissionDecision"], "deny")

    async def test_cart_rejects_invalid_changes_and_preserves_budget_on_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = ClaudeRuntime(Settings(data_dir=Path(directory)), TOOLS)
            state = {}
            events = []
            handler = runtime.bind_tool(
                "replace_cart", state, asyncio.Lock(), lambda *event: events.append(event),
            ).handler
            first = await handler({"items": [{"sku": "beans", "quantity": 2}], "budget_cents": 400})
            self.assertFalse(first.get("is_error", False))
            self.assertEqual(state["cart"]["subtotal_cents"], 298)
            for items in [
                [{"sku": "yogurt", "quantity": 1}],
                [{"sku": "not-a-sku", "quantity": 1}],
                [{"sku": "beans", "quantity": 3}],
                [{"sku": "beans", "quantity": "1"}],
            ]:
                self.assertTrue((await handler({"items": items}))["is_error"])
                self.assertEqual(state["cart"]["subtotal_cents"], 298)
            self.assertFalse((await handler({"items": [{"sku": "lime", "quantity": 3}]})).get("is_error", False))
            self.assertEqual(state["cart"]["budget_cents"], 400)
            self.assertEqual(state["cart"]["subtotal_cents"], 207)
            self.assertEqual(sum(event[0] == "tool_failed" for event in events), 4)


class MemoryTests(unittest.TestCase):
    def test_load_linked_topics_within_scope_and_budget(self):
        from harness.runtime import memory_preview
        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp).resolve() / "profile"
            profile.mkdir()
            (profile / "MEMORY.md").write_text("[a](a.md) [private](../outside.md) [link](link.md)")
            (profile / "a.md").write_text("Preferred counter is Juniper")
            (profile.parent / "outside.md").write_text("PRIVATE")
            (profile / "link.md").symlink_to(profile.parent / "outside.md")
            preview = memory_preview(profile, 1000)
            self.assertIn("Juniper", preview)
            self.assertNotIn("PRIVATE", preview)
            self.assertEqual(len(memory_preview(profile, 10)), 10)
            self.assertEqual(memory_preview(profile, 0), "")

    def test_sdk_init_trace_compaction_and_subagent_scope(self):
        from claude_agent_sdk import SystemMessage, ResultMessage
        from harness.config import load_workflows
        from harness.actions import TOOLS as ACTIONS
        from harness.runtime import delegate_guard
        from unittest.mock import patch
        async def probe(dir):
            settings = Settings(data_dir=Path(dir))
            registry = {**TOOLS, **ACTIONS}
            workflow = load_workflows(settings, set(registry))["main"]
            captured = []
            async def query(prompt, options):
                self.assertEqual(options.agents["reviewer"].tools, [])
                self.assertTrue(options.fork_session)
                self.assertEqual(options.resume, "checkpoint")
                self.assertTrue(options.strict_mcp_config)
                self.assertNotIn("Bash", options.tools)
                yield SystemMessage("compact_boundary", {})
                yield ResultMessage("success", 1, 1, False, 1, "next", result="ok")
            guard = delegate_guard(workflow.subagents)
            deny = await guard({"tool_input":{"subagent_type":"unknown"}}, None, None)
            self.assertEqual(deny["hookSpecificOutput"]["permissionDecision"], "deny")
            with patch("harness.runtime.query", query):
                await ClaudeRuntime(settings, registry).run(workflow, "test", "checkpoint", {},
                                                          lambda *row: captured.append(row))
            self.assertIn(("context_compacted", None), captured)
        with tempfile.TemporaryDirectory() as temp:
            asyncio.run(probe(temp))
