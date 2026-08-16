import logging
from langchain_core.outputs import ChatGenerationChunk
from langchain_openai import ChatOpenAI

from app.config.settings import get_settings

logger = logging.getLogger("apis")


class ChatOpenAIWithReasoning(ChatOpenAI):
    """Preserve reasoning_content for reasoning models such as DeepSeek."""

    def _convert_chunk_to_generation_chunk(
        self,
        chunk: dict,
        default_chunk_class: type,
        base_generation_info: dict | None,
    ) -> ChatGenerationChunk | None:
        generation_chunk = super()._convert_chunk_to_generation_chunk(
            chunk, default_chunk_class, base_generation_info
        )
        if generation_chunk is not None:
            choices = chunk.get("choices", []) or chunk.get("chunk", {}).get("choices", [])
            if choices:
                delta = choices[0].get("delta", {})
                reasoning = delta.get("reasoning_content", "")
                if reasoning and hasattr(generation_chunk, "message"):
                    generation_chunk.message.additional_kwargs["reasoning_content"] = reasoning
        return generation_chunk


def _create_raw_llm(
    *,
    streaming: bool = True,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
) -> ChatOpenAIWithReasoning:
    s = get_settings()
    return ChatOpenAIWithReasoning(
        model=model or s.llm_model,
        api_key=api_key or s.llm_api_key,
        base_url=base_url or s.llm_base_url,
        streaming=streaming,
    )


def build_llm(gateway=None, *, streaming: bool = True):
    """Build the LLM using the model gateway registered by the composition root."""
    if gateway is None:
        from app.bootstrap.container import get_application_container

        container = get_application_container(required=False)
        gateway = container.model_gateway if container is not None else None

    if gateway is None or not gateway.get_model_chain():
        return _create_raw_llm(streaming=streaming)

    from app.gateway.middleware import GatewayModelWrapper
    from app.gateway.types import ModelRole

    return GatewayModelWrapper(gateway, ModelRole.CHAT, streaming=streaming)
