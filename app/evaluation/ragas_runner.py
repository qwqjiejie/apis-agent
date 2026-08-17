"""Ragas evaluation runner and report generation."""

from __future__ import annotations

import asyncio
import json
import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.evaluation.ragas_advice import METRIC_DEFINITIONS, build_metric_advice


logger = logging.getLogger("apis")
LOG_TEXT_LIMIT = 1200
LOG_CONTEXT_PREVIEW_LIMIT = 3
LOG_CONTEXT_TEXT_LIMIT = 320
DEFAULT_METRIC_TIMEOUT_SECONDS = 60.0
DEFAULT_RAGAS_JUDGE_SYSTEM_PROMPT = """你是 RAGAS 测评裁判。
所有回复必须严格遵守调用方提供的 JSON Schema，只输出合法 JSON，不要输出 Markdown、解释、前后缀或思考过程。
若 Schema 包含 reason 字段，reason 必须是一句话，尽量不超过 30 个汉字。
若 Schema 包含 score 字段，请仅输出如下 JSON，不要输出任何其他内容：{"reason":"一句话理由","score":0.0}。
score 必须是 0.0 到 1.0 的数字。
若 Schema 需要 statements、claims、classifications、verdict、attributed 或 noncommittal 等字段，只输出这些必需字段对应的紧凑 JSON，列表只保留必要项目，reason 仍保持一句话。"""

GENERATION_PROMPT = """请仅根据给定上下文回答问题。上下文不足时明确说明无法确定。

问题：{question}

上下文：
{context}

回答："""


@dataclass
class RagEvaluationSample:
    sample_id: str
    user_input: str
    response: str = ""
    retrieved_contexts: list[str] = field(default_factory=list)
    reference: str = ""
    reference_contexts: list[str] = field(default_factory=list)
    difficulty: str = ""
    category: str = ""
    question_type: str = ""
    file_id: str = ""
    full_text: str = ""
    source_mode: str = "precomputed"


def _short_text(value: Any, limit: int = LOG_TEXT_LIMIT) -> str:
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


def _summarize_contexts(contexts: list[str]) -> dict[str, Any]:
    return {
        "count": len(contexts),
        "total_chars": sum(len(item) for item in contexts),
        "preview": [
            _short_text(item, LOG_CONTEXT_TEXT_LIMIT)
            for item in contexts[:LOG_CONTEXT_PREVIEW_LIMIT]
        ],
    }


def _summarize_metric_kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for key, value in kwargs.items():
        if key.endswith("contexts") and isinstance(value, list):
            summary[key] = _summarize_contexts(value)
        else:
            summary[key] = _short_text(value)
    return summary


def _metric_timeout_seconds() -> float:
    try:
        from app.config.settings import get_settings

        settings = get_settings()
        timeout = float(
            getattr(settings, "ragas_metric_timeout_seconds", 0)
            or settings.external_operation_timeout_seconds
        )
    except Exception:
        timeout = DEFAULT_METRIC_TIMEOUT_SECONDS
    return max(1.0, timeout)


def _ragas_judge_model_kwargs(settings: Any) -> dict[str, Any]:
    max_tokens = int(getattr(settings, "ragas_judge_max_tokens", 512) or 512)
    kwargs: dict[str, Any] = {
        "temperature": 0,
        "max_tokens": max(64, max_tokens),
        "system_prompt": (
            getattr(settings, "ragas_judge_system_prompt", "")
            or DEFAULT_RAGAS_JUDGE_SYSTEM_PROMPT
        ),
    }
    if bool(getattr(settings, "ragas_judge_disable_thinking", False)):
        kwargs["extra_body"] = {"enable_thinking": False}
    return kwargs


def _non_empty_strings(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{field_name} 必须是字符串数组")
    return [item.strip() for item in value if item.strip()]


def load_ragas_dataset(path: Path) -> list[RagEvaluationSample]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    return parse_ragas_dataset(payload)


def parse_ragas_dataset(payload: Any) -> list[RagEvaluationSample]:
    """Validate and normalize a JSON-compatible RAG evaluation dataset."""

    if isinstance(payload, list):
        raw_samples = payload
    elif isinstance(payload, dict):
        raw_samples = payload.get("samples", payload.get("goldens"))
    else:
        raw_samples = None
    if not isinstance(raw_samples, list) or not raw_samples:
        raise ValueError("数据集必须是非空数组，或包含非空 samples/goldens 数组")

    samples = []
    for index, raw in enumerate(raw_samples, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"第 {index} 条样本必须是对象")
        question = str(
            raw.get("user_input") or raw.get("question") or raw.get("input") or ""
        ).strip()
        if not question:
            raise ValueError(f"第 {index} 条样本缺少 user_input/question/input")
        contexts = _non_empty_strings(
            raw.get("retrieved_contexts", raw.get("retrieval_context", raw.get("contexts"))),
            "retrieved_contexts",
        )
        response = str(raw.get("response") or raw.get("actual_output") or "").strip()
        source_mode = "precomputed" if response and contexts else "pipeline"
        samples.append(
            RagEvaluationSample(
                sample_id=str(raw.get("id") or f"sample-{index:04d}"),
                user_input=question,
                response=response,
                retrieved_contexts=contexts,
                reference=str(
                    raw.get("reference")
                    or raw.get("expected_output")
                    or raw.get("ground_truth")
                    or ""
                ).strip(),
                reference_contexts=_non_empty_strings(
                    raw.get("reference_contexts"), "reference_contexts"
                ),
                difficulty=str(raw.get("difficulty") or "").strip(),
                category=str(raw.get("category") or "").strip(),
                question_type=str(raw.get("question_type") or "").strip(),
                file_id=str(raw.get("file_id") or "").strip(),
                full_text=str(raw.get("full_text") or "").strip(),
                source_mode=source_mode,
            )
        )
    return samples


async def complete_sample(
    sample: RagEvaluationSample,
    model_config: dict[str, Any] | None = None,
    log_context: dict[str, Any] | None = None,
) -> RagEvaluationSample:
    """Fill missing retrieval contexts and response through the real RAG path."""
    if not sample.retrieved_contexts:
        if not sample.file_id:
            raise ValueError(
                f"{sample.sample_id} 缺少 retrieved_contexts；运行真实检索时必须提供 file_id"
            )
        from app.modules.documents.retrieval import _get_pipeline

        retrieved = await _get_pipeline().retrieve(sample.user_input, sample.file_id)
        sample.retrieved_contexts = [item["text"] for item in retrieved if item.get("text")]
        if sample.full_text:
            sample.retrieved_contexts.append(sample.full_text[:4000])
        logger.info(
            "RAG 测评检索结果 evaluation=%s sample=%s 参数=%s 结果=%s",
            (log_context or {}).get("evaluation_id"),
            sample.sample_id,
            {
                "file_id": sample.file_id,
                "question": _short_text(sample.user_input),
                "full_text_chars": len(sample.full_text or ""),
            },
            _summarize_contexts(sample.retrieved_contexts),
        )

    if not sample.retrieved_contexts:
        raise ValueError(f"{sample.sample_id} 未检索到上下文，无法执行生成质量评估")

    if not sample.response:
        from app.common.llm import _create_raw_llm
        from app.common.streaming import extract_text_content

        context = "\n\n".join(
            f"[{index}] {text}" for index, text in enumerate(sample.retrieved_contexts, 1)
        )
        runtime_model = model_config or {}
        logger.info(
            "RAG 测评主LLM请求 evaluation=%s sample=%s 参数=%s",
            (log_context or {}).get("evaluation_id"),
            sample.sample_id,
            {
                "model": runtime_model.get("model") or "config_default",
                "question": _short_text(sample.user_input),
                "contexts": _summarize_contexts(sample.retrieved_contexts),
                "prompt_chars": len(
                    GENERATION_PROMPT.format(question=sample.user_input, context=context)
                ),
            },
        )
        result = await _create_raw_llm(
            model=runtime_model.get("model"),
            api_key=runtime_model.get("api_key"),
            base_url=runtime_model.get("base_url"),
        ).ainvoke(
            GENERATION_PROMPT.format(question=sample.user_input, context=context)
        )
        content = result.content if hasattr(result, "content") else result
        sample.response = extract_text_content(content) or str(content)
        logger.info(
            "RAG 测评主LLM结果 evaluation=%s sample=%s 结果=%s",
            (log_context or {}).get("evaluation_id"),
            sample.sample_id,
            _short_text(sample.response),
        )
    return sample


def build_ragas_clients(model_config: dict[str, Any] | None = None):
    from openai import AsyncOpenAI

    from app.config.settings import get_settings
    from app.evaluation.ragas_compat import prepare_ragas_imports

    prepare_ragas_imports()
    from ragas.embeddings.base import embedding_factory
    from ragas.llms import llm_factory

    settings = get_settings()
    runtime_model = model_config or {}
    client_options = {
        "api_key": runtime_model.get("api_key") or settings.llm_api_key,
        "base_url": runtime_model.get("base_url") or settings.llm_base_url,
        "timeout": settings.external_operation_timeout_seconds,
        "max_retries": settings.external_retry_attempts,
    }
    embedding_client_options = {
        "api_key": settings.resolved_embedding_api_key,
        "base_url": settings.resolved_embedding_base_url,
        "timeout": settings.external_operation_timeout_seconds,
        "max_retries": settings.external_retry_attempts,
    }
    judge = llm_factory(
        runtime_model.get("model") or settings.resolved_ragas_judge_model,
        provider="openai",
        client=AsyncOpenAI(**client_options),
        **_ragas_judge_model_kwargs(settings),
    )
    embeddings = embedding_factory(
        "openai",
        model=settings.embedding_model,
        client=AsyncOpenAI(**embedding_client_options),
    )
    return judge, embeddings


def build_metric_suite(judge, embeddings) -> dict[str, Any]:
    from app.evaluation.ragas_compat import prepare_ragas_imports

    prepare_ragas_imports()
    from ragas.metrics.collections import (
        AnswerRelevancy,
        ContextPrecisionWithReference,
        ContextPrecisionWithoutReference,
        ContextRecall,
        FactualCorrectness,
        Faithfulness,
    )

    return {
        "faithfulness": Faithfulness(llm=judge),
        "answer_relevancy": AnswerRelevancy(llm=judge, embeddings=embeddings),
        "context_precision_without_reference": ContextPrecisionWithoutReference(llm=judge),
        "context_precision_with_reference": ContextPrecisionWithReference(llm=judge),
        "context_recall": ContextRecall(llm=judge),
        "factual_correctness": FactualCorrectness(llm=judge),
    }


async def evaluate_sample(
    sample: RagEvaluationSample,
    metrics: dict[str, Any],
    threshold: float,
    selected_metrics: set[str] | None = None,
    runtime_log_context: dict[str, Any] | None = None,
) -> dict:
    calls = {
        "faithfulness": {
            "user_input": sample.user_input,
            "response": sample.response,
            "retrieved_contexts": sample.retrieved_contexts,
        },
        "answer_relevancy": {
            "user_input": sample.user_input,
            "response": sample.response,
        },
        "context_precision_without_reference": {
            "user_input": sample.user_input,
            "response": sample.response,
            "retrieved_contexts": sample.retrieved_contexts,
        },
    }
    if sample.reference:
        calls.update(
            {
                "context_precision_with_reference": {
                    "user_input": sample.user_input,
                    "reference": sample.reference,
                    "retrieved_contexts": sample.retrieved_contexts,
                },
                "context_recall": {
                    "user_input": sample.user_input,
                    "reference": sample.reference,
                    "retrieved_contexts": sample.retrieved_contexts,
                },
                "factual_correctness": {
                    "response": sample.response,
                    "reference": sample.reference,
                },
            }
        )

    if selected_metrics is None:
        metric_calls = calls
    else:
        metric_calls = {name: kwargs for name, kwargs in calls.items() if name in selected_metrics}

    log_context = runtime_log_context or {}
    metric_timeout = _metric_timeout_seconds()

    async def _score_one(name: str, kwargs: dict) -> tuple[str, dict]:
        logger.info(
            "RAG 测评LLM请求 evaluation=%s sample=%s metric=%s 参数=%s",
            log_context.get("evaluation_id"),
            sample.sample_id,
            name,
            {
                "judge_model": log_context.get("judge_model") or "config_default",
                "threshold": threshold,
                "timeout_seconds": metric_timeout,
                **_summarize_metric_kwargs(kwargs),
            },
        )
        try:
            raw_result = await asyncio.wait_for(
                metrics[name].ascore(**kwargs),
                timeout=metric_timeout,
            )
            score = float(raw_result.value)
            if not math.isfinite(score):
                raise ValueError(f"Ragas 返回非有限分数: {score}")
            result = {
                "score": score,
                "passed": score >= threshold,
                "reason": raw_result.reason,
                "optimization": build_metric_advice(name, score, threshold),
            }
            logger.info(
                "RAG 测评LLM结果 evaluation=%s sample=%s metric=%s 结果=%s",
                log_context.get("evaluation_id"),
                sample.sample_id,
                name,
                {
                    "score": score,
                    "passed": score >= threshold,
                    "reason": _short_text(raw_result.reason),
                },
            )
            return name, result
        except TimeoutError:
            reason = f"TimeoutError: Ragas 指标计算超过 {metric_timeout:.1f} 秒"
            logger.warning(
                "RAG 测评LLM失败 evaluation=%s sample=%s metric=%s 结果=%s",
                log_context.get("evaluation_id"),
                sample.sample_id,
                name,
                {"error": reason},
            )
            return name, {
                "score": None,
                "passed": False,
                "reason": reason,
                "optimization": build_metric_advice(name, 0.0, threshold),
            }
        except Exception as exc:
            logger.warning(
                "RAG 测评LLM失败 evaluation=%s sample=%s metric=%s 结果=%s",
                log_context.get("evaluation_id"),
                sample.sample_id,
                name,
                {"error": f"{type(exc).__name__}: {exc}"},
            )
            return name, {
                "score": None,
                "passed": False,
                "reason": f"{type(exc).__name__}: {exc}",
                "optimization": build_metric_advice(name, 0.0, threshold),
            }

    scored = await asyncio.gather(
        *[_score_one(name, kwargs) for name, kwargs in metric_calls.items()]
    )
    results = {name: result for name, result in scored}

    return {
        "id": sample.sample_id,
        "user_input": sample.user_input,
        "response": sample.response,
        "retrieved_contexts": sample.retrieved_contexts,
        "reference": sample.reference or None,
        "source_mode": sample.source_mode,
        "metrics": results,
    }


def build_report(
    *,
    cases: list[dict],
    dataset_path: Path | str,
    threshold: float,
    judge_model: str,
    ragas_version: str,
    expected_metrics: Iterable[str] | None = None,
    total_cases: int | None = None,
) -> dict:
    grouped: dict[str, list[float]] = {}
    failures: dict[str, int] = {}
    metric_names = {
        name for name in (expected_metrics or []) if name in METRIC_DEFINITIONS
    }
    use_expected_metrics = expected_metrics is not None
    case_total = max(int(total_cases or len(cases)), len(cases))
    sample_level_failures = max(case_total - len(cases), 0)

    for case in cases:
        case_metrics = {
            name: result
            for name, result in (case.get("metrics") or {}).items()
            if name in METRIC_DEFINITIONS
        }
        if not use_expected_metrics:
            metric_names.update(case_metrics)

    for name in metric_names:
        failures[name] = sample_level_failures
        for case in cases:
            result = (case.get("metrics") or {}).get(name)
            if not result or result.get("score") is None:
                failures[name] = failures.get(name, 0) + 1
                continue
            score = float(result["score"])
            if not math.isfinite(score):
                failures[name] = failures.get(name, 0) + 1
                continue
            grouped.setdefault(name, []).append(result["score"])

    summary = {}
    for name in sorted(metric_names):
        scores = grouped.get(name, [])
        average = sum(scores) / len(scores) if scores else None
        advice_score = average if average is not None else 0.0
        failed_cases = failures.get(name, 0)
        successful_cases = len(scores)
        coverage = successful_cases / case_total if case_total else 0.0
        full_coverage = case_total > 0 and failed_cases == 0 and successful_cases == case_total
        summary[name] = {
            "average": average,
            "successful_cases": successful_cases,
            "failed_cases": failed_cases,
            "total_cases": case_total,
            "coverage": coverage,
            "full_coverage": full_coverage,
            "passed": full_coverage and average is not None and average >= threshold,
            "optimization": build_metric_advice(name, advice_score, threshold),
        }

    optimization_plan = [
        {
            "metric": name,
            "score": data["average"],
            **data["optimization"],
        }
        for name, data in sorted(
            summary.items(),
            key=lambda item: item[1]["average"] if item[1]["average"] is not None else -1,
        )
    ]
    return {
        "schema_version": 1,
        "framework": "ragas",
        "framework_version": ragas_version,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": (
            str(dataset_path.resolve()) if isinstance(dataset_path, Path) else str(dataset_path)
        ),
        "judge_model": judge_model,
        "threshold": threshold,
        "summary": summary,
        "optimization_plan": optimization_plan,
        "cases": cases,
        "case_total": case_total,
    }
