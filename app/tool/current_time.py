from datetime import datetime

from langchain_core.tools import tool

from app.tool.registry import register_tool


@register_tool
@tool
def get_current_time() -> str:
    """Return the current local system time in ISO 8601 format with a UTC offset."""
    return datetime.now().astimezone().isoformat(timespec="seconds")
