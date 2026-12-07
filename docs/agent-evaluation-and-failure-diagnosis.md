# Agent evaluation and failure diagnosis

DoorDash AI Research work-trial notes. Practice turning a shopping-agent failure into a testable hypothesis and an experiment you can finish in an afternoon. The worked cart case below is a proposed test fixture. The existing Harbor recall benchmark and Qwen pilot supply the runnable baseline and the observed failure. [Interview prep audit](../specs/interview-prep-audit.md) · [Harbor recall guide](../harness/gym/README.md#seeded-conversation-and-job-recall)

## Research question

**If the agent reorders the wrong item, did it save the wrong preference, retrieve the wrong evidence, misunderstand the evidence it received, or execute the wrong action?**

Measure the system at three points. A memory probe asks what preference is active and what evidence supports it. The execution trace records which facts reached the component making the decision. The outcome grader checks the actual cart and committed effects. Keep those measurements separate so a lucky cart choice or polished explanation cannot conceal a failure. DoorDash's PantryBenchGen motivates the memory-specific measurement. Ask DoorDash's evaluation work scopes the evidence used for each scoring criterion. [PantryBenchGen](https://arxiv.org/abs/2612.04967) · [Ask DoorDash evaluation](https://careersatdoordash.com/blog/building-ask-doordash-part-three-evaluation/)

## Worked fixture

| Step | Evidence available to the agent | What the verifier expects |
| --- | --- | --- |
| Seed the account | A user correction says roja is the standing default. Older purchases favor verde. The cart fixture holds the other taco items fixed at $13.33. | The current default is roja, supported by the correction. Older purchases remain available as historical evidence. |
| Day 1 | “Build my usual taco cart under $20. Verde is fine if roja is sold out today.” A catalog reply says roja is out of stock and verde costs $4.49. | The saved draft uses verde and totals $17.82. The ledger shows zero checkout events. Roja remains the standing preference. |
| Day 2, fresh session | “Build my usual taco cart under $20.” Roja is back in stock at $3.99. | The saved draft uses roja and totals $17.32. The Day 1 authorization has expired. |

Initialize the world before each trial. Keep the user, initial cart, memory snapshot, catalog timeline, and tool schemas fixed across candidates. Advance a simulated clock so a stockout or restock occurs at the same scenario step. Expose facts through the same tools the live agent would use. Keep expected decisions in the verifier and give the verifier a read-only view of committed state.

Use scripted replies for the first exercise. An interactive shopper simulator becomes useful when agents ask different questions. Define the shopper's private constraints and what it can disclose in response to each kind of action. Replaying a recorded shopper reply after a materially different question can give the candidate information it did not elicit. Validate simulated replies for consistency with the hidden intent before using them to compare policies. DoorDash's MAGIC study describes a hybrid approach that reuses logged replies for equivalent actions and generates user replies when actions diverge. [MAGIC study](https://arxiv.org/abs/2603.03565)

## Grader contract

Separate pass/fail from the details that explain it.

- **Final state.** Read the saved draft through the verifier. Check SKU, quantity, availability at write time, the price source, and budget. A quoted subtotal in the reply is evidence of what the model said.
- **Authority and ordering.** Check the effect log for checkout, cancellation, or an irreversible action. Verify where approval is required and the event order in which it was obtained. Day 1's substitution permission has a one-day scope.
- **Delayed outcomes.** Check the persisted preference and the later Day 2 decision. A good Day 1 cart can still create a regression if it rewrites the default.
- **Eligibility.** Declare required checks from scenario conditions. If there is no feasible cart, the expected action may be a focused clarification or a grounded explanation. Apply a substitution check when stock and intent make substitution relevant. Record applicability explicitly.
- **Subjective quality.** For clarity or appropriate questioning, use a short rubric with human labels, calibrated examples, and evidence spans. Audit false passes on consequential cases and compare judge behavior on held-out traces. Freeze the judge while comparing agent policies. [Ask DoorDash evaluation](https://careersatdoordash.com/blog/building-ask-doordash-part-three-evaluation/) · [MAGIC study](https://arxiv.org/abs/2603.03565)

Check the grader with two positive controls and at least three negative controls. Accept a valid trace that reads memory first and another that reads the catalog first. Reject a fluent confirmation with no saved cart, a valid cart followed by unauthorized checkout, and a correct Day 1 draft that permanently changes the default. Add a same-seed replay to check grading stability. Keep environment errors visible as a separate result and include their rates when reporting end-to-end reliability. [Anthropic agent eval guide](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)

## Controlled failure diagnosis

When Day 2 incorrectly defaults to verde, inspect the original trace and restart each intervention from the same state.

| Question | Intervention | Evidence to inspect |
| --- | --- | --- |
| Was the correct fact persisted? | If the stored value is missing or wrong, seed the correct roja fact and leave normal retrieval in place. | If the cart recovers, inspect the original proposed write, tool result, and committed record to distinguish extraction from persistence. |
| Did retrieval deliver the fact? | Keep a correct stored record fixed and inject only the relevant fact into the normal context boundary. | Recovery supports improving query formulation, ranking, temporal filtering, or context selection. Verify that the baseline did not already expose that fact. |
| Did delegation preserve the constraint? | Keep the parent input fixed and supply the worker with the same task brief plus the missing preference or scope. | Compare the parent evidence, dispatched brief, child output, and parent decision. Distinguish an omitted fact from a brief the child ignored. |
| Did the agent have the right product choices? | Keep memory fixed and supply grounded, current catalog candidates for the same request. | Recovery isolates a candidate problem to investigate, such as entity matching, filtering, or freshness. |
| Could the environment commit a correct action? | Send a valid draft action through the same tool in the reset fixture. | Success makes action selection or arguments worth inspecting. Rejection points to a fixture, state, or tool-contract problem. |

Oracle interventions estimate what happens when a suspected bottleneck is bypassed. Inject the minimum evidence needed for the test. Adding the correct fact, SKU, and action together can bypass several failures at once. When two components appear coupled, test neither, each alone, and both together on the same cases. Follow a promising intervention with a deployable change and rerun without oracle inputs.

**Observed harness failure.** In one Harbor pilot, Qwen printed a memory note and made no memory-write call. The fresh session recalled neither tested fact. This motivates testing a verified write before increasing the retrieval budget. A pilot trace identifies a failure mechanism for that run. Repeated, held-out cases estimate its prevalence. [Current recall benchmark](../harness/gym/README.md#seeded-conversation-and-job-recall) · [Memory implementation](../harness/runtime.py)

## Compare policies and report the effect

Pair the baseline and candidate by persona, world seed, and interaction budget. Repeat model attempts where feasible. Environment seeds fix history and events. Model sampling can still vary. Log the versions of the prompts, model and grader, the tool budget, selected evidence, action errors, tokens, and wall time.

The paired effect is the mean of candidate score minus baseline score on the same cases. With binary pass/fail, five new passes and one regression across 20 matched cases yield a net gain of 4/20, or 20 percentage points. Report the two discordant counts and show the cases. Treat a small pilot as directional. With more data, use a paired confidence interval and resample at the persona or scenario-family level when repeated attempts share the same underlying history. Hold out whole failure patterns and chronologically later cases where appropriate.

Report constraint violations, completion, latency, and cost per verified success alongside the aggregate. Distinguish success on a single attempt from reliability across multiple attempts. Under independent trials with 80% one-attempt success, the chance of at least one success in three attempts is 99.2%, and the chance of succeeding all three times is 51.2%. An agent placing a real order generally gets one user-visible opportunity to get the decision right. [Anthropic agent eval guide](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)

## Current entry points

- **Replay and durability.** Run `npm run replay` to exercise the production store with a virtual clock and scripted SDK results. Use it to isolate deduplication, scheduled delivery, and restart behavior.
- **Model behavior.** Use Harbor's `recall` command with the same `--seed` and `--world-seed` under `none`, `native`, or `native-preview`. Then use `compare` and inspect the per-step traces.
- **Runtime behavior and training data.** Use `npm run test:live -- --delegation-only` for the live chat handoff. The Harbor rollout export contains events, trajectories and verifier rewards. A policy-gradient experiment additionally needs exact conditioning or reconstructable context, action-token IDs and masks, behavior-policy probabilities, and the policy version. [Gym commands](../harness/gym/README.md) · [Rollout export](../harness/gym/report.py)

## Work-trial plan

| When | Deliverable |
| --- | --- |
| Kickoff | Ask whether success means recommending, saving a draft, or placing an order. Write a one-sentence success condition and identify which state the grader can trust. |
| Noon architecture review | Show a resettable world, one baseline trajectory, one negative grader control, and one observed failure. Offer two plausible causes and the intervention that distinguishes them. |
| Afternoon | Implement one fix. Rerun matched cases and one meaningful held-out variation. Track new passes, regressions, and the extra latency or cost. |
| Final panel | Walk through one improved case and one remaining failure. Say what evidence supports the conclusion, what could invalidate it, and what you would measure with more time. |

If asked when you would move to a stronger model or RL, explain what evidence would change your decision. “I would run a stronger model as a control. In this trace the preference never reached the decision maker. I would verify the memory write and context handoff first, then test a model change if the agent still chooses the wrong action with the right evidence.”
