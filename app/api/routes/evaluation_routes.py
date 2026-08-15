"""RAG evaluation list, creation, and detail endpoints."""

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.common.response import error, ok
from app.modules.evaluations.rag_service import rag_evaluation_service
from app.modules.identity.auth import get_current_user_id


router = APIRouter(prefix="/evaluations/rag", tags=["rag-evaluation"])


class CreateRagEvaluationRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    datasetName: str = Field(default="dataset.json", max_length=255)
    dataset: dict[str, Any] | list[Any]
    threshold: float = Field(default=0.7, ge=0, le=1)


@router.get("/metadata")
async def evaluation_metadata():
    return ok(rag_evaluation_service.metadata())


@router.get("")
async def evaluation_list(request: Request):
    return ok(rag_evaluation_service.list(user_id=get_current_user_id(request)))


@router.post("")
async def evaluation_create(req: CreateRagEvaluationRequest, request: Request):
    try:
        item = await rag_evaluation_service.create(
            user_id=get_current_user_id(request),
            name=req.name,
            dataset_name=req.datasetName,
            dataset=req.dataset,
            threshold=req.threshold,
        )
        return ok(item, message="测评已创建")
    except ValueError as exc:
        return error(400, str(exc))


@router.get("/{evaluation_id}")
async def evaluation_detail(evaluation_id: str, request: Request):
    record = rag_evaluation_service.get(
        evaluation_id,
        user_id=get_current_user_id(request),
    )
    if not record:
        return error(404, "测评记录不存在")
    return ok(record)
