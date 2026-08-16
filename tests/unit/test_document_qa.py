import pytest

from app.modules.documents import knowledge
from app.modules.documents import qa
from app.modules.documents.knowledge import UNKNOWN_KB_ANSWER, RagKnowledgeService
from app.modules.documents.qa import UNKNOWN_ANSWER, answer_from_document


class FakeResponse:
    def __init__(self, content):
        self.content = content


class FakeLLM:
    def __init__(self, content):
        self.content = content

    async def ainvoke(self, prompt):
        self.prompt = prompt
        return FakeResponse(self.content)


@pytest.mark.asyncio
async def test_answer_from_document_returns_unknown_for_empty_text():
    result = await answer_from_document(
        question="合同金额是多少？",
        file_id="file-1",
        full_text="",
    )

    assert result.answer == UNKNOWN_ANSWER
    assert result.unknown is True
    assert result.sources == []


@pytest.mark.asyncio
async def test_answer_from_document_normalizes_unknown(monkeypatch):
    fake_llm = FakeLLM("无法从文档中确定")
    monkeypatch.setattr(qa, "build_llm", lambda **_kwargs: fake_llm)

    result = await answer_from_document(
        question="北京天气如何？",
        file_id="file-1",
        full_text="本文档只说明项目预算为 42 万元。",
    )

    assert result.answer == UNKNOWN_ANSWER
    assert result.unknown is True
    assert result.sources == []


@pytest.mark.asyncio
async def test_answer_from_document_returns_sources_when_answered(monkeypatch):
    fake_llm = FakeLLM("项目预算为 42 万元。")
    monkeypatch.setattr(qa, "build_llm", lambda **_kwargs: fake_llm)

    result = await answer_from_document(
        question="项目预算是多少？",
        file_id="file-1",
        full_text="本文档说明项目预算为 42 万元，周期为三个月。",
    )

    assert result.answer == "项目预算为 42 万元。"
    assert result.unknown is False
    assert result.sources
    assert "42 万元" in result.sources[0]["text"]


@pytest.mark.asyncio
async def test_knowledge_chat_returns_unknown_without_ready_enabled_docs(monkeypatch):
    service = RagKnowledgeService()
    monkeypatch.setattr(service, "_ready_enabled_docs", lambda user_id: {})

    result = await service.chat(user_id="user-1", question="制度是什么？")

    assert result["answer"] == UNKNOWN_KB_ANSWER
    assert result["unknown"] is True
    assert result["sources"] == []


@pytest.mark.asyncio
async def test_knowledge_chat_applies_similarity_threshold(monkeypatch):
    service = RagKnowledgeService()
    monkeypatch.setattr(service, "_ready_enabled_docs", lambda user_id: {
        "doc-1": {"docId": "doc-1", "fileName": "handbook.md", "text": "低相关内容"}
    })

    async def fake_retrieve(question, docs, *, top_k):
        return [{
            "doc_id": "doc-1",
            "file_id": "doc-1",
            "file_name": "handbook.md",
            "chunk_idx": 0,
            "text": "低相关内容",
            "score": 0.2,
        }]

    monkeypatch.setattr(service, "_retrieve_kb_chunks", fake_retrieve)

    result = await service.chat(
        user_id="user-1",
        question="制度是什么？",
        threshold=0.6,
    )

    assert result["answer"] == UNKNOWN_KB_ANSWER
    assert result["unknown"] is True
    assert result["sources"] == []


@pytest.mark.asyncio
async def test_knowledge_chat_keeps_sources_when_generation_is_unknown(monkeypatch):
    fake_llm = FakeLLM(UNKNOWN_KB_ANSWER)
    service = RagKnowledgeService()
    monkeypatch.setattr(service, "_ready_enabled_docs", lambda user_id: {
        "doc-1": {"docId": "doc-1", "fileName": "handbook.md", "text": "重载是编译期概念"}
    })

    async def fake_retrieve(question, docs, *, top_k):
        return [{
            "doc_id": "doc-1",
            "file_id": "doc-1",
            "file_name": "handbook.md",
            "chunk_idx": 7,
            "text": "重载是编译期概念",
            "score": 0.88,
        }]

    monkeypatch.setattr(service, "_retrieve_kb_chunks", fake_retrieve)
    monkeypatch.setattr(knowledge, "build_llm", lambda **_kwargs: fake_llm)

    result = await service.chat(
        user_id="user-1",
        question="重载与重构的区别",
        threshold=0.6,
    )

    assert result["answer"] == UNKNOWN_KB_ANSWER
    assert result["unknown"] is True
    assert result["sources"][0]["fileName"] == "handbook.md"


@pytest.mark.asyncio
async def test_knowledge_chat_streams_answer_chunks(monkeypatch):
    class FakeChunk:
        def __init__(self, content):
            self.content = content

    class FakeStreamingLLM:
        async def astream(self, prompt):
            self.prompt = prompt
            for content in ("项目", "预算为 42 万元"):
                yield FakeChunk(content)

    service = RagKnowledgeService()
    monkeypatch.setattr(service, "_ready_enabled_docs", lambda user_id: {
        "doc-1": {"docId": "doc-1", "fileName": "handbook.md", "text": "项目预算为 42 万元"}
    })

    async def fake_retrieve(question, docs, *, top_k):
        return [{
            "doc_id": "doc-1",
            "file_id": "doc-1",
            "file_name": "handbook.md",
            "chunk_idx": 2,
            "text": "项目预算为 42 万元",
            "score": 0.92,
        }]

    monkeypatch.setattr(service, "_retrieve_kb_chunks", fake_retrieve)
    monkeypatch.setattr(knowledge, "build_llm", lambda *, streaming=True: FakeStreamingLLM())

    events = [
        event async for event in service.stream_chat(
            user_id="user-1",
            question="项目预算是多少？",
            threshold=0.6,
        )
    ]

    assert [event["content"] for event in events if event["type"] == "text"] == ["项目", "预算为 42 万元"]
    assert events[-1]["type"] == "complete"
    assert events[-1]["answer"] == "项目预算为 42 万元"
    assert events[-1]["sources"][0]["fileName"] == "handbook.md"


@pytest.mark.asyncio
async def test_file_qa_streams_answer_chunks(monkeypatch):
    class FakeChunk:
        def __init__(self, content):
            self.content = content

    class FakeStreamingLLM:
        async def astream(self, prompt):
            for content in ("答案", "来自文档"):
                yield FakeChunk(content)

    async def fake_retrieve(question, file_id, full_text, *, top_k):
        return [{"text": "答案来自文档", "score": 0.9, "retrieval": "lexical"}]

    monkeypatch.setattr(qa, "_retrieve_chunks", fake_retrieve)
    monkeypatch.setattr(qa, "build_llm", lambda *, streaming=True: FakeStreamingLLM())

    events = [
        event async for event in qa.stream_answer_from_document(
            question="答案是什么？",
            file_id="file-1",
            full_text="答案来自文档",
        )
    ]

    assert [event["content"] for event in events if event["type"] == "text"] == ["答案", "来自文档"]
    assert events[-1]["type"] == "complete"
    assert events[-1]["answer"] == "答案来自文档"
