"""MinerUReader, an intelligent MinerU PDF parsing engine.

MinerU is an open-source PDF parser that converts PDFs to structured Markdown
while preserving heading levels, tables, formulas, and other layout information.

Falls back automatically to pdfplumber when MinerU is unavailable.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

logger = logging.getLogger("apis")
MAX_MARKDOWN_LENGTH = 50000


class MinerUReader:
    """Intelligent MinerU PDF parsing engine.

    Usage:
        reader = MinerUReader()
        if reader.available:
            result = await reader.parse(pdf_path)
    """

    def __init__(
        self,
        backend: str = "pipeline",
        parse_method: str = "auto",
        lang: str = "ch",
        formula_enable: bool = True,
        table_enable: bool = True,
        timeout_seconds: float = 300.0,
    ):
        self._backend = backend
        self._parse_method = parse_method
        self._lang = lang
        self._formula_enable = formula_enable
        self._table_enable = table_enable
        self._timeout = timeout_seconds
        self._available: bool | None = None  # None means not yet checked.

    def is_available(self) -> bool:
        if self._available is None:
            self._available = self._check_cli()
        return self._available

    @property
    def available(self) -> bool:
        return self.is_available()

    def _check_cli(self) -> bool:
        """Check whether the magic-pdf CLI is available."""
        try:
            result = subprocess.run(
                ["magic-pdf", "--version"],
                capture_output=True, text=True, timeout=10,
            )
            ok = result.returncode == 0
            if ok:
                logger.info(f"[MinerU] magic-pdf 可用: {result.stdout.strip()[:80]}")
            else:
                logger.warning("[MinerU] magic-pdf 未安装，降级 pdfplumber")
            return ok
        except FileNotFoundError:
            logger.warning("[MinerU] magic-pdf 未找到，降级 pdfplumber。安装: pip install magic-pdf")
            return False
        except Exception as e:
            logger.warning(f"[MinerU] 检测失败: {e}")
            return False

    async def parse(self, pdf_path: str | Path, output_dir: str | Path | None = None) -> str | None:
        """Parse a PDF file and return Markdown text.

        Args:
            pdf_path: Path to the PDF file.
            output_dir: Output directory; a temporary directory is created by default.

        Returns:
            Parsed Markdown text, or None on failure.
        """
        if not self.is_available():
            return None

        import tempfile
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            logger.error(f"[MinerU] 文件不存在: {pdf_path}")
            return None

        if output_dir is None:
            output_dir = Path(tempfile.mkdtemp(prefix="mineru_"))
        else:
            output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        cmd = [
            "magic-pdf", "parse",
            str(pdf_path),
            "--output-dir", str(output_dir),
            "--method", self._parse_method,
            "--lang", self._lang,
        ]
        if not self._formula_enable:
            cmd.append("--no-formula")
        if not self._table_enable:
            cmd.append("--no-table")

        try:
            import asyncio
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=self._timeout,
            )

            if process.returncode != 0:
                logger.warning(f"[MinerU] 解析失败: {stderr.decode()[:200]}")
                return None

            # Read the generated Markdown file.
            md_files = list(output_dir.glob("*.md"))
            if not md_files:
                # Search subdirectories as a fallback.
                for sub in output_dir.iterdir():
                    if sub.is_dir():
                        md_files = list(sub.glob("*.md"))
                        if md_files:
                            break

            if md_files:
                with md_files[0].open("r", encoding="utf-8", errors="ignore") as source:
                    content = source.read(MAX_MARKDOWN_LENGTH)
                logger.info(f"[MinerU] 解析成功: {pdf_path.name} → {len(content)} 字符")
                return content

            return None

        except asyncio.TimeoutError:
            logger.warning(f"[MinerU] 解析超时 ({self._timeout}s): {pdf_path.name}")
            return None
        except Exception as e:
            logger.error(f"[MinerU] 异常: {e}")
            return None

    def parse_sync(self, pdf_path: str | Path, output_dir: str | Path | None = None) -> str | None:
        """Synchronous parse variant for thread-pool execution."""
        import asyncio
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
        return loop.run_until_complete(self.parse(pdf_path, output_dir))


mineru_reader = MinerUReader()
