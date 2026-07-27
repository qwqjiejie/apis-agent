"""Unified agent factory based on deepagents.create_deep_agent and SubAgent.

Triage and Executor use the same factory with different parameters.

Built-in deepagents middleware stack:
  TodoList -> Filesystem -> SubAgent -> Summarization -> PatchToolCalls
  -> HumanInTheLoop (enabled when interrupt_on is configured)

SubAgents are declared through AGENT.md files and spawned natively by the LLM via
the built-in ``task`` tool.
"""

from __future__ import annotations

import logging

from deepagents import create_deep_agent, SubAgent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolCallLimitMiddleware,
    ToolRetryMiddleware,
)

from app.common.llm import _create_raw_llm
from app.config.settings import get_settings
from app.gateway.middleware import GatewayModelWrapper
from app.gateway.types import ModelRole
from app.harness.subagent_discovery import discover_specialists
from app.tool import TOOL_REGISTRY

logger = logging.getLogger("apis")


def _build_llm(gateway=None):
    """Build the LLM, preferring the model gateway when available."""

    if gateway is not None:
        chain = gateway.get_model_chain()
        if chain:
            logger.info(f"[AgentFactory] 网关模型: {chain[0][0]}")
            return GatewayModelWrapper(gateway, ModelRole.CHAT)

    llm = _create_raw_llm()
    model_name = get_settings().llm_model
    if gateway is not None:
        import asyncio
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(gateway.register(model_name, llm, is_primary=True))
        except RuntimeError:
            pass
    logger.info(f"[AgentFactory] 原始 LLM: {model_name}")
    return llm


def _build_subagents_from_specialists() -> list[SubAgent]:
    """Scan AGENT.md files under app/subagents/ and build the SubAgent list.

    Each SubAgent has an independent system_prompt and allowed_tools list.
    The LLM spawns SubAgents natively through deepagents' built-in ``task`` tool.
    """



    specialists = discover_specialists()
    subagents: list[SubAgent] = []

    for spec in specialists:
        name = spec["name"]
        allowed_names = spec.get("allowed_tools", [])
        # Resolve tool objects from TOOL_REGISTRY by name.
        tools = [TOOL_REGISTRY[n] for n in allowed_names if n in TOOL_REGISTRY]

        sub: SubAgent = {
            "name": name,
            "description": spec.get("description", f"Specialist: {name}"),
            "system_prompt": spec.get("system_prompt", ""),
            "tools": tools,
        }
        subagents.append(sub)
        logger.info(f"[AgentFactory] SubAgent: {name} (tools={[t.name if hasattr(t, 'name') else str(t) for t in tools]})")

    return subagents


def _build_external_tools() -> list:
    """Build the list of tools not already provided by deepagents.

    Exclude filesystem tools and grep that duplicate built-in deepagents tools.
    """


    # deepagents already provides: ls, read_file, write_file, edit_file, glob, grep, execute
    _builtin = {"write_file", "edit_file", "glob_files", "grep_tool", "bash_tool"}

    tools = []
    for name, t in TOOL_REGISTRY.items():
        if name not in _builtin:
            tools.append(t)
    return tools


def _build_middleware(*, model_run_limit: int = 15, tool_run_limit: int = 50,
                      tool_thread_limit: int = 50) -> list:
    """Build the domain-specific middleware stack.

    Pass middleware to deepagents create_deep_agent so the following capabilities
    take effect in the Agent pipeline (they were previously unreachable because
    self.agent did not receive middleware):

    - ModelCallLimitMiddleware: caps model calls per request/session to prevent loops
    - ModelRetryMiddleware: quickly retries failed model calls with exponential backoff
    - ToolCallLimitMiddleware: limits tool calls globally and per tool
    - ToolRetryMiddleware: retries failed tool calls with exponential backoff

    Args:
        model_run_limit: Per-request model-call limit (tighter for Triage, looser for Executor).
        tool_run_limit: Per-request call limit for each tool.
        tool_thread_limit: Per-session call limit for each tool.
    """
    return [
        ModelCallLimitMiddleware(run_limit=model_run_limit, exit_behavior="end"),
        ModelRetryMiddleware(max_retries=1, backoff_factor=1.0, initial_delay=0.5),
        ToolCallLimitMiddleware(thread_limit=tool_thread_limit, run_limit=tool_run_limit),
        ToolRetryMiddleware(max_retries=3, backoff_factor=2.0, initial_delay=1.0),
    ]


async def create_triage_agent(
    system_prompt: str,
    gateway=None,
    subagents: list[SubAgent] | None = None,
    checkpointer=None,
    store=None,
    extra_tools: list | None = None,
    middleware: list | None = None,
):
    """Create the Triage DeepAgent, the unified routing entrypoint.

    Triage owns additional tools for search and task management. The LLM routes:
    simple requests -> invoke a tool directly or spawn a Specialist
    complex requests -> create_background_task for background execution
    """
    model = _build_llm(gateway)
    subagents = subagents or _build_subagents_from_specialists()
    tools = extra_tools or _build_external_tools()
        # Triage handles short interactions, so its limits are tighter.
    mw = middleware if middleware is not None else _build_middleware(model_run_limit=15)

    agent = create_deep_agent(
        model=model,
        tools=tools,
        system_prompt=system_prompt,
        subagents=subagents,
        middleware=mw,
        checkpointer=checkpointer,
        store=store,
    )
    logger.info(
        f"[AgentFactory] Triage DeepAgent 创建完成 (tools={len(tools)}, subagents={len(subagents)}, middleware={len(mw)})"
    )
    return agent


async def create_executor_agent(
    system_prompt: str,
    gateway=None,
    subagents: list[SubAgent] | None = None,
    checkpointer=None,
    store=None,
    interrupt_on: dict | None = None,
    middleware: list | None = None,
    *,
    is_background: bool = False,
):
    """Create the Executor DeepAgent for background task execution.

    Executor has a minimal toolset (task and request_approval) and focuses on
    orchestration rather than direct execution.
    """
    model = _build_llm(gateway)
    subagents = subagents or _build_subagents_from_specialists()

    executor_tools: list = []

    for name in ("request_approval", "read_task_journal"):
        if name in TOOL_REGISTRY:
            executor_tools.append(TOOL_REGISTRY[name])

        # Executor orchestrates long tasks, so its limits are looser and are relaxed further at runtime.
    _run_limit = 200 if is_background else 15
    mw = middleware if middleware is not None else _build_middleware(model_run_limit=_run_limit)

    agent = create_deep_agent(
        model=model,
        tools=executor_tools,
        system_prompt=system_prompt,
        subagents=subagents,
        middleware=mw,
        checkpointer=checkpointer,
        store=store,
        interrupt_on=interrupt_on,
    )
    logger.info(
        f"[AgentFactory] Executor DeepAgent 创建完成 (tools={len(executor_tools)}, subagents={len(subagents)}, middleware={len(mw)})"
    )
    return agent
