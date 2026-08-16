import csv
import json
import logging
import os
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

logger = logging.getLogger("apis")

MAX_TEXT_LENGTH = 50000
TEXT_READ_CHUNK_SIZE = 64 * 1024

SUPPORTED_TYPES = {
    "pdf", "doc", "docx", "txt", "md", "markdown", "csv", "tsv", "json",
    "xlsx", "xls", "pptx", "ppt", "html", "htm",
    "png", "jpg", "jpeg", "gif", "bmp", "webp",
}

ALLOWED_MIME_TYPES = {
    "pdf":  ["application/pdf"],
    "doc":  ["application/msword"],
    "docx": ["application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
    "txt":  ["text/plain", "application/octet-stream"],
    "md": ["text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"],
    "markdown": ["text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"],
    "csv": ["text/csv", "application/csv", "application/vnd.ms-excel", "text/plain", "application/octet-stream"],
    "tsv": ["text/tab-separated-values", "text/plain", "application/octet-stream"],
    "json": ["application/json", "text/json", "text/plain", "application/octet-stream"],
    "xlsx": ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/octet-stream"],
    "xls": ["application/vnd.ms-excel", "application/octet-stream"],
    "pptx": ["application/vnd.openxmlformats-officedocument.presentationml.presentation", "application/octet-stream"],
    "ppt": ["application/vnd.ms-powerpoint", "application/octet-stream"],
    "html": ["text/html", "application/xhtml+xml", "text/plain", "application/octet-stream"],
    "htm": ["text/html", "application/xhtml+xml", "text/plain", "application/octet-stream"],
    "png":  ["image/png"],
    "jpg":  ["image/jpeg"],
    "jpeg": ["image/jpeg"],
    "gif":  ["image/gif"],
    "bmp":  ["image/bmp", "image/x-bmp"],
    "webp": ["image/webp"],
}


def get_file_type(filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower().lstrip(".")
    return ext


def is_supported(filename: str) -> bool:
    return get_file_type(filename) in SUPPORTED_TYPES


def validate_mime_type(filename: str, content_type: str | None) -> tuple[bool, str]:
    """Validate MIME type against the extension and return (is_valid, expected_types_str)."""
    ext = get_file_type(filename)
    allowed = ALLOWED_MIME_TYPES.get(ext, [])
    if not allowed:
        return False, ""
    if not content_type:
        return False, ", ".join(allowed)
    if content_type not in allowed:
        return False, ", ".join(allowed)
    return True, ""


def parse_file(file_path: str, filename: str) -> str | None:
    ext = get_file_type(filename)
    try:
        if ext == "pdf":
            return parse_pdf_to_markdown(file_path, Path(filename).stem or "PDF Document")
        elif ext in ("doc", "docx"):
            return _parse_docx(file_path)
        elif ext in ("txt", "md", "markdown"):
            return _parse_txt(file_path)
        elif ext in ("csv", "tsv"):
            return _parse_delimited(file_path, delimiter="\t" if ext == "tsv" else ",")
        elif ext == "json":
            return _parse_json(file_path)
        elif ext in ("xlsx", "xls"):
            return _parse_xlsx(file_path)
        elif ext in ("pptx", "ppt"):
            return _parse_pptx(file_path)
        elif ext in ("html", "htm"):
            return _parse_html(file_path)
        else:
            return _parse_image(file_path)
    except Exception as e:
        logger.error(f"解析文件失败 {filename}: {e}")
        return None


def parse_pdf_to_markdown(file_path: str, title: str = "PDF Document") -> str:
    """Convert PDF text into Markdown. MinerU callers may provide richer Markdown before this fallback."""
    import pdfplumber
    sections = [f"# {title}"]
    total = 0
    with pdfplumber.open(file_path) as pdf:
        for index, page in enumerate(pdf.pages, 1):
            t = page.extract_text()
            if t:
                remaining = MAX_TEXT_LENGTH - total
                if remaining <= 0:
                    break
                piece = t[:remaining]
                sections.append(_pdf_page_to_markdown(piece, index))
                total += len(piece)
                if total >= MAX_TEXT_LENGTH:
                    break
    return "\n\n".join(sections)[:MAX_TEXT_LENGTH]


def _pdf_page_to_markdown(text: str, page_number: int) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""

    section_title = f"Page {page_number}"
    skip_first = False
    page_header = re.match(r"^(.{2,80}?)\s*[<＜]\s*\d+$", lines[0])
    if page_header:
        section_title = page_header.group(1).strip()
        skip_first = True

    markdown = [f"## {section_title}"]
    for index, line in enumerate(lines):
        if index == 0 and skip_first:
            continue
        heading_level = _pdf_heading_level(line)
        if heading_level:
            markdown.append(f"{'#' * heading_level} {line}")
        else:
            markdown.append(line)
    return "\n\n".join(markdown)


def _pdf_heading_level(line: str) -> int | None:
    if not line or len(line) > 80:
        return None
    if re.match(r"^第[一二三四五六七八九十百千万0-9]+[章节篇部]\s*.+", line):
        return 2
    if re.match(r"^\d+(?:\.\d+){0,4}\s+[^.。；;，,]{2,70}$", line):
        depth = line.split(maxsplit=1)[0].count(".")
        return min(5, 3 + depth)
    if re.match(r"^[A-Za-z][A-Za-z0-9 /&:+#().-]{2,60}$", line):
        return 3
    if len(line) <= 30 and not re.search(r"[。；;，,：:]|https?://", line):
        return 3
    if len(line) <= 40 and line.endswith(("?", "？")):
        return 3
    return None


def _parse_docx(file_path: str) -> str:
    from docx import Document
    doc = Document(file_path)
    texts = []
    total = 0
    for paragraph in doc.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        remaining = MAX_TEXT_LENGTH - total
        if remaining <= 0:
            break
        piece = text[:remaining]
        texts.append(piece)
        total += len(piece)
    return "\n".join(texts)[:MAX_TEXT_LENGTH]


def _parse_txt(file_path: str) -> str:
    parts = []
    remaining = MAX_TEXT_LENGTH
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        while remaining > 0:
            chunk = f.read(min(TEXT_READ_CHUNK_SIZE, remaining))
            if not chunk:
                break
            parts.append(chunk)
            remaining -= len(chunk)
    return "".join(parts)


def _parse_delimited(file_path: str, *, delimiter: str) -> str:
    lines = []
    total = 0
    with open(file_path, "r", encoding="utf-8", errors="ignore", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter)
        for row in reader:
            cells = [cell.strip() for cell in row if cell and cell.strip()]
            if cells:
                line = " | ".join(cells)
                remaining = MAX_TEXT_LENGTH - total
                if remaining <= 0:
                    break
                piece = line[:remaining]
                lines.append(piece)
                total += len(piece)
            if total >= MAX_TEXT_LENGTH:
                break
    return "\n".join(lines)[:MAX_TEXT_LENGTH]


def _parse_json(file_path: str) -> str:
    file_size = os.path.getsize(file_path)
    if file_size > MAX_TEXT_LENGTH:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(MAX_TEXT_LENGTH)
    raw = Path(file_path).read_text(encoding="utf-8", errors="ignore")
    try:
        data = json.loads(raw)
        return json.dumps(data, ensure_ascii=False, indent=2)[:MAX_TEXT_LENGTH]
    except json.JSONDecodeError:
        return raw[:MAX_TEXT_LENGTH]


def _parse_xlsx(file_path: str) -> str:
    """Extract readable cell text from XLSX without requiring an Excel runtime."""
    if get_file_type(file_path) == "xls":
        logger.warning("旧版 .xls 解析能力有限，建议转换为 .xlsx 后上传")
        return ""

    ns = {
        "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "pkg_rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    texts = []
    with zipfile.ZipFile(file_path) as archive:
        shared_strings = _read_xlsx_shared_strings(archive, ns)
        workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_targets = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in rels.findall("pkg_rel:Relationship", ns)
        }
        for sheet in workbook.findall("main:sheets/main:sheet", ns):
            name = sheet.attrib.get("name", "Sheet")
            rel_id = sheet.attrib.get(f"{{{ns['rel']}}}id")
            target = rel_targets.get(rel_id or "")
            if not target:
                continue
            clean_target = target.lstrip("/")
            sheet_path = clean_target if clean_target.startswith("xl/") else "xl/" + clean_target
            texts.append(f"# {name}")
            texts.extend(_read_xlsx_sheet(archive, sheet_path, shared_strings, ns))
            if sum(len(line) for line in texts) >= MAX_TEXT_LENGTH:
                break
    return "\n".join(texts)[:MAX_TEXT_LENGTH]


def _read_xlsx_shared_strings(archive: zipfile.ZipFile, ns: dict[str, str]) -> list[str]:
    try:
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    values = []
    for item in root.findall("main:si", ns):
        parts = [node.text or "" for node in item.findall(".//main:t", ns)]
        values.append("".join(parts))
    return values


def _read_xlsx_sheet(
    archive: zipfile.ZipFile,
    sheet_path: str,
    shared_strings: list[str],
    ns: dict[str, str],
) -> list[str]:
    rows = []
    root = ElementTree.fromstring(archive.read(sheet_path))
    for row in root.findall(".//main:row", ns):
        cells = []
        for cell in row.findall("main:c", ns):
            value_node = cell.find("main:v", ns)
            if value_node is None or value_node.text is None:
                continue
            value = value_node.text
            if cell.attrib.get("t") == "s":
                try:
                    value = shared_strings[int(value)]
                except (ValueError, IndexError):
                    pass
            if value.strip():
                cells.append(value.strip())
        if cells:
            rows.append(" | ".join(cells))
    return rows


def _parse_pptx(file_path: str) -> str:
    if get_file_type(file_path) == "ppt":
        logger.warning("旧版 .ppt 解析能力有限，建议转换为 .pptx 后上传")
        return ""
    from pptx import Presentation

    prs = Presentation(file_path)
    slides = []
    for i, slide in enumerate(prs.slides, 1):
        parts = []
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                parts.append(shape.text.strip())
        if parts:
            slides.append(f"# Slide {i}\n" + "\n".join(parts))
    return "\n\n".join(slides)[:MAX_TEXT_LENGTH]


class _TextHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.total = 0

    def handle_data(self, data: str) -> None:
        if self.total >= MAX_TEXT_LENGTH:
            return
        text = data.strip()
        if text:
            remaining = MAX_TEXT_LENGTH - self.total
            piece = text[:remaining]
            self.parts.append(piece)
            self.total += len(piece)


def _parse_html(file_path: str) -> str:
    parser = _TextHTMLParser()
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        while parser.total < MAX_TEXT_LENGTH:
            chunk = f.read(TEXT_READ_CHUNK_SIZE)
            if not chunk:
                break
            parser.feed(chunk)
    return "\n".join(parser.parts)[:MAX_TEXT_LENGTH]


def _parse_image(file_path: str) -> str | None:
    from app.utils.image_recognition import recognize_image
    return recognize_image(file_path)
