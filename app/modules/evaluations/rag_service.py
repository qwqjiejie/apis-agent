"""Persistent background execution for Ragas evaluations."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.config.settings import get_settings
from app.evaluation.ragas_advice import METRIC_DEFINITIONS
from app.evaluation.ragas_runner import (
    RagEvaluationSample,
    build_metric_suite,
    build_ragas_clients,
    build_report,
    complete_sample,
    evaluate_sample,
    parse_ragas_dataset,
)


logger = logging.getLogger("apis")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
FINAL_STATUSES = {"completed", "failed"}
DEFAULT_RAG_EVALUATION_ENDPOINT = "http://0.0.0.0:8081/api/v1/rag/chat"
ALLOWED_DIFFICULTIES = {"easy", "medium", "hard"}
ALLOWED_QUESTION_TYPES = {"factual", "reasoning", "comparative", "procedural", "conceptual"}

PUBLIC_METRIC_ALIASES = {
    "faithfulness": {"faithfulness"},
    "answer_relevancy": {"answer_relevancy"},
    "answer relevancy": {"answer_relevancy"},
    "context_precision": {
        "context_precision_with_reference",
        "context_precision_without_reference",
    },
    "context precision": {
        "context_precision_with_reference",
        "context_precision_without_reference",
    },
    "context_recall": {"context_recall"},
    "context recall": {"context_recall"},
    "answer_correctness": {"factual_correctness"},
    "answer correctness": {"factual_correctness"},
    "factual_correctness": {"factual_correctness"},
}

STAGE_DEFINITIONS = (
    {
        "id": "retrieval",
        "label": "检索召回",
        "description": "必要证据是否进入候选上下文",
        "metrics": ("context_recall",),
    },
    {
        "id": "ranking",
        "label": "排序过滤",
        "description": "有效证据是否优先、噪声是否受控",
        "metrics": (
            "context_precision_with_reference",
            "context_precision_without_reference",
        ),
    },
    {
        "id": "grounding",
        "label": "事实支撑",
        "description": "回答断言是否能够回溯到检索证据",
        "metrics": ("faithfulness",),
    },
    {
        "id": "answer",
        "label": "答案质量",
        "description": "回答是否切题并与黄金事实一致",
        "metrics": ("answer_relevancy", "factual_correctness"),
    },
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _package_version(package: str) -> str:
    try:
        return version(package)
    except PackageNotFoundError:
        return "not-installed"


def _safe_id(value: str) -> bool:
    return bool(value) and value.replace("-", "").isalnum()


def normalize_metric_names(metrics: list[str] | tuple[str, ...] | None) -> set[str]:
    if not metrics:
        return set(METRIC_DEFINITIONS)
    selected: set[str] = set()
    for metric in metrics:
        key = str(metric).strip().lower().replace("-", "_")
        aliases = PUBLIC_METRIC_ALIASES.get(key) or PUBLIC_METRIC_ALIASES.get(key.replace("_", " "))
        if aliases is None and key in METRIC_DEFINITIONS:
            aliases = {key}
        if aliases is None:
            raise ValueError(f"不支持的 RAGAS 指标: {metric}")
        selected.update(aliases)
    return selected


def _contexts_from_cell(value: Any) -> list[str]:
    if isinstance(value, list):
        contexts = []
        for item in value:
            if isinstance(item, dict):
                text = (
                    item.get("content")
                    or item.get("text")
                    or item.get("page_content")
                    or item.get("chunk")
                    or item.get("snippet")
                    or item.get("summary")
                    or item.get("fileName")
                    or item.get("source")
                )
                if text is not None and str(text).strip():
                    contexts.append(str(text).strip())
                continue
            text = str(item).strip()
            if text:
                contexts.append(text)
        return contexts
    if value is None:
        return []
    text = str(value).strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return _contexts_from_cell(parsed)
    except json.JSONDecodeError:
        pass
    return [part.strip() for part in text.replace("\r\n", "\n").split("\n\n") if part.strip()]


def _parse_sse_payload(text: str) -> dict[str, Any]:
    final_payload: dict[str, Any] | None = None
    answer_parts: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            event = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "text" and event.get("content"):
            answer_parts.append(str(event["content"]))
        elif event.get("type") == "complete":
            final_payload = event
    if final_payload is None:
        final_payload = {}
    if answer_parts and not final_payload.get("answer"):
        final_payload["answer"] = "".join(answer_parts)
    return final_payload


def _raw_dataset_rows(filename: str, content: bytes) -> tuple[str, list[dict[str, Any]]]:
    suffix = Path(filename).suffix.lower().lstrip(".")
    if suffix == "json":
        payload = json.loads(content.decode("utf-8-sig"))
        if isinstance(payload, dict):
            rows = payload.get("samples") or payload.get("goldens") or payload.get("items")
        else:
            rows = payload
        if not isinstance(rows, list):
            raise ValueError(
                "JSON 数据集必须是数组，或包含 samples/goldens/items 数组"
            )
        return suffix, rows
    if suffix == "csv":
        text = content.decode("utf-8-sig")
        return suffix, list(csv.DictReader(io.StringIO(text)))
    if suffix in {"xlsx", "xls"}:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise ValueError("解析 Excel 数据集需要安装 openpyxl") from exc
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sheet = workbook.active
        rows_iter = sheet.iter_rows(values_only=True)
        headers = [str(cell).strip() if cell is not None else "" for cell in next(rows_iter, ())]
        rows = []
        for values in rows_iter:
            if not any(value is not None and str(value).strip() for value in values):
                continue
            rows.append({
                headers[index]: value
                for index, value in enumerate(values)
                if index < len(headers)
            })
        return suffix, rows
    raise ValueError("仅支持 JSON / CSV / Excel 数据集文件")


def _normalize_dataset_item(raw: dict[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"第 {index} 行必须是对象")
    question = str(raw.get("question") or raw.get("user_input") or raw.get("input") or "").strip()
    ground_truth = str(
        raw.get("ground_truth") or raw.get("reference") or raw.get("expected_output") or ""
    ).strip()
    contexts = _contexts_from_cell(
        raw.get("contexts") or raw.get("reference_contexts") or raw.get("retrieved_contexts")
    )
    difficulty = str(raw.get("difficulty") or "").strip().lower()
    question_type = str(raw.get("question_type") or "").strip().lower()
    category = str(raw.get("category") or "").strip()
    errors = []
    if not question:
        errors.append("question 不能为空")
    if not ground_truth:
        errors.append("ground_truth 不能为空")
    if not contexts:
        errors.append("contexts 必须是非空数组")
    if difficulty and difficulty not in ALLOWED_DIFFICULTIES:
        errors.append("difficulty 只能是 easy / medium / hard")
    if question_type and question_type not in ALLOWED_QUESTION_TYPES:
        errors.append(
            "question_type 只能是 factual / reasoning / comparative / procedural / conceptual"
        )
    if errors:
        raise ValueError(f"第 {index} 行校验失败: {'; '.join(errors)}")
    return {
        "id": raw.get("id") or index,
        "question": question,
        "ground_truth": ground_truth,
        "contexts": contexts,
        "difficulty": difficulty or None,
        "category": category or None,
        "question_type": question_type or None,
    }


def _clean_optional_string(value: str | None) -> str:
    return (value or "").strip()


def build_runtime_model_config(
    *,
    model_url: str | None = None,
    model_key: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    clean_url = _clean_optional_string(model_url)
    if clean_url:
        parsed = urlparse(clean_url)
        if not parsed.scheme or not parsed.netloc:
            raise ValueError(f"模型 URL 格式无效: {clean_url}")

    return {
        "baseUrl": clean_url or settings.llm_base_url,
        "apiKey": _clean_optional_string(model_key) or settings.llm_api_key,
        "model": _clean_optional_string(model) or settings.resolved_ragas_judge_model,
        "baseUrlSource": "request" if clean_url else "config",
        "apiKeySource": "request" if _clean_optional_string(model_key) else "config",
        "modelSource": "request" if _clean_optional_string(model) else "config",
    }


def _runner_model_config(record: dict[str, Any]) -> dict[str, Any]:
    model_config = record.get("modelConfig") or {}
    return {
        "api_key": model_config.get("apiKey"),
        "base_url": model_config.get("baseUrl"),
        "model": model_config.get("model"),
    }


def _log_text(value: Any, limit: int = 800) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=False, default=str)
    text = text.replace("\r\n", "\n").strip()
    if len(text) <= limit:
        return text
    return f"{text[:limit]}...(truncated, chars={len(text)})"


def _log_contexts(contexts: list[str], *, limit: int = 3) -> dict[str, Any]:
    return {
        "count": len(contexts),
        "total_chars": sum(len(item) for item in contexts),
        "preview": [_log_text(item, 260) for item in contexts[:limit]],
    }


def _url_path(value: str) -> str:
    parsed = urlparse(value or "")
    if not parsed.path:
        return value or ""
    return f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path


def _sample_log_payload(
    sample: RagEvaluationSample,
    *,
    index: int,
    total: int,
) -> dict[str, Any]:
    return {
        "index": index,
        "total": total,
        "sample_id": sample.sample_id,
        "question": _log_text(sample.user_input),
        "reference": _log_text(sample.reference),
        "reference_contexts": _log_contexts(sample.reference_contexts),
        "retrieved_contexts": _log_contexts(sample.retrieved_contexts),
        "difficulty": sample.difficulty or None,
        "category": sample.category or None,
        "question_type": sample.question_type or None,
        "source_mode": sample.source_mode,
    }


def build_model_snapshot(model_config: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = get_settings()
    runtime_model = model_config or build_runtime_model_config()
    return {
        "main": {
            "label": "主模型",
            "model": runtime_model["model"],
            "apiBase": runtime_model["baseUrl"],
            "protocol": "OpenAI-compatible Chat API",
            "apiBaseSource": runtime_model["baseUrlSource"],
            "modelSource": runtime_model["modelSource"],
        },
        "fallback": {
            "label": "降级模型",
            "model": settings.fallback_model or None,
            "enabled": bool(settings.fallback_model),
        },
        "embedding": {
            "label": "Embedding 模型",
            "model": settings.embedding_model,
            "dimensions": settings.embedding_dim,
            "apiBase": runtime_model["baseUrl"],
            "apiBaseSource": runtime_model["baseUrlSource"],
        },
        "judge": {
            "label": "Ragas 裁判模型",
            "model": runtime_model["model"],
            "apiBase": runtime_model["baseUrl"],
            "inheritsMainApi": runtime_model["apiKeySource"] == "config"
            and runtime_model["baseUrlSource"] == "config",
            "apiBaseSource": runtime_model["baseUrlSource"],
            "modelSource": runtime_model["modelSource"],
        },
        "retrieval": {
            "label": "向量检索",
            "engine": "Milvus",
            "database": settings.milvus_db,
        },
        "framework": {
            "name": "Ragas",
            "version": _package_version("ragas"),
        },
    }


def build_stage_scores(summary: dict[str, dict], threshold: float) -> list[dict]:
    stages = []
    for definition in STAGE_DEFINITIONS:
        values = []
        used_metrics = []
        for metric in definition["metrics"]:
            metric_summary = summary.get(metric)
            average = metric_summary.get("average") if metric_summary else None
            if average is not None:
                values.append(float(average))
                used_metrics.append(metric)
                if definition["id"] == "ranking":
                    break
        score = sum(values) / len(values) if values else None
        stages.append({
            "id": definition["id"],
            "label": definition["label"],
            "description": definition["description"],
            "score": score,
            "status": (
                "not_available"
                if score is None
                else "passed" if score >= threshold else "needs_attention"
            ),
            "metrics": used_metrics,
        })
    return stages


def _build_ragas_runtime(model_config: dict[str, Any] | None = None) -> tuple[Any, Any, dict[str, Any]]:
    judge, embeddings = build_ragas_clients(model_config)
    return judge, embeddings, build_metric_suite(judge, embeddings)


class GoldenDatasetService:
    def __init__(self, root: Path | None = None):
        self._root = root
        self._lock = threading.RLock()

    @property
    def root(self) -> Path:
        return self._root or get_settings().evaluation_results_path / "rag_datasets"

    def initialize(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    def create(
        self,
        *,
        user_id: str,
        name: str,
        filename: str,
        content: bytes,
    ) -> dict:
        dataset_name = (name or Path(filename).stem or "黄金数据集").strip()
        file_type, rows = _raw_dataset_rows(filename, content)
        if not rows:
            raise ValueError("数据集不能为空")
        items = [_normalize_dataset_item(row, index) for index, row in enumerate(rows, 1)]
        dataset_id = uuid.uuid4().hex
        record = {
            "id": dataset_id,
            "userId": user_id,
            "name": dataset_name,
            "fileName": filename,
            "fileType": file_type,
            "itemCount": len(items),
            "status": "valid",
            "validationErrors": [],
            "createdAt": _utc_now(),
            "items": items,
        }
        self._write(record)
        return self._list_item(record)

    def list(self, *, user_id: str) -> list[dict]:
        self.root.mkdir(parents=True, exist_ok=True)
        records = []
        for path in self.root.glob("*.json"):
            record = self._read_path(path)
            if record and record.get("userId") == user_id:
                records.append(self._list_item(record))
        records.sort(key=lambda item: item.get("createdAt") or "", reverse=True)
        return records

    def get(self, dataset_id: str, *, user_id: str) -> dict | None:
        if not _safe_id(dataset_id):
            return None
        record = self._read_path(self.root / f"{dataset_id}.json")
        if not record or record.get("userId") != user_id:
            return None
        return record

    def preview(self, dataset_id: str, *, user_id: str, limit: int, offset: int) -> dict | None:
        record = self.get(dataset_id, user_id=user_id)
        if not record:
            return None
        items = record.get("items", [])
        return {
            "dataset_id": dataset_id,
            "total": len(items),
            "items": items[max(offset, 0): max(offset, 0) + max(min(limit, 100), 1)],
        }

    def delete(self, dataset_id: str, *, user_id: str) -> bool:
        record = self.get(dataset_id, user_id=user_id)
        if not record:
            return False
        with self._lock:
            try:
                (self.root / f"{dataset_id}.json").unlink()
            except FileNotFoundError:
                return False
        return True

    def _list_item(self, record: dict) -> dict:
        return {
            "id": record.get("id"),
            "name": record.get("name"),
            "file_name": record.get("fileName"),
            "file_type": record.get("fileType"),
            "item_count": record.get("itemCount"),
            "status": record.get("status"),
            "validation_errors": record.get("validationErrors", []),
            "created_at": record.get("createdAt"),
        }

    def _read_path(self, path: Path) -> dict | None:
        try:
            with self._lock:
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _write(self, record: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{record['id']}.json"
        temporary = path.with_suffix(".tmp")
        payload = json.dumps(record, ensure_ascii=False, indent=2)
        with self._lock:
            temporary.write_text(payload, encoding="utf-8")
            temporary.replace(path)


class RagEvaluationService:
    def __init__(self, root: Path | None = None):
        self._root = root
        self._lock = threading.RLock()
        self._tasks: dict[str, asyncio.Future] = {}
        self._delete_cancellations: set[str] = set()
        self._cancel_requested: set[str] = set()
        self._worker_local = threading.local()
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="rag-eval",
        )

    @property
    def root(self) -> Path:
        return self._root or get_settings().evaluation_results_path / "rag_runs"

    def initialize(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for path in self.root.glob("*.json"):
            record = self._read_path(path)
            if record and record.get("status") in {"queued", "running"}:
                record["status"] = "queued"
                record["error"] = None
                record["completedAt"] = None
                self._write(record)
                self._schedule(record["id"])

    def metadata(self) -> dict[str, Any]:
        return {
            "models": build_model_snapshot(),
            "metrics": METRIC_DEFINITIONS,
            "stages": [
                {key: value for key, value in stage.items() if key != "metrics"}
                for stage in STAGE_DEFINITIONS
            ],
        }

    async def create(
        self,
        *,
        user_id: str,
        name: str,
        dataset_name: str,
        dataset: dict | list,
        threshold: float,
        model_url: str | None = None,
        model_key: str | None = None,
        model: str | None = None,
    ) -> dict:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("测评名称不能为空")
        encoded_size = len(json.dumps(dataset, ensure_ascii=False).encode("utf-8"))
        if encoded_size > 10 * 1024 * 1024:
            raise ValueError("数据集不能超过 10 MB")
        samples = parse_ragas_dataset(dataset)
        if len(samples) > 1000:
            raise ValueError("单次测评最多支持 1000 条样本")

        normalized_samples = []
        for sample in samples:
            item = asdict(sample)
            item["id"] = item.pop("sample_id")
            normalized_samples.append(item)

        evaluation_id = uuid.uuid4().hex
        references = sum(1 for sample in samples if sample.reference)
        now = _utc_now()
        model_config = build_runtime_model_config(
            model_url=model_url,
            model_key=model_key,
            model=model,
        )
        record = {
            "id": evaluation_id,
            "userId": user_id,
            "name": clean_name,
            "status": "queued",
            "progress": 0,
            "threshold": threshold,
            "createdAt": now,
            "startedAt": None,
            "completedAt": None,
            "error": None,
            "modelConfig": model_config,
            "models": build_model_snapshot(model_config),
            "dataset": {
                "name": dataset_name.strip() or "dataset.json",
                "sampleCount": len(samples),
                "referenceCount": references,
                "referenceCoverage": references / len(samples),
                "sizeBytes": encoded_size,
                "samples": normalized_samples,
            },
            "overallScore": None,
            "stages": build_stage_scores({}, threshold),
            "metricDefinitions": METRIC_DEFINITIONS,
            "report": None,
            "partialCases": [],
        }
        self._write(record)
        self._schedule(evaluation_id)
        return self._list_item(record)

    async def create_from_dataset(
        self,
        *,
        user_id: str,
        name: str,
        dataset: dict,
        rag_endpoint: str,
        metrics: list[str],
        concurrency: int = 5,
        weights: dict[str, float] | None = None,
        threshold: float = 0.7,
        model_url: str | None = None,
        model_key: str | None = None,
        model: str | None = None,
    ) -> dict:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("测评名称不能为空")
        clean_endpoint = (rag_endpoint or DEFAULT_RAG_EVALUATION_ENDPOINT).strip()
        if not clean_endpoint.startswith(("http://", "https://")):
            raise ValueError("RAG 系统端点必须是合法的 http(s) URL")
        if concurrency < 1 or concurrency > 20:
            raise ValueError("并发数必须在 1 到 20 之间")
        selected_metrics = normalize_metric_names(metrics)
        samples = [
            {
                "id": item["id"],
                "user_input": item["question"],
                "reference": item["ground_truth"],
                "reference_contexts": item["contexts"],
                "difficulty": item.get("difficulty") or "",
                "category": item.get("category") or "",
                "question_type": item.get("question_type") or "",
                "source_mode": "endpoint",
            }
            for item in dataset.get("items", [])
        ]
        if not samples:
            raise ValueError("数据集不能为空")

        evaluation_id = uuid.uuid4().hex
        encoded_size = len(json.dumps(samples, ensure_ascii=False).encode("utf-8"))
        now = _utc_now()
        model_config = build_runtime_model_config(
            model_url=model_url,
            model_key=model_key,
            model=model,
        )
        record = {
            "id": evaluation_id,
            "userId": user_id,
            "name": clean_name,
            "status": "queued",
            "progress": 0,
            "threshold": threshold,
            "createdAt": now,
            "startedAt": None,
            "completedAt": None,
            "error": None,
            "modelConfig": model_config,
            "models": build_model_snapshot(model_config),
            "ragEndpoint": clean_endpoint,
            "selectedMetrics": sorted(selected_metrics),
            "concurrency": concurrency,
            "weights": weights or {},
            "dataset": {
                "id": dataset["id"],
                "name": dataset["name"],
                "sampleCount": len(samples),
                "referenceCount": len(samples),
                "referenceCoverage": 1.0,
                "sizeBytes": encoded_size,
                "samples": samples,
            },
            "partialCases": [],
            "overallScore": None,
            "stages": build_stage_scores({}, threshold),
            "metricDefinitions": METRIC_DEFINITIONS,
            "report": None,
        }
        self._write(record)
        self._schedule(evaluation_id)
        return self._list_item(record)

    def list(self, *, user_id: str) -> list[dict]:
        records = []
        self.root.mkdir(parents=True, exist_ok=True)
        for path in self.root.glob("*.json"):
            record = self._read_path(path)
            if record and record.get("userId") == user_id:
                records.append(self._list_item(record))
        records.sort(key=lambda item: item.get("createdAt") or "", reverse=True)
        return records

    def get(self, evaluation_id: str, *, user_id: str) -> dict | None:
        if not _safe_id(evaluation_id):
            return None
        record = self._read_path(self.root / f"{evaluation_id}.json")
        if not record or record.get("userId") != user_id:
            return None
        return self._public_record(record)

    def progress(self, evaluation_id: str, *, user_id: str) -> dict | None:
        record = self.get(evaluation_id, user_id=user_id)
        if not record:
            return None
        total = int(record.get("dataset", {}).get("sampleCount") or 0)
        done = len(record.get("partialCases") or [])
        if record.get("status") == "completed":
            done = total
        return {
            "evaluation_id": evaluation_id,
            "status": record.get("status"),
            "done": done,
            "total": total,
            "percentage": record.get("progress", 0),
            "message": record.get("error") or "evaluating",
        }

    def delete(self, evaluation_id: str, *, user_id: str) -> bool:
        record = self.get(evaluation_id, user_id=user_id)
        if not record:
            return False
        task = self._tasks.get(evaluation_id)
        if task is not None:
            self._delete_cancellations.add(evaluation_id)
            self._cancel_requested.add(evaluation_id)
            task.cancel()
        with self._lock:
            try:
                (self.root / f"{evaluation_id}.json").unlink()
            except FileNotFoundError:
                return False
        return True

    def resume(
        self,
        evaluation_id: str,
        *,
        user_id: str,
        model_url: str | None = None,
        model_key: str | None = None,
        model: str | None = None,
    ) -> dict | None:
        if not _safe_id(evaluation_id):
            return None
        path = self.root / f"{evaluation_id}.json"
        record = self._read_path(path)
        if not record or record.get("userId") != user_id:
            return None
        if record.get("status") in {"queued", "running"}:
            raise ValueError("测评任务正在执行中")
        if record.get("status") == "completed":
            raise ValueError("测评任务已完成，无需继续执行")

        model_config = build_runtime_model_config(
            model_url=model_url,
            model_key=model_key,
            model=model,
        )
        total = int(record.get("dataset", {}).get("sampleCount") or 0)
        done = len(record.get("partialCases") or [])
        record["status"] = "queued"
        record["progress"] = round(done / total * 95) if total else 0
        record["error"] = None
        record["completedAt"] = None
        record["resumedAt"] = _utc_now()
        record["modelConfig"] = model_config
        record["models"] = build_model_snapshot(model_config)
        record["overallScore"] = None
        record["report"] = None
        record["stages"] = build_stage_scores({}, float(record.get("threshold") or 0.7))
        self._write(record)
        self._schedule(evaluation_id)
        return self._list_item(record)

    def export_report(self, evaluation_id: str, *, user_id: str, file_format: str) -> Path | None:
        record = self.get(evaluation_id, user_id=user_id)
        if not record:
            return None
        if record.get("status") != "completed" or not record.get("report"):
            raise ValueError("测评任务尚未完成，不能导出报告")
        exports_root = self.root / "exports"
        exports_root.mkdir(parents=True, exist_ok=True)
        fmt = file_format.lower()
        if fmt in {"xlsx", "excel"}:
            return self._export_xlsx(record, exports_root / f"{evaluation_id}.xlsx")
        if fmt == "pdf":
            return self._export_pdf(record, exports_root / f"{evaluation_id}.pdf")
        raise ValueError("仅支持 PDF / Excel 导出")

    async def wait(self, evaluation_id: str) -> None:
        task = self._tasks.get(evaluation_id)
        if task is not None:
            await task

    def _schedule(self, evaluation_id: str) -> bool:
        existing = self._tasks.get(evaluation_id)
        if existing is not None and not existing.done():
            return True
        if existing is not None:
            self._tasks.pop(evaluation_id, None)
        self._cancel_requested.discard(evaluation_id)
        self._delete_cancellations.discard(evaluation_id)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("RAG 测评 %s 等待事件循环启动后恢复", evaluation_id)
            return False
        task = loop.run_in_executor(
            self._executor,
            self._run_execute_in_thread,
            evaluation_id,
        )
        self._tasks[evaluation_id] = task
        task.add_done_callback(lambda _task: self._tasks.pop(evaluation_id, None))
        logger.info("RAG 测评 %s 已提交到专用后台线程池", evaluation_id)
        return True

    def _run_execute_in_thread(self, evaluation_id: str) -> None:
        asyncio.run(self._execute(evaluation_id))

    def _ensure_not_cancelled(self, evaluation_id: str) -> None:
        if evaluation_id in self._cancel_requested:
            raise asyncio.CancelledError

    def _sample_worker_count(self, record: dict, total: int) -> int:
        if total <= 0:
            return 1
        concurrency = int(record.get("concurrency") or 5)
        return max(1, min(concurrency, total, 20))

    def _runtime_record(self, record: dict) -> dict[str, Any]:
        return {
            "id": record["id"],
            "threshold": record["threshold"],
            "ragEndpoint": record.get("ragEndpoint"),
            "selectedMetrics": record.get("selectedMetrics"),
            "modelConfig": record.get("modelConfig") or {},
            "models": {
                "judge": {
                    "model": record.get("models", {}).get("judge", {}).get("model"),
                }
            },
        }

    def _metric_suite_for_worker(self, runtime_record: dict) -> dict[str, Any]:
        cache_key = json.dumps(
            {
                "modelConfig": runtime_record.get("modelConfig") or {},
                "selectedMetrics": runtime_record.get("selectedMetrics") or [],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        if getattr(self._worker_local, "metric_key", None) != cache_key:
            _, _, metric_suite = _build_ragas_runtime(_runner_model_config(runtime_record))
            self._worker_local.metric_key = cache_key
            self._worker_local.metric_suite = metric_suite
        return self._worker_local.metric_suite

    def _run_dataset_sample_worker(
        self,
        runtime_record: dict,
        sample_payload: dict[str, Any],
        index: int,
        total: int,
    ) -> tuple[str, dict]:
        return asyncio.run(
            self._evaluate_dataset_sample_worker(
                runtime_record,
                sample_payload,
                index,
                total,
            )
        )

    async def _evaluate_dataset_sample_worker(
        self,
        runtime_record: dict,
        sample_payload: dict[str, Any],
        index: int,
        total: int,
    ) -> tuple[str, dict]:
        evaluation_id = runtime_record["id"]
        self._ensure_not_cancelled(evaluation_id)
        sample = RagEvaluationSample(**sample_payload)
        logger.info(
            "RAG 测评执行当前数据 evaluation=%s 数据=%s",
            evaluation_id,
            _sample_log_payload(sample, index=index, total=total),
        )
        completed = await complete_sample(
            sample,
            _runner_model_config(runtime_record),
            log_context={"evaluation_id": evaluation_id},
        )
        self._ensure_not_cancelled(evaluation_id)
        metrics = self._metric_suite_for_worker(runtime_record)
        case = await evaluate_sample(
            completed,
            metrics,
            runtime_record["threshold"],
            runtime_log_context={
                "evaluation_id": evaluation_id,
                "judge_model": runtime_record.get("models", {}).get("judge", {}).get("model"),
            },
        )
        self._ensure_not_cancelled(evaluation_id)
        return sample.sample_id, case

    def _run_endpoint_sample_worker(
        self,
        runtime_record: dict,
        sample_payload: dict[str, Any],
        index: int,
        total: int,
        selected_metrics: set[str],
    ) -> tuple[str, dict]:
        return asyncio.run(
            self._evaluate_endpoint_sample_worker(
                runtime_record,
                sample_payload,
                index,
                total,
                selected_metrics,
            )
        )

    async def _evaluate_endpoint_sample_worker(
        self,
        runtime_record: dict,
        sample_payload: dict[str, Any],
        index: int,
        total: int,
        selected_metrics: set[str],
    ) -> tuple[str, dict]:
        import httpx

        evaluation_id = runtime_record["id"]
        self._ensure_not_cancelled(evaluation_id)
        sample = RagEvaluationSample(**sample_payload)
        logger.info(
            "RAG 测评执行当前数据 evaluation=%s 数据=%s",
            evaluation_id,
            _sample_log_payload(sample, index=index, total=total),
        )
        logger.info(
            "RAG 测评RAG请求 evaluation=%s sample=%s 参数=%s",
            evaluation_id,
            sample.sample_id,
            {
                "endpoint": _url_path(runtime_record["ragEndpoint"]),
                "question": _log_text(sample.user_input),
            },
        )
        timeout = get_settings().external_operation_timeout_seconds
        async with httpx.AsyncClient(timeout=timeout) as client:
            answer, contexts = await self._call_rag_endpoint(
                client,
                runtime_record["ragEndpoint"],
                sample.user_input,
            )
        self._ensure_not_cancelled(evaluation_id)
        logger.info(
            "RAG 测评RAG响应 evaluation=%s sample=%s 结果=%s",
            evaluation_id,
            sample.sample_id,
            {
                "answer": _log_text(answer),
                "retrieved_contexts": _log_contexts(contexts),
            },
        )
        sample.response = answer
        sample.retrieved_contexts = contexts
        sample.source_mode = "endpoint"
        metrics = self._metric_suite_for_worker(runtime_record)
        result = await evaluate_sample(
            sample,
            metrics,
            runtime_record["threshold"],
            selected_metrics=selected_metrics,
            runtime_log_context={
                "evaluation_id": evaluation_id,
                "judge_model": runtime_record.get("models", {}).get("judge", {}).get("model"),
            },
        )
        self._ensure_not_cancelled(evaluation_id)
        result["difficulty"] = sample.difficulty or None
        result["category"] = sample.category or None
        result["question_type"] = sample.question_type or None
        result["reference_contexts"] = sample.reference_contexts
        return sample.sample_id, result

    def _public_record(self, record: dict) -> dict:
        public = json.loads(json.dumps(record, ensure_ascii=False))
        model_config = public.get("modelConfig")
        if isinstance(model_config, dict):
            has_api_key = bool(model_config.get("apiKey"))
            model_config["apiKey"] = ""
            model_config["apiKeyConfigured"] = has_api_key
        return public

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        self._cancel_requested.update(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def _execute(self, evaluation_id: str) -> None:
        record = self._read_path(self.root / f"{evaluation_id}.json")
        if not record:
            return
        try:
            self._ensure_not_cancelled(evaluation_id)
            record["status"] = "running"
            record["startedAt"] = record.get("startedAt") or _utc_now()
            record["resumedAt"] = _utc_now() if record.get("partialCases") else None
            record["progress"] = max(int(record.get("progress") or 0), 2)
            record["error"] = None
            self._write(record)
            logger.info(
                "RAG 测评开始 evaluation=%s name=%s mode=%s 参数=%s",
                evaluation_id,
                record.get("name"),
                "endpoint" if record.get("ragEndpoint") else "dataset",
                {
                    "sample_count": record.get("dataset", {}).get("sampleCount"),
                    "completed_count": len(record.get("partialCases") or []),
                    "selected_metrics": record.get("selectedMetrics") or list(METRIC_DEFINITIONS),
                    "judge_model": record.get("models", {}).get("judge", {}).get("model"),
                    "concurrency": record.get("concurrency"),
                    "threshold": record.get("threshold"),
                    "rag_endpoint": _url_path(record.get("ragEndpoint") or ""),
                },
            )

            if record.get("ragEndpoint"):
                await self._execute_endpoint(record)
                return

            samples = parse_ragas_dataset({"samples": record["dataset"]["samples"]})
            cases_by_id = {
                str(case.get("id")): case
                for case in record.get("partialCases", [])
                if case.get("id") is not None
            }
            total = len(samples)
            runtime_record = self._runtime_record(record)
            worker_count = self._sample_worker_count(record, total)
            logger.info(
                "RAG 测评样本并发启动 evaluation=%s workers=%d total=%d",
                evaluation_id,
                worker_count,
                total,
            )
            futures = {}
            executor = ThreadPoolExecutor(
                max_workers=worker_count,
                thread_name_prefix=f"rag-eval-sample-{evaluation_id[:8]}",
            )
            for index, sample in enumerate(samples, 1):
                self._ensure_not_cancelled(evaluation_id)
                if sample.sample_id in cases_by_id:
                    logger.info(
                        "RAG 测评跳过已完成数据 evaluation=%s 数据=%s",
                        evaluation_id,
                        _sample_log_payload(sample, index=index, total=total),
                    )
                    continue
                futures[
                    executor.submit(
                        self._run_dataset_sample_worker,
                        runtime_record,
                        asdict(sample),
                        index,
                        total,
                    )
                ] = sample.sample_id

            try:
                for future in as_completed(futures):
                    self._ensure_not_cancelled(evaluation_id)
                    sample_id, case = future.result()
                    cases_by_id[sample_id] = case
                    ordered_cases = [
                        cases_by_id[item.sample_id]
                        for item in samples
                        if item.sample_id in cases_by_id
                    ]
                    record["partialCases"] = ordered_cases
                    record["progress"] = round(len(ordered_cases) / len(samples) * 95)
                    self._ensure_not_cancelled(evaluation_id)
                    self._write(record)
            finally:
                executor.shutdown(
                    wait=evaluation_id not in self._cancel_requested,
                    cancel_futures=True,
                )

            self._ensure_not_cancelled(evaluation_id)
            cases = [
                cases_by_id[sample.sample_id]
                for sample in samples
                if sample.sample_id in cases_by_id
            ]
            self._complete_record(record, cases)
        except asyncio.CancelledError:
            if evaluation_id in self._delete_cancellations:
                self._delete_cancellations.discard(evaluation_id)
                raise
            record["status"] = "queued"
            record["error"] = "服务关闭暂停了本次测评，重启后将从断点继续"
            record["completedAt"] = None
            self._write(record)
            raise
        except Exception as exc:
            logger.exception("RAG 测评 %s 执行失败", evaluation_id)
            record["status"] = "failed"
            record["error"] = f"{type(exc).__name__}: {exc}"
            record["completedAt"] = _utc_now()
            self._write(record)

    async def _execute_endpoint(self, record: dict) -> None:
        evaluation_id = record["id"]
        samples = parse_ragas_dataset({"samples": record["dataset"]["samples"]})
        selected_metrics = set(record.get("selectedMetrics") or METRIC_DEFINITIONS)
        cases_by_id = {
            str(case.get("id")): case
            for case in record.get("partialCases", [])
            if case.get("id") is not None
        }
        total = len(samples)
        runtime_record = self._runtime_record(record)
        worker_count = self._sample_worker_count(record, total)
        logger.info(
            "RAG 测评样本并发启动 evaluation=%s workers=%d total=%d",
            evaluation_id,
            worker_count,
            total,
        )
        futures = {}
        executor = ThreadPoolExecutor(
            max_workers=worker_count,
            thread_name_prefix=f"rag-eval-sample-{evaluation_id[:8]}",
        )
        for index, sample in enumerate(samples, 1):
            self._ensure_not_cancelled(evaluation_id)
            if sample.sample_id in cases_by_id:
                logger.info(
                    "RAG 测评跳过已完成数据 evaluation=%s 数据=%s",
                    record["id"],
                    _sample_log_payload(sample, index=index, total=total),
                )
                continue
            futures[
                executor.submit(
                    self._run_endpoint_sample_worker,
                    runtime_record,
                    asdict(sample),
                    index,
                    total,
                    selected_metrics,
                )
            ] = sample.sample_id

        try:
            for future in as_completed(futures):
                self._ensure_not_cancelled(evaluation_id)
                sample_id, case = future.result()
                cases_by_id[sample_id] = case
                ordered_cases = [
                    cases_by_id[sample.sample_id]
                    for sample in samples
                    if sample.sample_id in cases_by_id
                ]
                record["partialCases"] = ordered_cases
                record["progress"] = round(len(ordered_cases) / total * 95)
                self._ensure_not_cancelled(evaluation_id)
                self._write(record)
        finally:
            executor.shutdown(
                wait=evaluation_id not in self._cancel_requested,
                cancel_futures=True,
            )

        self._ensure_not_cancelled(evaluation_id)
        cases = [
            cases_by_id[sample.sample_id]
            for sample in samples
            if sample.sample_id in cases_by_id
        ]
        self._complete_record(record, cases)

    async def _call_rag_endpoint(
        self,
        client: Any,
        endpoint: str,
        question: str,
    ) -> tuple[str, list[str]]:
        response = await client.post(
            endpoint,
            json={"question": question, "messages": []},
            headers={"Accept": "application/json, text/event-stream"},
        )
        response.raise_for_status()
        raw_body = response.text.strip()
        if not raw_body:
            raise ValueError("RAG endpoint 返回空响应，请检查端点 URL 和服务日志")
        content_type = response.headers.get("content-type", "").lower()
        if "text/event-stream" in content_type or raw_body.startswith("data:"):
            payload = _parse_sse_payload(raw_body)
        else:
            try:
                payload = response.json()
            except json.JSONDecodeError as exc:
                preview = raw_body[:160].replace("\n", " ")
                raise ValueError(
                    "RAG endpoint 需返回 JSON 或 SSE；"
                    f"当前响应无法解析，Content-Type={content_type or 'unknown'}，响应片段={preview!r}"
                ) from exc
        if not isinstance(payload, dict):
            raise ValueError("RAG endpoint 响应必须是对象，或 SSE complete 事件对象")
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            payload = payload["data"]
        answer = str(
            payload.get("answer")
            or payload.get("response")
            or payload.get("output")
            or payload.get("content")
            or ""
        ).strip()
        contexts = _contexts_from_cell(
            payload.get("contexts")
            or payload.get("retrieved_contexts")
            or payload.get("retrieval_context")
            or payload.get("sources")
        )
        if not answer:
            raise ValueError("RAG endpoint 响应缺少 answer/response/output 字段")
        if not contexts:
            raise ValueError("RAG endpoint 响应缺少 contexts/retrieved_contexts 字段")
        return answer, contexts

    def _complete_record(self, record: dict, cases: list[dict]) -> None:
        report = build_report(
            cases=cases,
            dataset_path=record["dataset"]["name"],
            threshold=record["threshold"],
            judge_model=record["models"]["judge"]["model"],
            ragas_version=record["models"]["framework"]["version"],
        )
        summary = report["summary"]
        scores = [
            item["average"]
            for metric, item in summary.items()
            if item.get("average") is not None
            and metric in set(record.get("selectedMetrics") or summary)
        ]
        if not scores:
            message = (
                "所有 Ragas 指标均执行失败，"
                "请检查裁判模型、RAG 端点和数据集"
            )
            raise RuntimeError(message)
        record["report"] = report
        record["partialCases"] = cases
        record["stages"] = build_stage_scores(summary, record["threshold"])
        record["overallScore"] = self._weighted_overall(summary, record.get("weights") or {})
        record["status"] = "completed"
        record["progress"] = 100
        record["completedAt"] = _utc_now()
        self._write(record)

    def _weighted_overall(
        self,
        summary: dict[str, dict],
        weights: dict[str, float],
    ) -> float | None:
        weighted_sum = 0.0
        weight_sum = 0.0
        for metric, item in summary.items():
            score = item.get("average")
            if score is None:
                continue
            public_name = "answer_correctness" if metric == "factual_correctness" else metric
            weight = float(weights.get(metric, weights.get(public_name, 1.0)))
            if weight <= 0:
                continue
            weighted_sum += float(score) * weight
            weight_sum += weight
        return weighted_sum / weight_sum if weight_sum else None

    def _export_xlsx(self, record: dict, path: Path) -> Path:
        try:
            from openpyxl import Workbook
        except ImportError as exc:
            raise ValueError("导出 Excel 需要安装 openpyxl") from exc
        workbook = Workbook()
        summary_sheet = workbook.active
        summary_sheet.title = "Summary"
        summary_sheet.append(["Task ID", record["id"]])
        summary_sheet.append(["Task Name", record["name"]])
        summary_sheet.append(["Dataset", record["dataset"]["name"]])
        summary_sheet.append(["Status", record["status"]])
        summary_sheet.append(["Overall Score", record.get("overallScore")])
        summary_sheet.append([])
        summary_sheet.append(["Metric", "Average", "Passed", "Successful Cases", "Failed Cases"])
        for metric, item in record["report"]["summary"].items():
            summary_sheet.append([
                metric,
                item.get("average"),
                item.get("passed"),
                item.get("successful_cases"),
                item.get("failed_cases"),
            ])

        details_sheet = workbook.create_sheet("Details")
        metric_names = sorted(record["report"]["summary"])
        details_sheet.append([
            "id", "question", "ground_truth", "rag_answer", "contexts", *metric_names
        ])
        for case in record["report"]["cases"]:
            details_sheet.append([
                case.get("id"),
                case.get("user_input"),
                case.get("reference"),
                case.get("response"),
                "\n\n".join(case.get("retrieved_contexts") or []),
                *[
                    (case.get("metrics", {}).get(metric) or {}).get("score")
                    for metric in metric_names
                ],
            ])

        suggestions_sheet = workbook.create_sheet("Suggestions")
        suggestions_sheet.append(["Metric", "Score", "Priority", "Owner", "Idea", "Actions"])
        for item in record["report"].get("optimization_plan", []):
            suggestions_sheet.append([
                item.get("metric"),
                item.get("score"),
                item.get("priority"),
                item.get("owner"),
                item.get("idea"),
                "\n".join(item.get("actions") or []),
            ])
        workbook.save(path)
        return path

    def _export_pdf(self, record: dict, path: Path) -> Path:
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas
        except ImportError as exc:
            raise ValueError("导出 PDF 需要安装 reportlab") from exc
        pdf = canvas.Canvas(str(path), pagesize=A4)
        width, height = A4
        y = height - 48
        pdf.setFont("Helvetica-Bold", 14)
        pdf.drawString(48, y, f"RAGAS Evaluation Report: {record['name']}")
        y -= 28
        pdf.setFont("Helvetica", 10)
        for label, value in (
            ("Task ID", record["id"]),
            ("Dataset", record["dataset"]["name"]),
            ("Status", record["status"]),
            (
                "Overall Score",
                f"{record.get('overallScore'):.4f}"
                if record.get("overallScore") is not None
                else "N/A",
            ),
        ):
            pdf.drawString(48, y, f"{label}: {value}")
            y -= 16
        y -= 8
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(48, y, "Metric Summary")
        y -= 18
        pdf.setFont("Helvetica", 9)
        for metric, item in record["report"]["summary"].items():
            score = item.get("average")
            line = f"{metric}: {score:.4f}" if score is not None else f"{metric}: N/A"
            pdf.drawString(56, y, line)
            y -= 14
            if y < 72:
                pdf.showPage()
                y = height - 48
                pdf.setFont("Helvetica", 9)
        y -= 10
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(48, y, "Optimization Suggestions")
        y -= 18
        pdf.setFont("Helvetica", 9)
        for item in record["report"].get("optimization_plan", [])[:12]:
            score = item.get("score")
            score_text = f"{score:.4f}" if score is not None else "N/A"
            pdf.drawString(56, y, f"{item.get('metric')}: {score_text} - {item.get('owner')}")
            y -= 14
            for action in (item.get("actions") or [])[:2]:
                pdf.drawString(70, y, f"- {action[:95]}")
                y -= 12
                if y < 72:
                    pdf.showPage()
                    y = height - 48
                    pdf.setFont("Helvetica", 9)
        pdf.save()
        return path

    def _list_item(self, record: dict) -> dict:
        return {
            key: record.get(key)
            for key in (
                "id", "name", "status", "progress", "threshold", "createdAt",
                "startedAt", "completedAt", "error", "models", "overallScore", "stages",
            )
        } | {
            "dataset": {
                key: record["dataset"].get(key)
                for key in (
                    "name", "sampleCount", "referenceCount", "referenceCoverage", "sizeBytes",
                )
            }
        }

    def _read_path(self, path: Path) -> dict | None:
        try:
            with self._lock:
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _write(self, record: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{record['id']}.json"
        temporary = path.with_suffix(".tmp")
        payload = json.dumps(record, ensure_ascii=False, indent=2)
        with self._lock:
            temporary.write_text(payload, encoding="utf-8")
            temporary.replace(path)


golden_dataset_service = GoldenDatasetService()
rag_evaluation_service = RagEvaluationService()
