import json
import runpy
import unittest
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from harness.example_tools import BasketComparison, CartInput, compare_baskets, quote_cart, search_catalog
from harness.grocery_research import ResearchRead, Round, read_research, research_round
from harness.tooling import ToolError


class ResearchTests(unittest.IsolatedAsyncioTestCase):
    def test_gym_requires_both_real_full_basket_prices(self):
        verifier = Path(__file__).resolve().parents[1] / "harness/gym/scenarios/grocery-research/tests/grade.py"
        check_prices = runpy.run_path(str(verifier))["verified_prices"]
        receipt = {"tool": "mcp__workflow__compare_baskets", "arguments": {}, "is_error": False}
        report = {"price_results": [receipt]}
        receipt["content"] = [{"type": "text", "text": json.dumps({"options": [{"error": "Duplicate SKU"}]})}]
        self.assertFalse(check_prices(report))
        priced = compare_baskets({}, BasketComparison(
            common_items=[{"sku": sku, "quantity": 1} for sku in ("tortillas", "salsa-roja")],
            alternatives=[{"label": sku, "items": [{"sku": sku, "quantity": 1}]} for sku in ("beans", "tofu")],
            budget_cents=1000,
        ))
        receipt["content"] = [{"type": "text", "text": json.dumps(priced)}]
        self.assertTrue(check_prices(report))

    async def test_parallel_round_resume_retry_and_expand(self):
        state = {}
        lookup = {"objective": "find a protein", "query": "tofu", "store_id": "market"}
        first = Round(research_id="dinner", round_number=1, branches=[
            lookup, {**lookup, "store_id": "pantry"},
        ])
        rendezvous = Barrier(2, timeout=3)

        def overlapping_search(state, branch):
            rendezvous.wait()
            return search_catalog(state, branch)

        with patch("harness.grocery_research.search_catalog", overlapping_search):
            events = []
            result = await research_round(state, first, record=lambda kind, detail: events.append((kind, detail)))
        self.assertEqual([kind for kind, _ in events], ["research_branch_started"] * 2 + ["research_branch_finished"] * 2)
        self.assertEqual([b["status"] for b in result["branches"]], ["matched", "matched"])
        self.assertEqual({item["price_cents"] for item in result["new_evidence"].values()}, {249, 299})
        state = json.loads(json.dumps(state))  # New job step after a gateway checkpoint.
        with patch("harness.grocery_research.search_catalog", side_effect=AssertionError("duplicate search")):
            self.assertEqual(await research_round(state, first), result)
        ref = result["branches"][1]["evidence_ids"][0]
        self.assertNotIn("available_units", result["new_evidence"][ref])
        second = Round(research_id="dinner", round_number=2, branches=[
            {**lookup, "store_id": "pantry"}, {**lookup, "query": "nonexistent"},
            {**lookup, "store_id": "unknown"},
        ])
        followup = await research_round(state, second)
        self.assertEqual([b["status"] for b in followup["branches"]], ["matched", "empty", "failed"])
        self.assertEqual(followup["new_evidence"], {})
        self.assertEqual(followup["branches"][0]["evidence_ids"], [ref])
        expanded = read_research(state, ResearchRead(research_id="dinner", evidence_id=ref))
        self.assertEqual((expanded["price_cents"], expanded["available_units"]), (249, 4))
        line = {"sku": ref, "quantity": 1}
        self.assertEqual(quote_cart(state, CartInput(store_id="pantry", items=[line]))["subtotal_cents"], 249)
        with self.assertRaises(ToolError):
            quote_cart(state, CartInput(store_id="market", items=[line]))
        with self.assertRaises(ToolError):
            quote_cart(state, CartInput(store_id="pantry", items=[line, {"sku": "tofu", "quantity": 1}]))
        self.assertEqual(len(read_research(state, ResearchRead(research_id="dinner"))["rounds"]), 2)
        with self.assertRaises(ToolError):
            await research_round(state, Round(research_id="dinner", round_number=1, branches=[lookup]))
        with self.assertRaises(ToolError):
            await research_round(state, Round(research_id="dinner", round_number=4, branches=[lookup]))
        with self.assertRaises(ToolError):
            read_research({}, ResearchRead(research_id="dinner"))
        self.assertNotIn("cart", state)
