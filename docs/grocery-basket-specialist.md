# Grocery basket specialist design

For the implemented catalog research specialist available from main, see the [research specialist spec](../specs/grocery-research-specialist.md). The optimizer described below is a separate proposal.

**Proposal for the existing Claude Agent SDK harness.** Keep one conversational assistant, `main`. Add a named `basket-specialist` subagent for grocery planning, a skill that teaches the specialist the procedure, and a deterministic tool that selects a feasible basket. Main collects the relevant context, owns the cart write, and reports the result returned by the cart service. [Interview prep audit](../specs/interview-prep-audit.md) · [Evaluation guide](agent-evaluation-and-failure-diagnosis.md)

DoorDash's public reorder design infers recurring needs from consumer context and order history, resolves them against current offers, and produces an editable shopping list. The explicit optimizer and the specialist handoff below are proposed design choices for this practice harness. [DoorDash grocery reorder case study](https://careersatdoordash.com/blog/building-ask-doordash-part-6-grocery-reorder-case-study/)

## One request through the system

> Build my usual taco cart under $20. Verde is fine if roja is sold out today.

| Component | Responsibility | Permission |
| --- | --- | --- |
| `main` | Interpret the request, retrieve the relevant preference and cart, decide whether to delegate, and handle questions from the shopper. | Existing workflow tools and scoped user memory. Owns `replace_cart`. |
| `basket-specialist` | Turn the brief into grocery needs and quantities, gather eligible offers, and return a proposal or a focused question. | `search_catalog` and proposed `plan_basket` only. Receives the relevant facts in the brief. |
| `basket-planning` skill | Explain how to interpret a need, use available evidence, handle substitutions, and format the result. | Instructions preloaded into the specialist's context. |
| `plan_basket` | Resolve candidate offer IDs against the authoritative catalog, filter eligibility, and select a feasible combination. | Reads catalog data. Returns computed results and diagnostics. |
| `replace_cart` | Validate and save the draft using current inventory, prices, quantities, and budget. | A cart write called by `main`. The existing fixture tracks item subtotal. |

This is an in-turn SDK delegation. Main needs the child's result before giving its final cart response. A background job is a separate gateway action for work that must survive across turns or wait on an event. The SDK returns the subagent's result to the parent. For live verification, inspect the invocation, child result, return message, and main's final action as in the existing reviewer test. [SDK subagents](https://code.claude.com/docs/en/agent-sdk/subagents) · [Existing live delegation check](../harness/gym/delegation.mjs) · [Gateway job actions](../harness/actions.py)

## Configuration and skill

Add `plan_basket` to `workflows.main.tools` once its handler exists. Keep the existing `grocery-basket` skill as main's entry point for Grocery requests. Add a separate `basket-planning` skill for the specialist. The proposed TOML entry is:

```toml
[workflows.main.subagents.basket-specialist]
description = "Resolve grocery needs and recommend a feasible cart from current offers."
prompt = "Plan a draft from the supplied brief. Use current offers and return a proposal, clarification, or infeasible result. Follow the basket-planning skill."
skills = ["basket-planning"]
tools = ["search_catalog", "plan_basket"]
max_turns = 5
```

The pinned Python SDK supports `AgentDefinition(skills=[...])`. Our wrapper currently passes the name, prompt, tools, and turn limit. Wire the new field through the existing loader and constructor. Validate that skill names resolve to project skill files, preserve the delegated-tool subset check, and verify preload in a live specialist trace. Use the same in-process MCP namespace and runtime as the existing reviewer. [Workflow loader](../harness/config.py) · [Subagent construction](../harness/runtime.py#L217) · [SDK Python reference](https://code.claude.com/docs/en/agent-sdk/python#agentdefinition)

Create `.claude/skills/basket-planning/SKILL.md` with this procedure:

1. Read the brief. Identify required needs, quantities, the budget basis, and any limits on substitution. Carry existing draft lines forward when the requested change leaves them in scope.
2. Resolve planned items against today's catalog. For each need, consider the original SKU, an equivalent product if one can be established, and permitted substitutes. Use source-backed counts, sizes, and prices.
3. Call `plan_basket`. Treat a hard constraint as a limit on the feasible set. Use preference fit to score eligible products.
4. Return the proposal with its lines, price basis, evidence, and substitutions. If a choice requires the user, return the smallest question that unlocks a feasible plan. If the constraints are infeasible, return the blocking reason.

Update `grocery-basket` to delegate when a request has competing substitutions, a tight shared budget, or an ambiguous mapping from recurring needs to products. An exact revision can stay on main's direct tool path. Use direct main-to-optimizer as the latency and quality baseline when deciding whether specialist delegation earns its extra turn. [Current Grocery skill](../.claude/skills/grocery-basket/SKILL.md)

## Brief and return contract

Main assembles the brief from the current request and the minimum relevant evidence. In the taco case, send the existing taco lines, budget of 2,000 cents on item subtotal, standing roja preference, and the permission to use verde for this request if roja is unavailable. Include the current store or catalog scope when available. Data such as past purchases can include a source reference and age. The current session cart and scoped memory directories remain under main's control.

Use three result statuses:

- `proposed` carries item IDs and quantities, subtotal in cents, budget basis, and the reason and evidence for each substitution.
- `needs_clarification` carries a specific question and the constraint it would resolve.
- `infeasible` carries the unmet need or binding constraint.

In the proposed stockout fixture, the specialist returns:

```json
{
  "status": "proposed",
  "budget_basis": "item_subtotal",
  "budget_cents": 2000,
  "subtotal_cents": 1782,
  "items": [
    {"sku": "tortillas", "quantity": 1},
    {"sku": "beans", "quantity": 2},
    {"sku": "tofu", "quantity": 1},
    {"sku": "cabbage", "quantity": 1},
    {"sku": "lime", "quantity": 2},
    {"sku": "salsa-verde", "quantity": 1}
  ],
  "substitutions": [
    {
      "requested": "salsa-roja",
      "chosen": "salsa-verde",
      "reason": "Roja is out of stock and verde is authorized for this request.",
      "evidence": ["catalog:salsa-roja", "request:conditional-verde-authorization"]
    }
  ]
}
```

The specialist's SDK reply is text. Request JSON and treat it as a proposal. Give `plan_basket` a typed MCP argument schema and validate candidate IDs and quantities in code. When applying a proposal, pass main's original constraints to the write path and validate against the tool's inputs and outputs. The existing `replace_cart` validates SKU, stock, quantity, duplicate lines, and budget. Add domain checks for authorized substitutions and required-item coverage if the demo needs them enforced by the tool. If offers change between proposal and write, refresh the affected candidates and rerun, or ask when the authorization no longer covers the best feasible result. [Current tool contracts](../harness/example_tools.py)

## Selection algorithm

Represent each required need as a group of eligible offer-and-quantity candidates. Take one option per required need. Treat stock, budget, consent, and required attributes as constraints. Rank feasible combinations using a declared preference score. Read prices and stock from the catalog inside the tool so model-supplied numbers cannot change the result. If multiple needs can resolve to the same SKU, sum quantities before checking stock.

Start with exhaustive enumeration on the small fixture. It is exact and gives an oracle against which to compare a cheaper heuristic. Use integer cents throughout. For independent groups at a single store, a multiple-choice knapsack dynamic program is a straightforward extension. Shared stock, multi-store fees, and bundle promotions introduce constraints that can justify a mixed-integer model. Keep the item score and feasibility check visible in the trace so you can distinguish a bad preference model from a missed candidate.

## Implementation and Harbor verification

1. **First slice.** Register the specialist and pass its skill through the SDK. Use a seeded grocery request. Verify that the specialist has its two read-only tools, returns a proposal, and that main alone saves the draft.
2. **Add one stateful fixture.** Seed roja as the standing preference on Day 1 with a roja stockout and permission to substitute verde for that day. Restore roja on Day 2 and open a fresh session. Inspect the actual saved cart and the recorded child-to-parent return. Reuse the Harbor adapter and verifier patterns. The recall verifier already traces a reviewer return, and the cart case needs its own mutable catalog fixture and grader. [Harbor adapter](../harness/gym/agent.py) · [Reply correlation](../harness/gym/handoff.py) · [Recall grader](../harness/gym/recall/grade.py)
3. **Compare three versions.** Run current main-only cart building, main calling the optimizer directly, and main delegating to the specialist with the same optimizer. Freeze task seeds, model, read access, and budgets. Measure draft success, missing required items, unauthorized substitutions, price or stock failures, utility regret, extra turns, and wall time. Test no consent, no feasible basket, a changed price after planning, and restoration of the standing preference on Day 2.

For a future checkout integration, add a main-only order tool that revalidates the quote, checks authorization for the concrete basket, and uses a service-side idempotency key. The demo ends with a saved draft and a tool-confirmed subtotal. The best work-trial demo is one verified stockout recovery, one blocked substitution, and the comparison showing which route handled them.
