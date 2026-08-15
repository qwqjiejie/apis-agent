import pytest

from app.modules.documents import qa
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
    monkeypatch.setattr(qa, "build_llm", lambda: fake_llm)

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
    monkeypatch.setattr(qa, "build_llm", lambda: fake_llm)

    result = await answer_from_document(
        question="项目预算是多少？",
        file_id="file-1",
        full_text="本文档说明项目预算为 42 万元，周期为三个月。",
    )

    assert result.answer == "项目预算为 42 万元。"
    assert result.unknown is False
    assert result.sources
    assert "42 万元" in result.sources[0]["text"]
