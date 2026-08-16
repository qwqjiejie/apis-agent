"""Golden dataset and RAGAS evaluation endpoints."""

from typing import Any

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.common.response import error, ok
from app.modules.evaluations.rag_service import (
    golden_dataset_service,
    normalize_metric_names,
    rag_evaluation_service,
)
from app.modules.identity.auth import get_current_user_id


router = APIRouter(tags=["ragas-evaluation"])
DEFAULT_RAG_EVALUATION_ENDPOINT = "http://0.0.0.0:8081/api/v1/rag/chat"


class CreateRagEvaluationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=100)
    datasetName: str = Field(default="dataset.json", max_length=255)
    dataset: dict[str, Any] | list[Any]
    threshold: float = Field(default=0.7, ge=0, le=1)
    model_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("model_url", "modelUrl", "llm_base_url"),
    )
    model_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("model_key", "modelKey", "llm_api_key"),
    )
    model: str | None = None


class CreateEvaluationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=100)
    dataset_id: str
    rag_endpoint: str = DEFAULT_RAG_EVALUATION_ENDPOINT
    metrics: list[str] = Field(default_factory=lambda: [
        "faithfulness",
        "answer_relevancy",
        "context_precision",
        "context_recall",
        "answer_correctness",
    ])
    concurrency: int = Field(default=5, ge=1, le=20)
    weights: dict[str, float] = Field(default_factory=dict)
    threshold: float = Field(default=0.7, ge=0, le=1)
    model_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("model_url", "modelUrl", "llm_base_url"),
    )
    model_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("model_key", "modelKey", "llm_api_key"),
    )
    model: str | None = None


class ResumeEvaluationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    model_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("model_url", "modelUrl", "llm_base_url"),
    )
    model_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("model_key", "modelKey", "llm_api_key"),
    )
    model: str | None = None


@router.get("/evaluations/rag/metadata")
async def evaluation_metadata():
    return ok(rag_evaluation_service.metadata())


@router.get("/evaluations/rag")
async def legacy_evaluation_list(request: Request):
    return ok(rag_evaluation_service.list(user_id=get_current_user_id(request)))


@router.post("/evaluations/rag")
async def legacy_evaluation_create(req: CreateRagEvaluationRequest, request: Request):
    try:
        item = await rag_evaluation_service.create(
            user_id=get_current_user_id(request),
            name=req.name,
            dataset_name=req.datasetName,
            dataset=req.dataset,
            threshold=req.threshold,
            model_url=req.model_url,
            model_key=req.model_key,
            model=req.model,
        )
        return ok(item, message="测评已创建")
    except ValueError as exc:
        return error(400, str(exc))


@router.get("/evaluations/rag/{evaluation_id}")
async def legacy_evaluation_detail(evaluation_id: str, request: Request):
    record = rag_evaluation_service.get(
        evaluation_id,
        user_id=get_current_user_id(request),
    )
    if not record:
        return error(404, "测评记录不存在")
    return ok(record)


@router.post("/datasets/upload")
async def dataset_upload(
    request: Request,
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
):
    try:
        content = await file.read()
        item = golden_dataset_service.create(
            user_id=get_current_user_id(request),
            name=name or file.filename or "黄金数据集",
            filename=file.filename or "dataset.json",
            content=content,
        )
        return ok(item, message="数据集上传成功")
    except ValueError as exc:
        return error(400, str(exc))


@router.get("/datasets")
async def dataset_list(request: Request):
    return ok(golden_dataset_service.list(user_id=get_current_user_id(request)))


@router.get("/datasets/{dataset_id}/preview")
async def dataset_preview(
    dataset_id: str,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    preview = golden_dataset_service.preview(
        dataset_id,
        user_id=get_current_user_id(request),
        limit=limit,
        offset=offset,
    )
    if not preview:
        return error(404, "数据集不存在")
    return ok(preview)


@router.delete("/datasets/{dataset_id}")
async def dataset_delete(dataset_id: str, request: Request):
    deleted = golden_dataset_service.delete(dataset_id, user_id=get_current_user_id(request))
    if not deleted:
        return error(404, "数据集不存在")
    return ok({"success": True}, message="数据集已删除")


@router.post("/evaluations")
async def evaluation_create(req: CreateEvaluationRequest, request: Request):
    user_id = get_current_user_id(request)
    dataset = golden_dataset_service.get(req.dataset_id, user_id=user_id)
    if not dataset:
        return error(404, "数据集不存在")
    try:
        item = await rag_evaluation_service.create_from_dataset(
            user_id=user_id,
            name=req.name,
            dataset=dataset,
            rag_endpoint=req.rag_endpoint,
            metrics=req.metrics,
            concurrency=req.concurrency,
            weights=req.weights,
            threshold=req.threshold,
            model_url=req.model_url,
            model_key=req.model_key,
            model=req.model,
        )
        return ok(item, message="测评任务已提交")
    except ValueError as exc:
        return error(400, str(exc))


@router.get("/evaluations")
async def evaluation_list(request: Request):
    return ok(rag_evaluation_service.list(user_id=get_current_user_id(request)))


@router.get("/evaluations/{evaluation_id}/progress")
async def evaluation_progress(evaluation_id: str, request: Request):
    progress = rag_evaluation_service.progress(
        evaluation_id,
        user_id=get_current_user_id(request),
    )
    if not progress:
        return error(404, "测评记录不存在")
    return ok(progress)


@router.post("/evaluations/{evaluation_id}/resume")
async def evaluation_resume(
    evaluation_id: str,
    req: ResumeEvaluationRequest,
    request: Request,
):
    try:
        item = rag_evaluation_service.resume(
            evaluation_id,
            user_id=get_current_user_id(request),
            model_url=req.model_url,
            model_key=req.model_key,
            model=req.model,
        )
    except ValueError as exc:
        return error(409, str(exc))
    if not item:
        return error(404, "测评记录不存在")
    return ok(item, message="测评任务已继续执行")


@router.delete("/evaluations/{evaluation_id}")
async def evaluation_delete(evaluation_id: str, request: Request):
    deleted = rag_evaluation_service.delete(evaluation_id, user_id=get_current_user_id(request))
    if not deleted:
        return error(404, "测评记录不存在")
    return ok({"success": True}, message="测评任务已删除")


@router.get("/evaluations/{evaluation_id}/report/export")
async def evaluation_export(
    evaluation_id: str,
    request: Request,
    format: str = Query(default="pdf", pattern="^(pdf|xlsx|excel)$"),
):
    try:
        path = rag_evaluation_service.export_report(
            evaluation_id,
            user_id=get_current_user_id(request),
            file_format=format,
        )
    except ValueError as exc:
        return error(409, str(exc))
    if not path:
        return error(404, "测评记录不存在")
    media_type = (
        "application/pdf"
        if path.suffix == ".pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return FileResponse(path, media_type=media_type, filename=path.name)


@router.get("/evaluations/{evaluation_id}")
async def evaluation_detail(
    evaluation_id: str,
    request: Request,
    metric: str | None = None,
    score_lt: float | None = Query(default=None, ge=0, le=1),
    sort_by: str | None = None,
    sort_order: str = Query(default="asc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
):
    record = rag_evaluation_service.get(
        evaluation_id,
        user_id=get_current_user_id(request),
    )
    if not record:
        return error(404, "测评记录不存在")
    if not record.get("report"):
        return ok(record)

    cases = list(record["report"].get("cases") or [])
    filter_metric = None
    if metric or sort_by:
        try:
            filter_metric = sorted(normalize_metric_names([metric or sort_by]))[0]
        except ValueError:
            filter_metric = metric or sort_by
    if filter_metric and score_lt is not None:
        cases = [
            case for case in cases
            if (case.get("metrics", {}).get(filter_metric) or {}).get("score") is not None
            and (case.get("metrics", {}).get(filter_metric) or {}).get("score") < score_lt
        ]
    if sort_by:
        sort_metric = filter_metric or sort_by
        def metric_score(case: dict) -> float:
            score = (case.get("metrics", {}).get(sort_metric) or {}).get("score")
            return score if score is not None else -1

        cases.sort(
            key=metric_score,
            reverse=sort_order == "desc",
        )
    total = len(cases)
    start = (page - 1) * page_size
    response = dict(record)
    response["report"] = dict(record["report"])
    response["report"]["cases"] = cases[start:start + page_size]
    response["report"]["caseTotal"] = total
    response["report"]["page"] = page
    response["report"]["pageSize"] = page_size
    return ok(response)
