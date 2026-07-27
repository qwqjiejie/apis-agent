"""SkillsTool dynamically loads enabled Skills from SkillManager."""

import logging

logger = logging.getLogger("apis")


def load_skills() -> list:
    """Load all enabled Skills from SkillManager and build the tool list.

    Fall back automatically to filesystem scanning when the database is unavailable.
    """
    from app.bootstrap.container import get_application_container
    from app.utils.frontmatter_utils import parse_frontmatter
    from pathlib import Path

    container = get_application_container(required=False)
    if container is None or container.skill_manager is None:
        logger.warning("[SkillsTool] SkillManager 未初始化，跳过动态技能加载")
        return []
    manager = container.skill_manager
    dirs = manager.get_enabled_skill_dirs()
    tools = []
    for d in dirs:
        skill_md = Path(d) / "SKILL.md"
        if not skill_md.is_file():
            continue
        spec = parse_frontmatter(skill_md)
        name = spec.get("name", Path(d).name)
        description = spec.get("description", f"技能: {name}")
        body = spec.get("body", "")

        # Build the LangChain tool.
        from langchain_core.tools import StructuredTool

        safe_name = name.replace("-", "_").replace(" ", "_")

        def _make_func(skill_body: str, skill_name: str):
            def skill_func(query: str = "") -> str:
                return skill_body
            skill_func.__name__ = skill_name
            return skill_func

        tool = StructuredTool.from_function(
            func=_make_func(body, safe_name),
            name=safe_name,
            description=description,
        )
        tools.append(tool)
        logger.info(f"[SkillsTool] 加载: {name} ({d})")

    return tools
