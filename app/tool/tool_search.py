"""tool_search for on-demand discovery of deferred tools.

The LLM searches the tool library by keyword through tool_search, obtains matching
tool names and descriptions, and then invokes a specific tool.

Difference from resident tools:
- Resident tools: name and description are always visible in the system prompt.
- Deferred tools: omitted from the prompt and must first be discovered through tool_search.
"""

import logging

from langchain_core.tools import tool

from app.tool.registry import TOOL_REGISTRY, register_tool

logger = logging.getLogger("apis")

# Deferred tool names are omitted from the system prompt and require tool_search discovery.
DEFERRED_TOOL_NAMES: set[str] = set()


def register_deferred(*names: str):
    """Mark a tool as deferred."""
    DEFERRED_TOOL_NAMES.update(names)


def get_deferred_tools() -> dict[str, object]:
    """Return all deferred tools as {name: tool_obj}."""
    return {n: TOOL_REGISTRY[n] for n in DEFERRED_TOOL_NAMES if n in TOOL_REGISTRY}


def get_always_on_tools() -> dict[str, object]:
    """Return all resident tools."""
    return {n: t for n, t in TOOL_REGISTRY.items() if n not in DEFERRED_TOOL_NAMES}


@register_tool
@tool
async def tool_search(query: str) -> str:
    """Search available tools by keyword when resident tools are insufficient.

    Return matching tool names and descriptions. After finding a suitable tool,
    invoke it directly by name.

    Args:
        query: Search keywords such as "chart", "SQL", or "terminology".
    """
    if not query:
        return "请提供搜索关键词"

    deferred = get_deferred_tools()
    if not deferred:
        return "（当前无可用延迟工具）"

    query_lower = query.lower()
    matches = []
    for name, t in deferred.items():
        desc = getattr(t, "description", "") or ""
        if query_lower in name.lower() or query_lower in desc.lower():
            matches.append(f"- {name}: {desc.split(chr(10))[0]}")

    if not matches:
        available = ", ".join(deferred.keys())
        return f"未找到匹配 '{query}' 的工具。可用延迟工具: {available}"

    return "\n".join(matches)
