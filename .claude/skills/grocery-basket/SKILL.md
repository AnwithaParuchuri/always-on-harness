---
name: grocery-basket
description: Build or revise a grocery cart using real catalog IDs, an explicit budget, and shown order history.
---

1. When grocery-research is available, delegate basket research, comparisons and substitutions first. Call the native Task or Agent tool with subagent_type grocery-research. Put the question and relevant constraints in its prompt. The specialist handles catalog searches. Wait for its report and present the proposal.
2. For revisions, read the existing cart and preserve the shopper's edits. Use order history or a saved preference when the shopper asks for a usual item. For exact edits or a workflow without the specialist, use the available cart and catalog tools directly.
3. Save a draft only when the shopper requests a cart change. For a previously quoted choice, call mcp__workflow__get_cart, match the selected label in quoted_options, and pass its quote_id to mcp__workflow__replace_cart. For a new edit use the selected lines, store and applicable budget in cents.
4. If validation rejects a cart, adjust the selection or explain the conflict. Use the tool's returned cart and total when confirming a saved draft. State what the demo subtotal covers.
