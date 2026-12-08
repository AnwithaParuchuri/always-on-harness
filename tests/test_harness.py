import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from harness.config import Settings
from harness.example_tools import TOOLS
from harness.grocery_research import research_tools
from harness.runtime import ClaudeRuntime, memory_file_guard


class ToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_procedure_save_claim_gets_one_retry_until_role_file_write(self):
        from harness.runtime import procedure_write_hooks
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "procedure-main.md"
            claim = {"last_assistant_message": "I've saved your standing routine."}
            state = {}
            observe, stop, unverified = procedure_write_hooks([path], state)
            self.assertEqual(await stop({"last_assistant_message": "The subtotal is $5."}, None, None), {})
            self.assertEqual((await stop(claim, None, None))["decision"], "block")
            self.assertEqual(await stop(claim, None, None), {})
            observe, stop, unverified = procedure_write_hooks([path], state)
            self.assertTrue(unverified(claim["last_assistant_message"]))
            state["_actions"] = [{"kind": "procedure"}]
            self.assertFalse(unverified("I've saved a candidate procedure for review."))
            state.clear()
            path.write_text("A routine")
            await observe({"tool_input": {"file_path": str(path)}}, None, None)
            self.assertFalse(unverified(claim["last_assistant_message"]))
            self.assertEqual(await stop(claim, None, None), {})

    async def test_explicit_delegation_needs_an_actual_named_tool_return(self):
        from harness.runtime import named_delegate_hooks
        observe, stop = named_delegate_hooks("grocery-research")
        await observe({"tool_input": {"subagent_type": "reviewer"}}, None, None)
        self.assertEqual((await stop({}, None, None))["decision"], "block")
        self.assertEqual(await stop({}, None, None), {})
        observe, stop = named_delegate_hooks("grocery-research")
        await observe({"tool_input": {"subagent_type": "grocery-research"}, "tool_response": {}}, None, None)
        self.assertEqual(await stop({}, None, None), {})

    async def test_specialist_receipt_check_is_bounded_and_isolated_by_child_id(self):
        from harness.runtime import completion_hooks
        observe, stop = completion_hooks("research", ["quote"])
        first = {"agent_type": "research", "agent_id": "a"}
        second = {"agent_type": "research", "agent_id": "b"}
        await observe({**first, "tool_response": {"content": []}}, None, None)
        self.assertEqual(await stop(first, None, None), {})
        await observe({**second, "tool_response": {"isError": True}}, None, None)
        self.assertEqual((await stop(second, None, None))["decision"], "block")
        self.assertEqual(await stop(second, None, None), {})

    async def test_shared_cart_comparison_preserves_budget_and_produces_verified_differences(self):
        tool = TOOLS["compare_baskets"]
        state = {"cart": {"items": [], "budget_cents": 1000, "subtotal_cents": 0}}
        before = json.loads(json.dumps(state))
        request = tool.input_type(
            common_items=[{"sku": "tortillas", "quantity": 1}, {"sku": "salsa-roja", "quantity": 1}],
            alternatives=[{"label": sku, "items": [{"sku": sku, "quantity": 1}]} for sku in ("beans", "tofu", "yogurt")],
        )
        beans, tofu, yogurt = tool.handler(state, request)["options"]
        self.assertEqual((beans["subtotal_cents"], beans["within_budget"]), (897, True))
        self.assertEqual((tofu["subtotal_cents"], tofu["within_budget"], tofu["over_budget_cents"]), (1047, False, 47))
        self.assertIn("0 units", yogurt["error"])
        request.alternatives[0].items.extend(request.common_items)
        self.assertEqual(tool.handler(state, request)["options"][0], beans)
        self.assertEqual(state["cart"], before["cart"])
        write = TOOLS["replace_cart"]
        selected = write.input_type(quote_id=beans["quote_id"])
        self.assertEqual(write.handler(state, selected)["subtotal_cents"], 897)
        for args in ({"quote_id": beans["quote_id"]}, {"items": state["grocery_proposals"][beans["quote_id"]]["items"]}):
            fresh = {"grocery_proposals": state["grocery_proposals"]}
            self.assertEqual(write.handler(fresh, write.input_type(**args, budget_cents=10_000))["budget_cents"], 1000)
        from harness.tooling import ToolError
        for invalid in ({"quote_id": "unknown"}, {"quote_id": beans["quote_id"], "store_id": "pantry"},
                        {"quote_id": beans["quote_id"], "budget_cents": 100}):
            with self.assertRaises(ToolError):
                write.handler(state, write.input_type(**invalid))
            self.assertEqual(state["cart"]["subtotal_cents"], 897)

    async def test_nearby_stores_quote_their_own_inventory(self):
        def call(name, state, **kwargs):
            tool = TOOLS[name]
            return tool.handler(state, tool.input_type(**kwargs))

        from harness.tooling import ToolError
        state = {}
        nearby = call("find_nearby_retailers", state, area=" Mission ")
        self.assertEqual({s["store_id"] for s in nearby["retailers"]}, {"market", "pantry"})
        self.assertEqual(call("find_nearby_retailers", state, area="unknown")["retailers"], [])
        items = [{"sku": sku, "quantity": 1} for sku in ("tortillas", "tofu", "salsa-roja")]
        with self.assertRaises(ToolError):
            call("quote_cart", state, items=items, budget_cents=1000)
        quote = call("quote_cart", state, store_id="pantry", items=items, budget_cents=1000)
        self.assertEqual(quote["subtotal_cents"], 947)
        self.assertEqual(state, {})
        self.assertEqual(call("replace_cart", state, store_id="pantry", items=items, budget_cents=1000), quote)
        self.assertEqual(call("search_catalog", state, query="tofu")["items"][0]["price_cents"], 249)
        self.assertEqual(call("quote_cart", state, items=items), quote)
        with self.assertRaises(ToolError):
            call("quote_cart", state, items=[{"sku": "lime", "quantity": 1}])

    async def test_research_can_requote_without_changing_the_cart(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = ClaudeRuntime(Settings(data_dir=Path(directory)), TOOLS)
            state = {}
            lock = asyncio.Lock()
            quote = runtime.bind_tool("quote_cart", state, lock, lambda *_: None).handler
            save = runtime.bind_tool("replace_cart", state, lock, lambda *_: None).handler
            await save({"items": [{"sku": "lime", "quantity": 1}], "budget_cents": 500})
            original = json.loads(json.dumps(state))
            for sku, quantity in [("yogurt", 1), ("tofu", 2)]:
                self.assertTrue((await quote({"items": [{"sku": sku, "quantity": quantity}]}))["is_error"])
                self.assertEqual(state, original)
            candidate = {"items": [{"sku": "lime", "quantity": 1}, {"sku": "beans", "quantity": 2}]}
            result = await quote(candidate)
            self.assertEqual(state, original)
            self.assertEqual(json.loads(result["content"][0]["text"])["subtotal_cents"], 367)
            self.assertEqual(result, await save(candidate))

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
    def test_role_memory_obeys_profile_budget_and_symlink_boundaries(self):
        from harness.runtime import procedure_preview
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            alice, bob = root / "alice", root / "bob"
            alice.mkdir()
            bob.mkdir()
            (alice / "procedure-main.md").write_text("private routine")
            (bob / "procedure-main.md").symlink_to(alice / "procedure-main.md")
            self.assertEqual(procedure_preview(alice, "main", 7), "private")
            self.assertEqual(procedure_preview(alice, "main", 0), "")
            self.assertEqual(procedure_preview(bob, "main", 100), "")
            self.assertEqual(procedure_preview(alice, "reviewer", 100), "")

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
        from harness.runtime import delegate_guard, specialist_tool_guard
        from unittest.mock import patch
        async def probe(dir):
            settings = Settings(data_dir=Path(dir))
            registry = {**TOOLS, **ACTIONS, **research_tools()}
            workflow = load_workflows(settings, set(registry))["main"]
            memory = settings.data_dir / "claude/memory/profile"
            memory.mkdir(parents=True)
            (memory / "procedure-main.md").write_text("Main's private handoff routine")
            (memory / "procedure-grocery-research.md").write_text("Researcher's basket routine")
            captured = []
            async def query(prompt, options):
                self.assertEqual(options.agents["reviewer"].tools, [])
                specialist = options.agents["grocery-research"]
                self.assertIn("Main's private handoff routine", options.system_prompt["append"])
                self.assertIn("Researcher's basket routine", specialist.prompt)
                self.assertNotIn("Main's private handoff routine", specialist.prompt)
                self.assertNotIn("Researcher's basket routine", options.agents["reviewer"].prompt)
                self.assertIn("Agent(grocery-research)", options.allowed_tools)
                self.assertIn("Return a concise handoff", specialist.prompt)
                self.assertNotIn("grocery-research", options.skills)
                self.assertEqual(set(specialist.tools), {
                    "mcp__workflow__get_cart", "mcp__workflow__get_order_history",
                    "mcp__workflow__quote_cart",
                    "mcp__workflow__find_nearby_retailers",
                    "mcp__workflow__research_round", "mcp__workflow__read_research", "mcp__workflow__compare_baskets",
                })
                self.assertTrue(options.fork_session)
                self.assertEqual(options.resume, "checkpoint")
                self.assertTrue(options.strict_mcp_config)
                self.assertNotIn("Bash", options.tools)
                yield SystemMessage("compact_boundary", {})
                yield ResultMessage("success", 1, 1, False, 1, "next", result="ok")
            guard = delegate_guard(workflow.subagents)
            deny = await guard({"tool_input":{"subagent_type":"unknown"}}, None, None)
            self.assertEqual(deny["hookSpecificOutput"]["permissionDecision"], "deny")
            arguments = {"subagent_type": "grocery-research", "prompt": "compare beans"}
            decision = await guard({"tool_input": arguments}, None, None)
            self.assertEqual(decision["hookSpecificOutput"]["updatedInput"], {**arguments, "run_in_background": False})
            contextual_guard = delegate_guard(workflow.subagents, "Compare under $10 without saving.")
            detailed = await contextual_guard({"tool_input": arguments}, None, None)
            self.assertIn("Compare under $10 without saving.", detailed["hookSpecificOutput"]["updatedInput"]["prompt"])
            gate = specialist_tool_guard("grocery-research")
            for caller in ({}, {"agent_type": "reviewer"}):
                self.assertEqual((await gate(caller, None, None))["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertEqual(await gate({"agent_type": "grocery-research"}, None, None), {})
            with patch("harness.runtime.query", query):
                await ClaudeRuntime(settings, registry).run(workflow, "test", "checkpoint", {},
                                                          lambda *row: captured.append(row))
            self.assertIn(("context_compacted", None), captured)
        with tempfile.TemporaryDirectory() as temp:
            asyncio.run(probe(temp))
