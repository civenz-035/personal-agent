"""Builtin safe AST-based arithmetic calculator tool."""
import ast
import operator
from typing import Callable, Dict, Type
from pydantic import BaseModel, Field

from app.tools.base import BaseTool

_BINARY_OPS: Dict[Type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: Dict[Type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_ast(node: ast.AST) -> float:
    """Safely evaluate an arithmetic AST node without using eval()."""
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        if isinstance(node.value, bool):
            raise ValueError("Boolean values are not allowed in arithmetic")
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large")
        return _BINARY_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast(node.operand))
    raise ValueError(f"Unsupported expression element: {type(node).__name__}")


class CalculatorArgs(BaseModel):
    expression: str = Field(
        ...,
        description="Arithmetic expression to evaluate, e.g. '(12 + 8) * 3 / 4'.",
    )


class CalculatorTool(BaseTool):
    """Evaluate basic arithmetic expressions safely via Python AST."""

    name = "calculator"
    description = (
        "Safely evaluate an arithmetic expression supporting +, -, *, /, //, %, **, "
        "and parentheses."
    )
    args_schema = CalculatorArgs

    async def run(self, expression: str) -> str:
        try:
            tree = ast.parse(expression, mode="eval")
            result = _eval_ast(tree)
            if result.is_integer():
                return str(int(result))
            return str(result)
        except ZeroDivisionError:
            return "Error: division by zero"
        except (SyntaxError, ValueError) as exc:
            return f"Error: invalid arithmetic expression ({exc})"
