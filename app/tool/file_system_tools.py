import glob
import logging
import os

from langchain_core.tools import tool

from app.tool.registry import register_tool

logger = logging.getLogger("apis")

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def _safe_path(path: str) -> str:
    p = os.path.abspath(os.path.join(PROJECT_ROOT, path))
    if not p.startswith(PROJECT_ROOT):
        raise ValueError(f"路径超出项目范围: {path}")
    return p


@register_tool
@tool
def read_file(path: str, offset: int = 0, limit: int = 500) -> str:
    """Read file content with an optional starting line and line count.

    path: File path relative to the project root.
    offset: Zero-based starting line number.
    limit: Maximum number of lines to read; defaults to 500.
    """
    try:
        full = _safe_path(path)
        with open(full, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
        chunk = lines[offset:offset + limit]
        return "".join(chunk) if chunk else "(空)"
    except ValueError as e:
        return str(e)
    except FileNotFoundError:
        return f"文件不存在: {path}"
    except Exception as e:
        return f"读取失败: {e}"


@register_tool
@tool
def write_file(path: str, content: str) -> str:
    """Write content to a file, replacing existing content.

    path: File path relative to the project root.
    content: Content to write.
    """
    try:
        full = _safe_path(path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)
        return f"已写入: {path} ({len(content)} 字符)"
    except ValueError as e:
        return str(e)
    except Exception as e:
        return f"写入失败: {e}"


@register_tool
@tool
def edit_file(path: str, old_string: str, new_string: str) -> str:
    """Replace the first text occurrence in a file; old_string and new_string must differ.

    path: File path relative to the project root.
    old_string: Existing text to replace.
    new_string: Replacement text.
    """
    try:
        full = _safe_path(path)
        with open(full, "r", encoding="utf-8") as f:
            original = f.read()
        if old_string not in original:
            return f"未找到匹配文本: {old_string[:80]}..."
        updated = original.replace(old_string, new_string, 1)
        with open(full, "w", encoding="utf-8") as f:
            f.write(updated)
        return f"已编辑: {path}"
    except FileNotFoundError:
        return f"文件不存在: {path}"
    except ValueError as e:
        return str(e)
    except Exception as e:
        return f"编辑失败: {e}"


@register_tool
@tool
def list_files(path: str = ".") -> str:
    """List files and subdirectories in a directory.

    path: Path relative to the project root; defaults to the root.
    """
    try:
        full = _safe_path(path)
        items = []
        for name in sorted(os.listdir(full)):
            item_path = os.path.join(full, name)
            tag = "/" if os.path.isdir(item_path) else ""
            items.append(f"  {name}{tag}")
        return "\n".join(items) if items else "(空目录)"
    except ValueError as e:
        return str(e)
    except FileNotFoundError:
        return f"目录不存在: {path}"
    except Exception as e:
        return f"列出失败: {e}"


@register_tool
@tool
def glob_files(pattern: str) -> str:
    """Match files with a glob pattern.

    pattern: Glob pattern such as "**/*.py" or "src/**/*.ts".
    """
    try:
        full_pattern = os.path.join(PROJECT_ROOT, pattern)
        matches = sorted(glob.glob(full_pattern, recursive=True))
        if not matches:
            return "(无匹配文件)"
        items = [os.path.relpath(m, PROJECT_ROOT) for m in matches[:100]]
        return "\n".join(f"  {item}" for item in items)
    except Exception as e:
        return f"glob 失败: {e}"
