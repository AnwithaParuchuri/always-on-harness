"""Bounded parallel catalog reads and a per-conversation record of research evidence."""

import asyncio
import hashlib
import json
from functools import partial
from typing import Annotated

from pydantic import Field

from .example_tools import CatalogInput, search_catalog
from .tooling import Tool, ToolError, ToolInput


ResearchId = Annotated[str, Field(min_length=1, max_length=128, description="A stable identifier for this investigation within the chat.")]


class Branch(CatalogInput):
    objective: str = Field(min_length=1, max_length=240)


class Round(ToolInput):
    research_id: ResearchId
    round_number: int = Field(ge=1, le=8)
    branches: list[Branch] = Field(min_length=1, max_length=4)


class ResearchRead(ToolInput):
    research_id: ResearchId
    evidence_id: str | None = Field(default=None, max_length=240)


async def research_round(state, request, *, record=None):
    records = state.get("grocery_research", {})
    report = records.get(request.research_id, {"rounds": [], "evidence": {}})
    index = request.round_number - 1
    branches = [branch.model_dump() for branch in request.branches]
    if index < len(report["rounds"]):
        previous = report["rounds"][index]
        if previous["plan"] != branches:
            raise ToolError("That round already ran with a different plan. Read the research record first.")
        return previous["result"]
    if index != len(report["rounds"]):
        raise ToolError(f"The next round number is {len(report['rounds']) + 1}.")

    async def lookup(index, branch):
        identity = {"research_id": request.research_id, "round_number": request.round_number,
                    "branch": index, "objective": branch.objective}
        if record:
            record("research_branch_started", json.dumps(identity))
        try:
            observation = await asyncio.to_thread(search_catalog, state, branch)
            status = "matched" if observation["items"] else "empty"
        except ToolError as error:
            observation = {"error": str(error)}
            status = "failed"
        except (OSError, TimeoutError):
            observation = {"error": "Catalog lookup unavailable. Retry this branch in a later round."}
            status = "failed"
        if record:
            record("research_branch_finished", json.dumps({**identity, "status": status}))
        return observation, status

    observations = await asyncio.gather(*(lookup(n, b) for n, b in enumerate(request.branches, 1)))
    outcomes = []
    new_evidence = {}
    for n, (branch, (observation, status)) in enumerate(zip(request.branches, observations), start=1):
        entry = {"branch": n, "status": status, "objective": branch.objective, "query": branch.query,
                 "store_id": observation.get("store_id", branch.store_id), "evidence_ids": []}
        if "error" in observation:
            entry["error"] = observation["error"]
        else:
            for item in observation["items"][:4]:
                version = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:12]
                ref = f"{observation['store_id']}/{item['sku']}@{version}"
                entry["evidence_ids"].append(ref)
                if ref not in report["evidence"]:
                    evidence = {"store_id": observation["store_id"], **item}
                    report["evidence"][ref] = evidence
                    new_evidence[ref] = {"sku": item["sku"], "name": item["name"], "price_cents": item["price_cents"],
                                         "in_stock": item["available_units"] > 0}
        outcomes.append(entry)
    result = {"research_id": request.research_id, "round_number": request.round_number,
              "branches": outcomes, "new_evidence": new_evidence}
    report["rounds"].append({"plan": branches, "result": result})
    state.setdefault("grocery_research", {})[request.research_id] = report
    return result


def read_research(state, request):
    report = state.get("grocery_research", {}).get(request.research_id)
    if report is None:
        raise ToolError("Unknown research ID in this conversation.")
    if request.evidence_id is not None:
        if request.evidence_id not in report["evidence"]:
            raise ToolError("Unknown evidence ID in this research record.")
        return {"evidence_id": request.evidence_id, **report["evidence"][request.evidence_id]}
    return {"research_id": request.research_id, "rounds": [
        {"round_number": row["result"]["round_number"], "branches": row["result"]["branches"]}
        for row in report["rounds"]
    ]}


def research_tools(record=None):
    return {
        "research_round": Tool(
            "Launch 1–4 independent catalog searches in parallel. Supply an objective and query per branch. "
            "Start at round 1 with a fresh research_id. Reuse that ID and increment the round for follow-ups. "
            "Returns branch outcomes, store/SKU evidence IDs and newly observed offers.",
            Round, partial(research_round, record=record),
        ),
        "read_research": Tool(
            "Read a research plan and its branch outcomes from this conversation. Supply evidence_id to expand "
            "a previously retrieved offer with its recorded stock and price.", ResearchRead, read_research,
        ),
    }
