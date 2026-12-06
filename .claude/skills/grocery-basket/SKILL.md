---
name: grocery-basket
description: Build or revise a grocery cart using real catalog IDs, an explicit budget, and shown order history.
---

1. For revisions, read the existing cart first. Preserve constraints the user has not changed.
2. Use current catalog results to pick products. For usual items, look up any relevant saved preference in native memory and consult order history as needed. Treat this request's constraints and current availability as authoritative.
3. Ask a focused question when a missing choice prevents meaningful progress. For a clear request, write the proposed cart using the cart tool. Include a total budget in cents when the user specifies one.
4. If validation rejects a cart, adjust the selection or explain the conflict. Use the tool's returned cart and total when confirming a saved draft. State what the demo subtotal covers.
