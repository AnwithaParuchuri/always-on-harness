from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ToolError(ValueError):
    """A tool error with a message safe to return to the agent."""


@dataclass(frozen=True)
class Tool:
    description: str
    input_type: type[ToolInput]
    handler: Callable[[dict[str, Any], Any], Any]


class Empty(ToolInput):
    pass
