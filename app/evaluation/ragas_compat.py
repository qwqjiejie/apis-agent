"""Narrow compatibility helpers for optional Ragas imports."""

import sys
import types


def prepare_ragas_imports() -> None:
    """Work around Ragas 0.4.3 importing removed optional VertexAI modules.

    Ragas imports the legacy LangChain VertexAI classes unconditionally, even
    when an OpenAI-compatible client is used. LangChain 1.x removed those
    modules. Placeholders are sufficient because Ragas only uses them in an
    ``isinstance`` capability check and this project never instantiates them.
    """
    try:
        from langchain_community.chat_models.vertexai import ChatVertexAI  # noqa: F401
        from langchain_community.llms import VertexAI  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    modules = (
        ("langchain_community.chat_models.vertexai", "ChatVertexAI"),
        ("langchain_community.llms.vertexai", "VertexAI"),
    )
    for module_name, class_name in modules:
        if module_name in sys.modules:
            continue
        module = types.ModuleType(module_name)
        setattr(module, class_name, type(class_name, (), {}))
        sys.modules[module_name] = module
