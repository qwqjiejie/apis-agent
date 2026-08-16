import asyncio
import json

from fastapi import APIRouter, UploadFile, File, Form, Request
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import inspect_session_access
from app.modules.documents.events import event_bus
from app.modules.documents.service import file_service
from app.common.response import ok, ok_paged, error
from app.common.streaming import make_sse
from app.modules.identity.auth import get_current_user_id
from app.modules.documents.qa import answer_from_document, stream_answer_from_document

router = APIRouter(prefix="/file", tags=["file"])


class FileListRequest(BaseModel):
    pageNum: int = Field(default=1, ge=1)
    pageSize: int = Field(default=20, ge=1, le=100)


class FileDetailRequest(BaseModel):
    fileId: str = Field(..., min_length=1)


class FileAskRequest(BaseModel):
    fileId: str = Field(..., min_length=1)
    question: str = Field(..., min_length=1, max_length=4000)
    topK: int = Field(default=5, ge=1, le=20)
    returnContext: bool = False


@router.post("/list")
async def file_list(req: FileListRequest, request: Request):
    files, total = await run_in_threadpool(
        file_service.list_files,
        page=req.pageNum,
        size=req.pageSize,
        user_id=get_current_user_id(request),
    )
    return ok_paged(files, total, req.pageNum, req.pageSize)


@router.post("/upload")
async def file_upload(
        request: Request,
        file: UploadFile = File(...),
        conversationId: str = Form(default=""),
):
    user_id = get_current_user_id(request)
    if conversationId and not (
        await inspect_session_access(request, conversationId)
    ).allowed:
        return error(403, "无权访问该会话")
    result = await file_service.upload(file, conversationId, user_id=user_id)
    return ok(result)


@router.post("/upload-and-ask")
async def file_upload_and_ask(
        request: Request,
        file: UploadFile = File(...),
        question: str = Form(..., min_length=1, max_length=4000),
        conversationId: str = Form(default=""),
        topK: int = Form(default=5, ge=1, le=20),
        returnContext: bool = Form(default=False),
):
    user_id = get_current_user_id(request)
    if conversationId and not (
        await inspect_session_access(request, conversationId)
    ).allowed:
        return error(403, "无权访问该会话")
    upload_result = await file_service.upload(file, conversationId, user_id=user_id)
    answer_result = await _answer_file_question(
        file_id=upload_result["fileId"],
        question=question,
        top_k=topK,
        return_context=returnContext,
        user_id=user_id,
        full_text=upload_result.get("extractedText") or None,
        file_name=upload_result.get("fileName", ""),
    )
    if answer_result is None:
        return error(404, "文件不存在或未解析出文本")
    return ok({
        "file": upload_result,
        "qa": answer_result,
    })


@router.post("/ask")
async def file_ask(req: FileAskRequest, request: Request):
    content = await run_in_threadpool(
        file_service.get_content,
        req.fileId,
        user_id=get_current_user_id(request),
    )
    if not content or not content.get("extractedText"):
        return error(404, "文件不存在或未解析出文本")
    full_text = content.get("extractedText") or ""
    file_name = content.get("fileName", "")

    async def event_generator():
        async for event in stream_answer_from_document(
            question=req.question,
            file_id=req.fileId,
            full_text=full_text,
            top_k=req.topK,
            include_context=req.returnContext,
        ):
            if event.get("type") == "complete":
                event.update({
                    "fileId": req.fileId,
                    "fileName": file_name,
                    "question": req.question,
                })
            yield make_sse(json.dumps(event, ensure_ascii=False))
        yield make_sse("[DONE]")

    return EventSourceResponse(event_generator())


@router.post("/info")
async def file_info(req: FileDetailRequest, request: Request):
    info = await run_in_threadpool(
        file_service.get_info,
        req.fileId,
        user_id=get_current_user_id(request),
    )
    if not info:
        return error(404, "文件不存在")
    return ok(info)


@router.post("/content")
async def file_content(req: FileDetailRequest, request: Request):
    content = await run_in_threadpool(
        file_service.get_content,
        req.fileId,
        user_id=get_current_user_id(request),
    )
    if not content:
        return error(404, "文件不存在")
    return ok(content)


@router.post("/delete")
async def file_delete(req: FileDetailRequest, request: Request):
    ok_deleted = await run_in_threadpool(
        file_service.delete,
        req.fileId,
        user_id=get_current_user_id(request),
    )
    if not ok_deleted:
        return error(404, "文件不存在")
    return ok(None)


@router.post("/exists")
async def file_exists(req: FileDetailRequest, request: Request):
    return ok(await run_in_threadpool(
        file_service.exists,
        req.fileId,
        user_id=get_current_user_id(request),
    ))


async def _answer_file_question(
    *,
    file_id: str,
    question: str,
    top_k: int,
    return_context: bool,
    user_id: str,
    full_text: str | None = None,
    file_name: str = "",
) -> dict | None:
    if full_text is None:
        content = await run_in_threadpool(
            file_service.get_content,
            file_id,
            user_id=user_id,
        )
        if not content:
            return None
        full_text = content.get("extractedText") or ""
        file_name = content.get("fileName", "")

    if not full_text:
        return None
    result = await answer_from_document(
        question=question,
        file_id=file_id,
        full_text=full_text,
        top_k=top_k,
    )
    payload = result.to_dict(include_context=return_context)
    payload.update({
        "fileId": file_id,
        "fileName": file_name,
        "question": question,
    })
    return payload


@router.post("/progress")
async def file_progress(req: FileDetailRequest, request: Request):
    """Stream document processing progress over SSE."""

    if not await run_in_threadpool(
        file_service.exists,
        req.fileId,
        user_id=get_current_user_id(request),
    ):
        return error(404, "文件不存在")

    async def event_generator():
        queue = event_bus.subscribe(req.fileId)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=120)
                    yield make_sse(json.dumps(event, ensure_ascii=False))
                    if event.get("status") in ("ready", "failed", "skipped"):
                        break
                except asyncio.TimeoutError:
                    yield make_sse(json.dumps({"type": "error", "content": "进度超时"}, ensure_ascii=False))
                    break
        finally:
            event_bus.unsubscribe(req.fileId)

    return EventSourceResponse(event_generator())
