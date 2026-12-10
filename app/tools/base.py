"""Base tool interface and Pydantic-backed schema generation."""
from abc import ABC, abstractmethod
from typing import Any, Dict, Type
from pydantic import BaseModel, ValidationError

from app.security.policy import RiskLevel


class EmptyArgs(BaseModel):
    """Default empty argument schema for parameterless tools."""


class BaseTool(ABC):
    """Abstract base class for all agent tools."""

    name: str
    description: str
    args_schema: Type[BaseModel] = EmptyArgs
    risk_level: RiskLevel = RiskLevel.READ_ONLY

    def to_openai_schema(self) -> Dict[str, Any]:
        """Export tool definition in OpenAI function-calling schema format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.args_schema.model_json_schema(),
            },
        }

    async def invoke(self, raw_args: Dict[str, Any]) -> str:
        """Validate raw arguments against args_schema and execute the tool."""
        if "_raw_invalid_json" in raw_args:
            return (
                f"Error: invalid JSON arguments for tool '{self.name}': "
                f"{raw_args['_raw_invalid_json']}"
            )
        try:
            validated = self.args_schema(**raw_args)
        except ValidationError as exc:
            return f"Error: invalid arguments for tool '{self.name}': {exc}"

        return await self.run(**validated.model_dump())

    @abstractmethod
    async def run(self, **kwargs: Any) -> str:
        """Execute the tool logic with validated keyword arguments."""
        raise NotImplementedError
