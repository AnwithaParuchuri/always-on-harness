# Grocery research specialist

## Purpose

A shopper can ask the main assistant to research a grocery basket under constraints, compare options, and continue refining it across turns. The existing Claude Agent SDK session owns the conversation. Main delegates research through its native Agent tool to a named specialist called `grocery-research`.

## Request and handoff

```text
Shopper → main ── interactive ──────────────┐
            └── durable job → current step ─┤
                                           ▼
                                   grocery-research
                               plan independent questions
                                           │
                       ┌───────────────────┼──────────────────┐
                       ▼                   ▼                  ▼
                    search A            search B           search C
                       └───────────────────┼──────────────────┘
                                           ▼
                              join evidence by store/SKU
                                           │
                   unresolved need → expand evidence or run another round
                                           │
                                  quote complete options
                                           ▼
                                main → reply or authorized edit
```

1. Main gathers the request, relevant remembered preferences, hard constraints, and edits from this conversation. It passes a self-contained brief to the specialist. The specialist can read the current cart and fixture order history. A past purchase is a preference signal, never a dietary rule.
2. The specialist breaks the request into shopping needs, searches the catalog, and inspects the matches. It changes its next query when a need is uncovered, an option is out of stock, or an alternative could resolve a constraint. It keeps distinct SKUs and tracks evidence for each selected line.
3. The specialist quotes the complete candidate cart, including retained lines when editing an existing cart. It can revise quantities or search for alternatives after a rejected quote. It stops when the constraints are supported, the available evidence is exhausted, or a clarification would change feasibility.
4. The specialist returns its outcome, proposed lines, verified subtotal, evidence, assumptions, and any unresolved need to main. Main presents the result to the shopper. Only main can apply a requested edit, using the cart tool which checks stock and cost again.

The handoff includes the original turn alongside the assigned branch so a summary cannot drop the budget or the quantity. `compare_baskets` takes common lines once and adds each alternative to them. It returns complete basket subtotals, feasibility, and any overage in cents. This prevents the model from having to reconstruct a shared base price across several tool responses.

An SDK stop hook checks for a successful pricing tool before the child hands back. If the check fails, the child gets one bounded opportunity to retry with corrected catalog IDs or explain the unresolved need. Each child has its own completion check.

Feasible comparison results carry a quote ID. The conversation stores the store, label, exact SKUs, quantities, budget, and quoted subtotal. When the shopper selects a prior option, main reads the quoted options from the cart tool and saves the selected ID. The write tool resolves the ID in this conversation and rechecks the complete basket against current stock, prices and budget.

The quoted budget is an upper bound when accepting a proposal. The write tool enforces it if a chat sends the equivalent first draft as inline item lines, too. A shopper can tighten the limit, request a new quote at a different budget, or explicitly revise an existing draft.

## Tool and state boundaries

The same `ClaudeRuntime.run` registers the child as an SDK `AgentDefinition`. The runtime loads the configured project skill into that definition's prompt. A foreground delegation hook makes main wait for the returned report. The captured local SDK transcript showed the programmatic skill-name setting alone could leave out the procedure body.

The workflow config declares the specialist, its preloaded research skill, its turn budget, and its catalog and research MCP tools. The SDK runtime supplies the same session-scoped tool server to both agents. The specialist has no cart write, memory write, scheduling, shell, or recursive delegation tool. Main supplies relevant conversation context explicitly. The handoff is local to one delegation. Main retains responsibility for the user-facing answer and later turns.

In the main workflow, new research rounds, retailer discovery, catalog search and quoting are reserved for the specialist. An SDK pre-tool hook checks the calling agent and directs main to delegate if it attempts those lookups itself. Main can still read the current draft and apply an authorized edit directly.

The provider has two fixture retailers with separate inventory and prices. `find_nearby_retailers` resolves a named practice delivery area to serviceable retailers using a fixture table. The specialist searches and quotes each retailer separately and returns the store ID with each basket. An unlocalized request uses the current cart's store or the default practice market. A request that depends on local coverage requires a supported area. There are no real addresses, delivery estimates, ingredient labels, or live merchant guarantees. Prices are integer cents and a quote covers the merchandise subtotal. A live retail integration can replace these tools while keeping the delegation contract.

## Acceptance

### Parallel research and long jobs

Main can delegate a whole question for an interactive turn or launch an ordinary durable job with ordered research and synthesis milestones. Inside a milestone, the specialist decides which questions are independent, gives each branch an objective, store and query, and sends a research round. Up to four catalog searches run concurrently within one MCP call. The join returns ranked evidence references per branch, compact details for new offers, and a status for empty or failed lookups. A later round can target uncovered needs. The specialist can inspect the research record, expand an offer, and quote complete options. Only a shopper-authorized draft edit changes the cart.

The research ID scopes the evidence to the conversation. A round number protects against conflicting retries. The existing gateway commits the research record with the completed turn or job step. If a process dies mid-step, the gateway can replay that step's read-only searches from its previous checkpoint. For persistently running research, main should request milestone-sized work so the gateway has intermediate checkpoints. The gateway executes job milestones sequentially. The concurrency inside a round is retrieval I/O. Main may also send separate briefs to native SDK specialists for independent reasoning, subject to provider capacity.

### Research basis and evaluation

CORE studies a single agent that can issue multiple subqueries, inspect evidence in more detail and decide when to stop. It combines dense passage retrieval with a ColBERT reranker, snippet expansion, and cross-search deduplication. Its Table 2 gives a controlled BrowseComp-Plus ablation with Tongyi-DeepResearch-30B-A3B. Coarse retrieval scored 62.61% accuracy, adding fine retrieval scored 70.84%, and the full harness reached 80.12%. These are closed-corpus QA scores. Our practice catalog uses lexical retrieval, store-scoped offer references and deterministic pricing. [CORE paper, methodology and Tables 1–2](https://arxiv.org/html/2611.07859v1)

The orchestration comparison is Anthropic's lead researcher assigning distinct questions to parallel agent workers and synthesizing their outputs. In a grocery session, use extra model workers when the branches need independent judgment. For several independent catalog lookups a single specialist can issue one concurrent batch. [Anthropic multi-agent research system](https://www.anthropic.com/research/multi-agent-research-system)

For an interview experiment, hold the model, catalog seed, shopping request and budget fixed. Compare single-query retrieval, parallel planned retrieval, then retrieval with evidence reuse and targeted follow-ups. Measure feasible-basket accuracy, recall of required store/SKU evidence, unsupported claims, duplicate results, tool calls, tokens and wall time. Score cart writes separately. These comparisons are an experiment design. The included tests cover mechanisms and a practice episode.

### Checks

- A research or comparison request reaches the named SDK specialist through main. A research-only request leaves the cart intact.
- A specialist can search repeatedly and quote an alternative after an unavailable or over-budget candidate. A quote uses the same validation as a cart update and leaves state intact on success and failure.
- A follow-up can preserve shopper edits using the current cart. Main can commit an explicitly requested change through the existing write tool.
- A shopper can reproduce the flow from the repository and distinguish a fixture quote from a live merchant price.

## Interview exercise

For a localized task, ask “In Mission, can I make tofu tacos under $10? I need tortillas and roasted tomato salsa.” After retailer discovery, the specialist can launch this first round.

```json
{
  "research_id": "mission-dinner",
  "round_number": 1,
  "branches": [
    {"objective": "Price the tofu at Practice Market", "store_id": "market", "query": "firm tofu"},
    {"objective": "Price the tofu at Neighborhood Pantry", "store_id": "pantry", "query": "firm tofu"}
  ]
}
```

Both branches produce evidence. The prices are 299 and 249 cents respectively. That first round leaves a real gap. The cheapest protein does not establish the cheapest complete basket. Research the missing tortillas and salsa at each store, then quote each complete basket. Practice Market totals 1,047 cents and Neighborhood Pantry totals 947 cents. The shopper can now pick an option based on a verified basket price.

Start the chat with `./practice`. Ask main to compare a bean taco basket with a tofu taco basket under $10 at the default store. Specify one pack of corn tortillas, one jar of roasted tomato salsa, and one unit of the chosen protein. A complete bean basket costs $8.97. The tofu basket costs $10.47. Ask what changes if you shop in Mission. Neighborhood Pantry serves that area and can supply the tofu basket for $9.47. Follow up by asking main to save one specific option to the draft cart.

Run `npm run test:live -- --grocery-only` with a configured model for an isolated two-turn gateway evaluation. The check looks for a child transcript containing catalog search and quote calls, its result returning to main, correct amounts, and a draft write only after the follow-up. The offline fixture and permission tests run with `uv run --locked python -m unittest discover -s tests`.

The grocery evaluation report includes the fraction of four labeled store/SKU offers present in the research record, plus the first turn's round count, branch count, tool calls, SDK duration and token usage. A model can retrieve all four offers and still assemble the wrong basket. The answer and cart checks expose that failure separately.

The [Harbor practice episode](../harness/gym/README.md#grocery-specialist-on-local-qwen) runs the same two messages in Docker against the same main SDK entry point. The gym persists the session checkpoint and application state between shopper messages, then grades the actual child hand-back and authorized write.

### Model results

On December 6, 2026, a two-turn Harbor run with the local `qwen-local` endpoint scored 1.0 on both steps. The SDK trace recorded main calling `grocery-research`. The child ran the research round, compared the complete options, and returned its answer. The verifier found all four labeled offers and both price receipts ($8.97 and $10.47). The first turn left the draft untouched. The follow-up saved exactly one unit each of tortillas, roasted tomato salsa, and black beans with a 1,000-cent cap. SDK durations were 190 seconds for research and 79 seconds for the save on the development Mac. This measures one fixture episode.

In a later local Qwen run the specialist returned both verified quotes, but main told the shopper it was still waiting. The grader scored the research step 0.0 and stopped the episode. With GPT-6.2 Sol at high reasoning effort, the same fixture and grader scored both steps 1.0. The specialist ran four parallel searches, quoted the baskets, and used the $0.47 budget gap to plan three follow-up searches for cheaper items. Main conveyed the result and saved the exact draft after authorization. These runs measure one fixture and show that final handoff reliability depends on the model.
