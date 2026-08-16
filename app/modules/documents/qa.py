"""Strict document-grounded question answering."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any
from dataclasses import dataclass

from app.common.langfuse_client import observe
from app.common.llm import build_llm
from app.common.streaming import extract_text_content
from app.modules.documents.chunking import split_text
from app.modules.documents.retrieval import RetrievalPipeline

UNKNOWN_ANSWER = "不知道"

STRICT_RAG_PROMPT = """你是一个严格的文档问答助手，只能依据给定文档片段回答。

规则:
1. 只有当文档片段中能直接支持答案时才回答。
2. 如果文档片段没有包含答案，或证据不足，只输出: 不知道
3. 不要使用常识、外部知识或猜测补全。
4. 不要编造数字、日期、人名、结论或引用。
5. 回答尽量简洁。

问题:
{question}

文档片段:
{context}

答案:"""


@dataclass
class DocumentQAResult:
    answer: str
    unknown: bool
    sources: list[dict]
    context: str

    def to_dict(self, *, include_context: bool = False) -> dict:
        data = {
            "answer": self.answer,
            "unknown": self.unknown,
            "sources": self.sources,
        }
        if include_context:
            data["context"] = self.context
        return data


@observe(name="rag.document_qa")
async def answer_from_document(
    *,
    question: str,
    file_id: str,
    full_text: str,
    top_k: int = 5,
) -> DocumentQAResult:
    clean_question = question.strip()
    clean_text = full_text.strip()
    if not clean_question or not clean_text:
        return DocumentQAResult(
            answer=UNKNOWN_ANSWER,
            unknown=True,
            sources=[],
            context="",
        )

    chunks = await _retrieve_chunks(clean_question, file_id, clean_text, top_k=top_k)
    if not chunks:
        return DocumentQAResult(
            answer=UNKNOWN_ANSWER,
            unknown=True,
            sources=[],
            context="",
        )

    context = _format_context(chunks)
    answer = await _call_llm(clean_question, context)
    answer = _normalize_answer(answer)
    unknown = _is_unknown(answer)
    if unknown:
        answer = UNKNOWN_ANSWER

    return DocumentQAResult(
        answer=answer,
        unknown=unknown,
        sources=[] if unknown else _format_sources(chunks),
        context=context,
    )


async def _retrieve_chunks(
    question: str,
    file_id: str,
    full_text: str,
    *,
    top_k: int,
) -> list[dict]:
    pipeline = RetrievalPipeline()
    retrieved = await pipeline.retrieve(question, file_id, top_k=top_k)
    if retrieved:
        return _dedup(retrieved)[:top_k]
    return _lexical_retrieve(question, full_text, top_k=top_k)


def _lexical_retrieve(question: str, full_text: str, *, top_k: int) -> list[dict]:
    terms = _tokenize(question)
    chunks = split_text(full_text)
    if not chunks:
        chunks = [full_text[:1200]]
    scored = []
    for chunk in chunks:
        chunk_terms = _tokenize(chunk)
        if not chunk_terms:
            continue
        overlap = terms & chunk_terms
        score = len(overlap) / max(len(terms), 1)
        if score > 0:
            scored.append({"text": chunk, "score": score, "retrieval": "lexical"})

    if scored:
        scored.sort(key=lambda item: item["score"], reverse=True)
        return scored[:top_k]

    if len(full_text) <= 3000:
        return [{"text": full_text, "score": 0.0, "retrieval": "full_text"}]
    return []


def _tokenize(text: str) -> set[str]:
    latin = re.findall(r"[a-zA-Z0-9_]{2,}", text.lower())
    cjk = re.findall(r"[\u4e00-\u9fff]", text)
    return set(latin + cjk)


async def _call_llm(question: str, context: str) -> str:
    llm = build_llm(streaming=False)
    response = await llm.ainvoke(STRICT_RAG_PROMPT.format(question=question, context=context))
    content = response.content if hasattr(response, "content") else response
    if isinstance(content, str):
        return content
    return extract_text_content(content)


async def stream_answer_from_document(
    *,
    question: str,
    file_id: str,
    full_text: str,
    top_k: int = 5,
    include_context: bool = False,
) -> AsyncIterator[dict[str, Any]]:
    clean_question = question.strip()
    clean_text = full_text.strip()
    if not clean_question or not clean_text:
        yield {"type": "text", "content": UNKNOWN_ANSWER}
        yield {"type": "complete", "answer": UNKNOWN_ANSWER, "unknown": True, "sources": []}
        return

    chunks = await _retrieve_chunks(clean_question, file_id, clean_text, top_k=top_k)
    if not chunks:
        yield {"type": "text", "content": UNKNOWN_ANSWER}
        yield {"type": "complete", "answer": UNKNOWN_ANSWER, "unknown": True, "sources": []}
        return

    context = _format_context(chunks)
    answer_parts: list[str] = []
    try:
        llm = build_llm(streaming=True)
        async for chunk in llm.astream(STRICT_RAG_PROMPT.format(question=clean_question, context=context)):
            additional = getattr(chunk, "additional_kwargs", {})
            reasoning = additional.get("reasoning_content", "") if additional else ""
            if reasoning:
                yield {"type": "thinking", "content": reasoning}
            content = extract_text_content(getattr(chunk, "content", ""))
            if content:
                answer_parts.append(content)
                yield {"type": "text", "content": content}
    except Exception as exc:
        answer_parts = [UNKNOWN_ANSWER]
        yield {"type": "error", "content": str(exc)}
        yield {"type": "text", "content": UNKNOWN_ANSWER}

    answer = _normalize_answer("".join(answer_parts))
    unknown = _is_unknown(answer)
    if unknown:
        answer = UNKNOWN_ANSWER
    complete = {
        "type": "complete",
        "answer": answer,
        "unknown": unknown,
        "sources": [] if unknown else _format_sources(chunks),
    }
    if include_context:
        complete["context"] = context
    yield complete


def _normalize_answer(answer: str) -> str:
    cleaned = answer.strip()
    if cleaned.startswith("答案:"):
        cleaned = cleaned[3:].strip()
    return cleaned or UNKNOWN_ANSWER


def _is_unknown(answer: str) -> bool:
    compact = re.sub(r"\s+", "", answer)
    return compact in {
        "不知道",
        "不知道。",
        "不清楚",
        "无法确定",
        "无法从文档中确定",
        "文档中没有相关内容",
    }


def _format_context(chunks: list[dict]) -> str:
    lines = []
    for i, chunk in enumerate(chunks, 1):
        lines.append(f"[{i}] {chunk.get('text', '').strip()}")
    return "\n\n".join(lines)


def _format_sources(chunks: list[dict]) -> list[dict]:
    sources = []
    for i, chunk in enumerate(chunks, 1):
        item = {
            "index": i,
            "text": chunk.get("text", ""),
        }
        if "score" in chunk:
            item["score"] = chunk["score"]
        if "retrieval" in chunk:
            item["retrieval"] = chunk["retrieval"]
        sources.append(item)
    return sources


def _dedup(results: list[dict]) -> list[dict]:
    seen = set()
    output = []
    for result in results:
        key = result.get("text", "")[:120]
        if key and key not in seen:
            seen.add(key)
            output.append(result)
    return output
