"""Task management tools: task, create_background_task, and get_task_status.

These tools allow the LLM to delegate to Specialists and run background tasks.
"""

import logging

from langchain_core.tools import tool

from app.bootstrap.container import get_application_container
from app.tool.registry import register_tool

logger = logging.getLogger("apis")

@register_tool
@tool
async def create_background_task(goal: str, plan: str = "") -> str:
    """Move a complex task to asynchronous background execution.

    Use for long-running tasks that need multiple Specialists or approval. Return
    the task ID immediately so the user can query progress at any time.

    Args:
        goal: Task goal in one sentence.
        plan: Optional brief execution plan.
    """
    runtime = get_application_container()
    task_executor = runtime.task_executor
    context_manager = runtime.context_manager

    query = goal
    if plan:
        query = f"{goal}\n\n执行计划: {plan}"

    # Submit the background task.
    context = context_manager.get()
    conv = context.session_id or "bg"

    async def _execute(snapshot):
        from app.agent.executor_agent import ExecutorAgent
        executor = ExecutorAgent(
            snapshot,
            plan,
            executor_agent=runtime.executor_agent,
            context_manager=context_manager,
        )
        async for event in executor.run():
            yield event

    task_id = await task_executor.submit(
        conv,
        query,
        _execute,
        user_id=context.user_id,
    )
    return f"任务已创建。任务编号: {task_id}\n目标: {goal}\n状态: 后台执行中，可随时查询进度。"


@register_tool
@tool
async def get_task_status(task_id: str = "") -> str:
    """Query background task status, progress, and results.

    Args:
        task_id: Task ID; omit it to list summaries for all tasks in the current session.
    """
    runtime = get_application_container()
    task_executor = runtime.task_executor
    user_id = runtime.context_manager.get().user_id

    if task_id:
        status = await task_executor.get_status(task_id, user_id=user_id)
        if not status:
            return f"任务 '{task_id}' 不存在"
        return (
            f"任务: {status['taskId']}\n"
            f"状态: {status['status']}\n"
            f"查询: {status['query'][:200]}\n"
            f"结果: {status.get('result', '')[:500] or '(暂无)'}\n"
            f"错误: {status.get('error', '') or '无'}"
        )

    tasks = await task_executor.list_tasks(user_id=user_id)
    if not tasks:
        return "当前无后台任务"
    lines = ["当前任务列表:"]
    for t in tasks[:10]:
        lines.append(f"- {t['taskId']}: [{t['status']}] {t['query'][:60]}")
    return "\n".join(lines)
