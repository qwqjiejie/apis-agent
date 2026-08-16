"""GatewayMiddleware for health-aware model routing.

For each model call, obtain a health-ordered model chain from ModelGateway, skip
models with open circuits, and try each model until one succeeds while recording
latency and outcomes.

This replaces the former GatewayLLM wrapper and operates at the Agent pipeline layer.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableBinding
from pydantic import PrivateAttr

from app.gateway.status_events import emit_gateway_status

if TYPE_CHECKING:
    from app.gateway.model_gateway import ModelGateway
    from app.gateway.types import ModelRole

logger = logging.getLogger("apis")


class GatewayModelWrapper(BaseChatModel):
    """Gateway model wrapper that checks circuits and reports health around LLM calls.

    Differences from the former GatewayLLM:
    - Dynamically obtains the model chain from Gateway for each call instead of binding one model.
    - Automatically skips models with open circuits.
    - Publishes fallback/recovery status events through the current_handler context variable.
    """

    _gateway: Any = PrivateAttr()
    _role: Any = PrivateAttr()
    _streaming: bool = PrivateAttr(default=True)
    _bound_tools: list = PrivateAttr(default_factory=list)
    _tool_choice: str | None = PrivateAttr(default=None)
    _tool_bind_kwargs: dict[str, Any] = PrivateAttr(default_factory=dict)

    def __init__(self, gateway: "ModelGateway", role: "ModelRole", streaming: bool = True, **kwargs):
        super().__init__(**kwargs)
        self._gateway = gateway
        self._role = role
        self._streaming = streaming

    def bind_tools(
        self,
        tools: Sequence,
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ):
        bound = self.model_copy(deep=False)
        bound._gateway = self._gateway
        bound._role = self._role
        bound._streaming = self._streaming
        bound._bound_tools = list(tools)
        bound._tool_choice = tool_choice
        bound._tool_bind_kwargs = dict(kwargs)
        return bound

    def _prepare_model(self, model, call_kwargs: dict) -> tuple[Any, dict]:
        if not self._bound_tools:
            return self._with_streaming(model), call_kwargs
        bound = model.bind_tools(
            self._bound_tools,
            tool_choice=self._tool_choice,
            **self._tool_bind_kwargs,
        )
        if isinstance(bound, RunnableBinding) and isinstance(bound.bound, BaseChatModel):
            return self._with_streaming(bound.bound), {**bound.kwargs, **call_kwargs}
        if isinstance(bound, BaseChatModel):
            return self._with_streaming(bound), call_kwargs
        raise TypeError(f"模型 {type(model).__name__} 的 bind_tools 返回了不支持的类型")

    def _with_streaming(self, model):
        if self._streaming or getattr(model, "streaming", None) is not True:
            return model
        if hasattr(model, "model_copy"):
            return model.model_copy(update={"streaming": False})
        return model

    @property
    def _llm_type(self) -> str:
        return "gateway-wrapper"

    def _build_model_chain(self) -> list[tuple[str, Any]]:
        """Return the currently available model chain from the gateway."""
        return self._gateway.get_model_chain(self._role)

    def _select_model(self) -> tuple[str, Any]:
        chain = self._build_model_chain()
        if not chain:
            raise RuntimeError("无可用模型")
        return chain[0]

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        chain = self._build_model_chain()
        if not chain:
            raise RuntimeError("无可用模型，所有模型均已熔断或未注册")
        active_name = self._gateway.get_active_name()
        if active_name and chain[0][0] != active_name:
            await emit_gateway_status(
                status="fallback",
                fromModel=active_name,
                toModel=chain[0][0],
                reason="circuit_open",
            )

        last_error: Exception | None = None
        for index, (name, model) in enumerate(chain):
            try:
                start = time.monotonic()
                # Run the pre-call circuit-breaker check.
                if not await self._gateway.before_request(name):
                    logger.warning(f"[Gateway] {name} 已熔断，跳过")
                    if index + 1 < len(chain):
                        await emit_gateway_status(
                            status="fallback",
                            fromModel=name,
                            toModel=chain[index + 1][0],
                            reason="circuit_open",
                        )
                    continue
                target, call_kwargs = self._prepare_model(model, kwargs)
                result = await target._agenerate(
                    messages,
                    stop=stop,
                    run_manager=run_manager,
                    **call_kwargs,
                )
                latency = (time.monotonic() - start) * 1000
                await self._gateway.record_success(name, latency)
                return result
            except Exception as e:
                await self._gateway.record_failure(name, str(e))
                last_error = e
                logger.warning(f"[Gateway] {name} 调用失败: {e}，尝试降级")
                if index + 1 < len(chain):
                    await emit_gateway_status(
                        status="fallback",
                        fromModel=name,
                        toModel=chain[index + 1][0],
                        reason=str(e),
                    )

        raise last_error or RuntimeError("所有模型不可用")

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        chain = self._build_model_chain()
        if not chain:
            raise RuntimeError("无可用模型")
        active_name = self._gateway.get_active_name()
        if active_name and chain[0][0] != active_name:
            await emit_gateway_status(
                status="fallback",
                fromModel=active_name,
                toModel=chain[0][0],
                reason="circuit_open",
            )

        last_error: Exception | None = None
        for index, (name, model) in enumerate(chain):
            emitted = False
            try:
                start = time.monotonic()
                if not await self._gateway.before_request(name):
                    if index + 1 < len(chain):
                        await emit_gateway_status(
                            status="fallback",
                            fromModel=name,
                            toModel=chain[index + 1][0],
                            reason="circuit_open",
                        )
                    continue
                target, call_kwargs = self._prepare_model(model, kwargs)
                async for chunk in target._astream(
                    messages,
                    stop=stop,
                    run_manager=run_manager,
                    **call_kwargs,
                ):
                    emitted = True
                    yield chunk
                latency = (time.monotonic() - start) * 1000
                await self._gateway.record_success(name, latency)
                return
            except Exception as e:
                await self._gateway.record_failure(name, str(e))
                last_error = e
                if emitted:
                    raise
                logger.warning(f"[Gateway] {name} 流式调用失败: {e}，尝试降级")
                if index + 1 < len(chain):
                    await emit_gateway_status(
                        status="fallback",
                        fromModel=name,
                        toModel=chain[index + 1][0],
                        reason=str(e),
                    )

        raise last_error or RuntimeError("所有模型不可用")

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise NotImplementedError("仅支持异步调用")
