"""Persistent background execution for Ragas evaluations."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from app.config.settings import get_settings
from app.evaluation.ragas_advice import METRIC_DEFINITIONS
from app.evaluation.ragas_runner import (
    build_metric_suite,
    build_ragas_clients,
    build_report,
    complete_sample,
    evaluate_sample,
    parse_ragas_dataset,
)


logger = logging.getLogger("apis")
FINAL_STATUSES = {"completed", "failed"}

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


def build_model_snapshot() -> dict[str, Any]:
    settings = get_settings()
    return {
        "main": {
            "label": "主模型",
            "model": settings.llm_model,
            "apiBase": settings.llm_base_url,
            "protocol": "OpenAI-compatible Chat API",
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
            "apiBase": settings.llm_base_url,
        },
        "judge": {
            "label": "Ragas 裁判模型",
            "model": settings.resolved_ragas_judge_model,
            "apiBase": settings.llm_base_url,
            "inheritsMainApi": True,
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


class RagEvaluationService:
    def __init__(self, root: Path | None = None):
        self._root = root
        self._lock = threading.RLock()
        self._tasks: dict[str, asyncio.Task] = {}

    @property
    def root(self) -> Path:
        return self._root or get_settings().evaluation_results_path / "rag_runs"

    def initialize(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for path in self.root.glob("*.json"):
            record = self._read_path(path)
            if record and record.get("status") in {"queued", "running"}:
                record["status"] = "failed"
                record["error"] = "服务重启中断了本次测评，请重新创建测评"
                record["completedAt"] = _utc_now()
                self._write(record)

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
            "models": build_model_snapshot(),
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
        }
        self._write(record)
        task = asyncio.create_task(self._execute(evaluation_id), name=f"rag-eval-{evaluation_id}")
        self._tasks[evaluation_id] = task
        task.add_done_callback(lambda _task: self._tasks.pop(evaluation_id, None))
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
        if not evaluation_id.isalnum():
            return None
        record = self._read_path(self.root / f"{evaluation_id}.json")
        if not record or record.get("userId") != user_id:
            return None
        return record

    async def wait(self, evaluation_id: str) -> None:
        task = self._tasks.get(evaluation_id)
        if task is not None:
            await task

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def _execute(self, evaluation_id: str) -> None:
        record = self._read_path(self.root / f"{evaluation_id}.json")
        if not record:
            return
        try:
            record["status"] = "running"
            record["startedAt"] = _utc_now()
            record["progress"] = 2
            self._write(record)

            samples = parse_ragas_dataset({"samples": record["dataset"]["samples"]})
            judge, embeddings = build_ragas_clients()
            metrics = build_metric_suite(judge, embeddings)
            cases = []
            for index, sample in enumerate(samples, 1):
                completed = await complete_sample(sample)
                cases.append(await evaluate_sample(completed, metrics, record["threshold"]))
                record["progress"] = round(index / len(samples) * 95)
                self._write(record)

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
                for item in summary.values()
                if item.get("average") is not None
            ]
            if not scores:
                raise RuntimeError("所有 Ragas 指标均执行失败，请检查裁判模型和数据集")
            record["report"] = report
            record["stages"] = build_stage_scores(summary, record["threshold"])
            record["overallScore"] = sum(scores) / len(scores) if scores else None
            record["status"] = "completed"
            record["progress"] = 100
            record["completedAt"] = _utc_now()
            self._write(record)
        except asyncio.CancelledError:
            record["status"] = "failed"
            record["error"] = "服务关闭中断了本次测评"
            record["completedAt"] = _utc_now()
            self._write(record)
            raise
        except Exception as exc:
            logger.exception("RAG 测评 %s 执行失败", evaluation_id)
            record["status"] = "failed"
            record["error"] = f"{type(exc).__name__}: {exc}"
            record["completedAt"] = _utc_now()
            self._write(record)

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


rag_evaluation_service = RagEvaluationService()
