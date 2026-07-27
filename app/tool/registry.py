# TOOL_REGISTRY: global tool registry and @register_tool decorator

TOOL_REGISTRY: dict[str, object] = {}
_TOOL_SOURCES: dict[str, str] = {}  # tool_name → module_name


def register_tool(func):
    """Decorator that automatically registers @tool functions in TOOL_REGISTRY.

    Handles @tool rewriting __module__ by reading the real source module from
    func.func (sync) or func.coroutine (async). Hot reload may replace tools from
    the same module; name conflicts across modules raise an error.
    """
    original = getattr(func, "coroutine", None) or getattr(func, "func", None) or func
    module_name = original.__module__

    name = getattr(func, "name", None) or original.__name__

    if name in TOOL_REGISTRY:
        existing_source = _TOOL_SOURCES.get(name, "unknown")
        if existing_source == module_name:
            TOOL_REGISTRY[name] = func
            _TOOL_SOURCES[name] = module_name
            return func
        raise ValueError(
            f"工具名冲突: '{name}' 已被 {existing_source} 注册, "
            f"当前模块: {module_name}"
        )

    TOOL_REGISTRY[name] = func
    _TOOL_SOURCES[name] = module_name
    return func


def unregister_module(module_name: str) -> list[str]:
    """Remove every tool registered by a module during hot reload."""
    to_remove = [name for name, src in _TOOL_SOURCES.items() if src == module_name]
    for name in to_remove:
        del TOOL_REGISTRY[name]
        del _TOOL_SOURCES[name]
    return to_remove
