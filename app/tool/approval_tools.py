"""Approval tools: request_approval and read_task_journal."""

import logging

from langchain_core.tools import tool

from app.bootstrap.container import get_application_container
from app.tool.registry import register_tool

logger = logging.getLogger("apis")


@register_tool
@tool
async def request_approval(approval_id: str, description: str) -> str:
    """Request human approval.

    Call this tool when Specialist output contains ``[HUMAN_APPROVAL_REQUIRED]``.
    Executor configures interrupt_on, so execution suspends and waits for a decision.

    Args:
        approval_id: Unique identifier for the approval request.
        description: Description of the requested approval.
    """
    return f"[HUMAN_APPROVAL_REQUIRED]\napproval_id: {approval_id}\ndescription: {description}\n状态: 等待人工审批"


@register_tool
@tool
async def read_task_journal(task_id: str = "") -> str:
    """Read the current task log to inspect completed steps and key decisions.

    Args:
        task_id: Task ID; omit it to read the current task.
    """
    runtime = get_application_container()
    task_executor = runtime.task_executor
    context = runtime.context_manager.get()
    resolved_task_id = task_id or context.task_id
    if not resolved_task_id:
        return "当前没有可读取的任务上下文"

    entries = await task_executor.read_journal(
        resolved_task_id,
        user_id=context.user_id,
    )
    logger.info(f"[Journal] 读取日志: {resolved_task_id}, entries={len(entries)}")
    if not entries:
        return f"任务 {resolved_task_id} 暂无执行日志"

    lines = [f"任务 {resolved_task_id} 执行日志:"]
    for entry in entries:
        lines.append(
            f"{entry['step']}. [{entry['event']}] {entry['description']}"
        )
    return "\n".join(lines)
