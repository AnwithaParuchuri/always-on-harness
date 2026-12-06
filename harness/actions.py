"""Tools stage gateway changes alongside normal turn state for an atomic commit."""
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator

from .tooling import Tool, ToolError, ToolInput


class Schedule(ToolInput):
    due_at: str = Field(description="ISO 8601 time with UTC offset")
    instruction: str = Field(min_length=1, max_length=4000)


class Watch(ToolInput):
    source: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    event_type: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,95}$")
    subject: str = Field(min_length=1, max_length=256)
    field: str | None = Field(default=None, description="Optional top-level field of event.data")
    op: Literal["eq", "gt", "lt"] = "eq"
    value: str | int | float | bool | None = None
    instruction: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def comparable(self):
        if self.op in {"gt", "lt"} and (not self.field or type(self.value) not in {int, float}):
            raise ValueError("Numeric comparisons need a field and numeric value")
        if not self.field and self.value is not None:
            raise ValueError("A comparison value needs a field")
        return self


def stage(state, kind, data):
    action = {"id": str(uuid4()), "kind": kind, **data}
    state.setdefault("_actions", []).append(action)
    return {"id": action["id"], "status": "staged for this conversation"}


def schedule(state, request):
    try:
        due = datetime.fromisoformat(request.due_at.replace("Z", "+00:00"))
        if due.tzinfo is None or due <= datetime.now(timezone.utc):
            raise ValueError
    except ValueError:
        raise ToolError("Use a future date-time with an explicit timezone") from None
    return stage(state, "timer", {"due_at": due.isoformat(), "instruction": request.instruction})


def watch(state, request):
    if request.source not in state.get("_sources", []):
        raise ToolError("Select a configured event source: " + ", ".join(state.get("_sources", [])))
    return stage(state, "watch", request.model_dump())


TOOLS = {
    "schedule_job": Tool("Run an instruction once at a future instant in this conversation.", Schedule, schedule),
    "watch_event": Tool("Notify this conversation on the first matching future observation.", Watch, watch),
}


class Subgoal(ToolInput):
    instruction: str = Field(min_length=1, max_length=4000)
    wait_seconds: int = Field(default=0, ge=0, le=31536000)


class Plan(ToolInput):
    title: str = Field(min_length=1, max_length=160)
    subgoals: list[Subgoal] = Field(min_length=1, max_length=40)


class JobQuery(ToolInput):
    job_id: str | None = None


class Cancel(ToolInput):
    job_id: str


class Procedure(ToolInput):
    name: str = Field(min_length=1, max_length=120)
    instructions: str = Field(min_length=1, max_length=4000)
    learned_from: str = Field(min_length=1, max_length=2000)


def job_status(state, request):
    jobs = state.get("_jobs", [])
    if request.job_id:
        for job in jobs:
            if request.job_id == job["id"]:
                return job
        raise ToolError("Unknown job in this conversation")
    return [{"id": j["id"], "kind": j["kind"], "status": j["status"],
             "completed_steps": j["step"]} for j in jobs]


def cancel_job(state, request):
    job = job_status(state, JobQuery(job_id=request.job_id))
    if job["status"] not in {"waiting", "queued", "running"}:
        raise ToolError("This job is already finished")
    return stage(state, "cancel", {"target": job["id"]})


TOOLS.update({
    "launch_job": Tool("Create and launch a durable background job. Define its ordered subgoals. Each receives prior outputs; optional waits begin after the previous subgoal commits.", Plan,
                       lambda state, req: stage(state, "job", req.model_dump())),
    "get_job": Tool("List this chat's jobs, or retrieve a job's plan, progress and all outputs by ID.", JobQuery, job_status),
    "cancel_job": Tool("Cancel the remaining work for a job or watch.", Cancel, cancel_job),
    "propose_procedure": Tool("Save a candidate repeatable procedure for this user to review against evidence and approve for future conversations.", Procedure,
                              lambda state, req: stage(state, "procedure", req.model_dump())),
})
