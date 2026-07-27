import re

THINK_PATTERN = re.compile(r"<think>(.*?)</think>", re.DOTALL)
RECOMMEND_PATTERN = re.compile(r"<recommend>(.*?)</recommend>", re.DOTALL)


class StreamingTagParser:
    """Parse streaming <think> and <recommend> tags, separating reasoning from the final answer."""

    def __init__(self):
        self.think_buffer = ""
        self.recommend_buffer = ""
        self.thinking_parts: list[str] = []
        self.full_text = ""
        self.recommend_json = ""

    def feed(self, text: str) -> list[tuple[str, str]]:
        """Consume a text chunk and return parsed events as [(type, content), ...].
        type is either "thinking" or "text".
        """
        events: list[tuple[str, str]] = []
        self.think_buffer += text

        while True:
            m = THINK_PATTERN.search(self.think_buffer)
            if not m:
                break
            think_content = m.group(1)
            if think_content.strip():
                self.thinking_parts.append(think_content)
                events.append(("thinking", think_content))
            self.think_buffer = self.think_buffer[:m.start()] + self.think_buffer[m.end():]

        if "<think>" in self.think_buffer:
            tag_pos = self.think_buffer.rfind("<think>")
            text_part = self.think_buffer[:tag_pos]
            if text_part:
                events.extend(self._emit_text(text_part))
            self.think_buffer = self.think_buffer[tag_pos:]
        else:
            if self.think_buffer:
                events.extend(self._emit_text(self.think_buffer))
            self.think_buffer = ""

            if self.recommend_buffer and "</recommend>" in self.recommend_buffer:
                m = RECOMMEND_PATTERN.search(self.recommend_buffer)
                if m:
                    self.recommend_json = m.group(1).strip()
                self.recommend_buffer = ""

        return events

    def _emit_text(self, text: str) -> list[tuple[str, str]]:
        """Process a text chunk and inspect recommend tag boundaries."""
        if self.recommend_buffer:
            self.recommend_buffer += text
            return []

        if "<recommend" in text:
            idx = text.find("<recommend")
            before = text[:idx]
            self.recommend_buffer += text[idx:]
            if before:
                self.full_text += before
                return [("text", before)]
            return []

        self.full_text += text
        return [("text", text)]

    def flush(self) -> list[tuple[str, str]]:
        """Flush the remaining buffer and return unprocessed events."""
        events: list[tuple[str, str]] = []

        if self.recommend_buffer:
            m = RECOMMEND_PATTERN.search(self.recommend_buffer)
            if m and not self.recommend_json:
                self.recommend_json = m.group(1).strip()
            self.recommend_buffer = ""

        if self.think_buffer.strip():
            clean = THINK_PATTERN.sub("", self.think_buffer).strip()
            if clean:
                self.full_text += clean
                events.append(("text", clean))

        return events

    def finalize(self) -> str:
        """Post-process full_text, removing residual recommend tags and extracting recommend_json."""
        if not self.recommend_json:
            m = RECOMMEND_PATTERN.search(self.full_text)
            if m:
                self.recommend_json = m.group(1).strip()
                self.full_text = RECOMMEND_PATTERN.sub("", self.full_text).strip()
        if not self.recommend_json:
            self.recommend_json = "[]"
        return self.recommend_json
