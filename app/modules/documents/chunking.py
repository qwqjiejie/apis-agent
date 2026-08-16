CHUNK_SIZE = 500
CHUNK_OVERLAP = 50


def split_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    if not text or not text.strip():
        return []

    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    chunks = []
    current = ""
    for para in paragraphs:
        if len(current) + len(para) + 1 <= chunk_size:
            current = (current + "\n" + para).strip() if current else para
        else:
            if current:
                chunks.append(current)
            if len(para) > chunk_size:
                for i in range(0, len(para), chunk_size - overlap):
                    chunks.append(para[i:i + chunk_size])
                current = ""
            else:
                current = para
    if current:
        chunks.append(current)
    return chunks


def split_markdown_by_headings(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split Markdown by heading sections while keeping heading context in each chunk."""
    if not text or not text.strip():
        return []

    sections: list[str] = []
    heading_stack: list[tuple[int, str]] = []
    current_lines: list[str] = []

    def flush() -> None:
        if not current_lines:
            return
        body = "\n".join(line for line in current_lines).strip()
        current_lines.clear()
        if not body:
            return
        if body.startswith("#") and len(body.splitlines()) == 1:
            return
        if body.startswith("#"):
            parent_context = "\n".join(title for _, title in heading_stack[:-1] if title.strip())
            section = f"{parent_context}\n{body}".strip() if parent_context else body
        else:
            context = "\n".join(title for _, title in heading_stack if title.strip())
            section = f"{context}\n{body}".strip() if context else body
        sections.append(section)

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if stripped.startswith("#"):
            hashes, _, title = stripped.partition(" ")
            if hashes and set(hashes) == {"#"} and 1 <= len(hashes) <= 6 and title.strip():
                flush()
                level = len(hashes)
                heading_stack = [(lvl, txt) for lvl, txt in heading_stack if lvl < level]
                heading = f"{hashes} {title.strip()}"
                heading_stack.append((level, heading))
                current_lines.append(heading)
                continue
        current_lines.append(line)
    flush()

    chunks: list[str] = []
    for section in sections:
        if len(section) <= chunk_size:
            chunks.append(section)
            continue
        chunks.extend(split_text(section, chunk_size=chunk_size, overlap=overlap))
    return chunks
