"""Domain-independent graph operations and adapter-backed episode primitives."""

from .evals import Eval, EvalSuite
from .graph import OPERATORS, Graph, QueryError
from .mcp import MCPAdapter
from .react import Job, ReAct, qwen
from .runtime import Kernel, diff

PRIMITIVES = {
    **OPERATORS,
    "state": ("observe", "diff", "invalidate"),
    "actions": ("applicable", "execute", "verify"),
    "adapter": ("mcp",),
    "operators": ("react", "evaluate"),
}

__all__ = [
    "Graph",
    "Kernel",
    "MCPAdapter",
    "PRIMITIVES",
    "QueryError",
    "diff",
    "Eval",
    "EvalSuite",
    "Job",
    "ReAct",
    "qwen",
]
