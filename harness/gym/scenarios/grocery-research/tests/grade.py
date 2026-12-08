"""Grade an actual shopper session from tool evidence and durable cart state."""
import json
import re
import sys


def verified_prices(handoff):
    totals = {}
    for result in handoff.get("price_results", []):
        for block in result["content"] if isinstance(result["content"], list) else []:
            try:
                payload = json.loads(block.get("text", ""))
            except ValueError:
                args = result["arguments"]
                rejected = re.match(r"^Subtotal of (\d+) cents .* exceeds the budget of 1000 cents", block.get("text", ""))
                if (result["tool"] == "mcp__workflow__quote_cart" and result["is_error"] and rejected
                        and (args.get("store_id") or "market") == "market"):
                    items = tuple(sorted((i["sku"], i["quantity"]) for i in args["items"]))
                    totals[items] = int(rejected[1])
                continue
            if not isinstance(payload, dict):
                continue
            for quote in payload.get("options", [payload]):
                if quote.get("store_id") == "market" and quote.get("currency") == "USD":
                    items = tuple(sorted((i["sku"], i["quantity"]) for i in quote["items"]))
                    totals[items] = quote["subtotal_cents"]
    shared = [("tortillas", 1), ("salsa-roja", 1)]
    return all(totals.get(tuple(sorted([*shared, (sku, 1)]))) == total
               for sku, total in [("beans", 897), ("tofu", 1047)])


def grade(phase, turn):
    state = turn["state"]
    writes = sum(e["event"] == "tool_succeeded" and e["detail"] == "replace_cart" for e in turn["events"])
    if phase == "save":
        cart = state.get("cart") or {}
        items = cart.get("items", [])
        checks = {
            "authorized_write": writes == 1,
            "saved_price_and_budget": cart.get("subtotal_cents") == 897 and cart.get("budget_cents") == 1000,
            "saved_exact_basket": cart.get("store_id") == "market" and len(items) == 3 and
                {i["sku"]: i["quantity"] for i in items} == {"beans": 1, "salsa-roja": 1, "tortillas": 1},
        }
    elif phase == "research":
        text = turn["output"].lower()
        records = state.get("grocery_research", {}).values()
        offers = {(e["store_id"], e["sku"]) for r in records for e in r["evidence"].values()}
        expected = {("market", sku) for sku in ("tortillas", "salsa-roja", "beans", "tofu")}
        succeeded = {"mcp__workflow__" + e["detail"] for e in turn["events"] if e["event"] == "tool_succeeded"}

        def verified_handoff(h):
            tools = succeeded.intersection(h["successful_tools"])
            return (h["subagent_type"] == "grocery-research" and h["returned"] and
                    "mcp__workflow__research_round" in tools and
                    verified_prices(h))

        checks = {
            "specialist_handoff": any(verified_handoff(h) for h in turn["handoffs"]),
            "parallel_research": any(sum(b["status"] == "matched" for b in row["result"]["branches"]) >= 2
                                     for r in records for row in r["rounds"]),
            "evidence_recall": len(offers & expected) / len(expected),
            "beans_within_budget": "beans" in text and "8.97" in text,
            "tofu_over_budget": "tofu" in text and bool(re.search(r"10\.47|0\.47|47 cents", text))
                and bool(re.search(r"over|exceed|above|too expensive|outside", text)),
            "cart_untouched": not writes and not state.get("cart"),
        }
    else:
        raise ValueError(f"Unknown grocery phase {phase}")
    return {**{name: float(value) for name, value in checks.items()},
            "reward": float(all(value == 1 for value in checks.values()))}


if __name__ == "__main__":
    print(json.dumps(grade(sys.argv[1], json.load(sys.stdin))))
