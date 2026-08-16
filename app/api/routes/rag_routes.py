"""RAG knowledge-base document management and grounded chat endpoints."""

from __future__ import annotations

import json

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import run_in_threadpool

from app.common.response import error, ok, ok_paged
from app.common.streaming import make_sse
from app.modules.documents.knowledge import rag_knowledge_service
from app.modules.identity.auth import get_current_user_id

router = APIRouter(prefix="/rag", tags=["rag"])


class RagDocumentStatusRequest(BaseModel):
    enabled: bool
    docIds: list[str] | None = Field(default=None)


class RagDocumentMetadataRequest(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    tags: str | None = Field(default=None, max_length=1000)
    version: int | None = Field(default=None, ge=1)


class RagDocumentDeleteRequest(BaseModel):
    docIds: list[str] = Field(..., min_length=1, max_length=100)


class RagChatMessage(BaseModel):
    role: str = Field(default="user", max_length=20)
    content: str = Field(default="", max_length=8000)


class RagChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    messages: list[RagChatMessage] = Field(default_factory=list)
    topK: int | None = Field(default=None, ge=1, le=20)
    threshold: float | None = Field(default=None, ge=0, le=1)


@router.post("/documents")
async def create_document(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(default=""),
    tags: str = Form(default=""),
):
    result = await rag_knowledge_service.create_document(
        file,
        user_id=get_current_user_id(request),
        title=title,
        tags=tags,
    )
    return ok(result, message="文档已上传，后台处理中")


@router.get("/documents")
async def list_documents(
    request: Request,
    pageNum: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=100),
    keyword: str = Query(default=""),
    status: str = Query(default=""),
    enabled: str = Query(default=""),
    sortBy: str = Query(default="createdAt"),
    sortOrder: str = Query(default="desc"),
    includeVectorCount: bool = Query(default=False),
):
    enabled_filter = None
    if enabled.lower() in {"true", "enabled", "1"}:
        enabled_filter = True
    elif enabled.lower() in {"false", "disabled", "0"}:
        enabled_filter = False

    records, total = await run_in_threadpool(
        rag_knowledge_service.list_documents,
        user_id=get_current_user_id(request),
        page=pageNum,
        size=pageSize,
        keyword=keyword,
        status=status,
        enabled=enabled_filter,
        sort_by=sortBy,
        sort_order=sortOrder,
        include_vector_count=includeVectorCount,
    )
    return ok_paged(records, total, pageNum, pageSize)


@router.get("/documents/{doc_id}")
async def get_document(doc_id: str, request: Request):
    result = await run_in_threadpool(
        rag_knowledge_service.get_content,
        doc_id,
        user_id=get_current_user_id(request),
    )
    if not result:
        return error(404, "文档不存在")
    return ok(result)


@router.put("/documents/{doc_id}")
async def update_document(
    doc_id: str,
    request: Request,
    file: UploadFile | None = File(default=None),
    title: str | None = Form(default=None),
    tags: str | None = Form(default=None),
    version: int | None = Form(default=None),
):
    user_id = get_current_user_id(request)
    if file is None and title is None and tags is None and version is None:
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                payload = await request.json()
                title = payload.get("title")
                tags = payload.get("tags")
                version = payload.get("version")
            except Exception:
                pass
    if file is not None:
        result = await rag_knowledge_service.replace_document(doc_id, file, user_id=user_id)
        if not result:
            return error(404, "文档不存在")
        if title is not None or tags is not None:
            result = await run_in_threadpool(
                rag_knowledge_service.update_metadata,
                doc_id,
                user_id=user_id,
                title=title,
                tags=tags,
                version=None,
            )
        return ok(result, message="文档已更新，后台重建向量中")

    try:
        result = await run_in_threadpool(
            rag_knowledge_service.update_metadata,
            doc_id,
            user_id=user_id,
            title=title,
            tags=tags,
            version=version,
        )
    except ValueError as exc:
        return error(409, str(exc))
    if not result:
        return error(404, "文档不存在")
    return ok(result)


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: str, request: Request):
    count = await rag_knowledge_service.delete_documents(
        [doc_id],
        user_id=get_current_user_id(request),
    )
    if not count:
        return error(404, "文档不存在")
    return ok({"deleted": count})


@router.delete("/documents")
async def batch_delete_documents(req: RagDocumentDeleteRequest, request: Request):
    count = await rag_knowledge_service.delete_documents(
        req.docIds,
        user_id=get_current_user_id(request),
    )
    return ok({"deleted": count})


@router.patch("/documents/{doc_id}/status")
async def set_document_status(doc_id: str, req: RagDocumentStatusRequest, request: Request):
    doc_ids = req.docIds or [doc_id]
    if doc_id not in doc_ids:
        doc_ids.insert(0, doc_id)
    updated = await rag_knowledge_service.set_enabled(
        doc_ids,
        user_id=get_current_user_id(request),
        enabled=req.enabled,
    )
    return ok({"updated": updated, "count": len(updated)})


@router.post("/documents/{doc_id}/retry")
async def retry_document(doc_id: str, request: Request):
    result = await rag_knowledge_service.retry_document(
        doc_id,
        user_id=get_current_user_id(request),
    )
    if not result:
        return error(400, "仅 failed 状态文档可重试")
    return ok(result, message="已重新触发后台任务")


@router.get("/tasks")
async def list_tasks(request: Request):
    return ok(rag_knowledge_service.list_tasks(user_id=get_current_user_id(request)))


@router.post("/reconcile")
async def reconcile_documents(request: Request):
    result = await rag_knowledge_service.reconcile(user_id=get_current_user_id(request))
    return ok(result, message="对账任务已提交")


@router.post("/chat")
async def rag_chat(req: RagChatRequest, request: Request):
    user_id = get_current_user_id(request)
    history = [item.model_dump() for item in req.messages]

    async def event_generator():
        try:
            async for event in rag_knowledge_service.stream_chat(
                user_id=user_id,
                question=req.question,
                history=history,
                top_k=req.topK,
                threshold=req.threshold,
            ):
                yield make_sse(json.dumps(event, ensure_ascii=False))
            yield make_sse("[DONE]")
        except Exception as exc:
            yield make_sse(json.dumps({"type": "error", "content": str(exc)}, ensure_ascii=False))
            yield make_sse(json.dumps({"type": "complete", "answer": "", "unknown": True, "sources": []}, ensure_ascii=False))
            yield make_sse("[DONE]")

    return EventSourceResponse(event_generator())
