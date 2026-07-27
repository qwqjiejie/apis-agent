import json
from enum import StrEnum


class StreamEventType(StrEnum):
    # Agent lifecycle
    AGENT_START = "agent_start"
    COMPLETE = "complete"
    PAUSED = "paused"

    # Output
    THINKING = "thinking"
    TEXT = "text"
    STAGE_OUTPUT = "stage_output"

    # Tools
    TOOL_START = "tool_start"
    TOOL_END = "tool_end"

    # Task list
    TODO_PROGRESS = "todo_progress"

    # References and recommendations
    REFERENCE = "reference"
    RECOMMEND = "recommend"

    # Errors and status
    ERROR = "error"
    STATUS = "status"
    TASK_STATUS = "task_status"

    # Deep-research stages
    PHASE_START = "phase_start"
    PHASE_END = "phase_end"
    TASK_START = "task_start"
    TASK_END = "task_end"
    PLAN = "plan"
    CRITIQUE = "critique"

    # Files and shell
    FILE_READY = "file_ready"
    CONFIRM_SHELL = "confirm_shell"


class AgentStopped(Exception):
    pass


def make_event(event_type: str, **kwargs) -> dict:
    payload = {"type": event_type}
    payload.update(kwargs)
    return {"event": "message", "data": json.dumps(payload, ensure_ascii=False)}


def make_sse(text: str) -> dict:
    return {"event": "message", "data": text}


def extract_text_content(content) -> str:
    """Extract displayable text from LangChain string or content-block payloads."""
    if isinstance(content, str):
        return content
    if not isinstance(content, (list, tuple)):
        return ""

    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
            continue
        if not isinstance(block, dict):
            continue
        block_type = block.get("type", "")
        if block_type not in ("", "text", "output_text"):
            continue
        text = block.get("text", block.get("content", ""))
        if isinstance(text, str):
            parts.append(text)
    return "".join(parts)
