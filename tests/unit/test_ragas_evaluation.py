import json
import asyncio
from pathlib import Path

import pytest

from app.evaluation.ragas_advice import build_metric_advice
from app.evaluation.ragas_runner import (
    RagEvaluationSample,
    build_report,
    evaluate_sample,
    load_ragas_dataset,
)
from app.modules.evaluations.rag_service import RagEvaluationService, build_stage_scores


def test_load_ragas_dataset_supports_legacy_golden_fields(tmp_path: Path):
    dataset = tmp_path / "dataset.json"
    dataset.write_text(
        json.dumps(
            {
                "goldens": [
                    {
                        "input": "question",
                        "expected_output": "reference",
                        "actual_output": "response",
                        "retrieval_context": ["context"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    sample = load_ragas_dataset(dataset)[0]

    assert sample.user_input == "question"
    assert sample.reference == "reference"
    assert sample.response == "response"
    assert sample.retrieved_contexts == ["context"]
    assert sample.source_mode == "precomputed"


def test_load_ragas_dataset_requires_question(tmp_path: Path):
    dataset = tmp_path / "dataset.json"
    dataset.write_text('{"samples": [{"response": "answer"}]}', encoding="utf-8")

    with pytest.raises(ValueError, match="缺少 user_input"):
        load_ragas_dataset(dataset)


def test_low_metric_score_produces_high_priority_actions():
    advice = build_metric_advice("context_recall", score=0.4, threshold=0.7)

    assert advice["priority"] == "high"
    assert advice["owner"] == "知识覆盖 / 初召回"
    assert len(advice["actions"]) >= 3
    assert "0.70" in advice["next_step"]


def test_report_sorts_optimization_plan_by_score(tmp_path: Path):
    cases = [
        {
            "metrics": {
                "faithfulness": {"score": 0.9},
                "context_recall": {"score": 0.3},
            }
        }
    ]

    report = build_report(
        cases=cases,
        dataset_path=tmp_path / "dataset.json",
        threshold=0.7,
        judge_model="judge-model",
        ragas_version="0.4.3",
    )

    assert report["optimization_plan"][0]["metric"] == "context_recall"
    assert report["summary"]["faithfulness"]["passed"] is True
    assert report["summary"]["context_recall"]["passed"] is False


def test_sample_without_reference_only_runs_reference_free_metrics():
    class FakeResult:
        value = 0.8
        reason = "ok"

    class FakeMetric:
        async def ascore(self, **kwargs):
            return FakeResult()

    sample = RagEvaluationSample(
        sample_id="sample-1",
        user_input="question",
        response="answer",
        retrieved_contexts=["context"],
    )
    metric_names = (
        "faithfulness",
        "answer_relevancy",
        "context_precision_without_reference",
        "context_precision_with_reference",
        "context_recall",
        "factual_correctness",
    )

    result = asyncio.run(
        evaluate_sample(sample, {name: FakeMetric() for name in metric_names}, threshold=0.7)
    )

    assert set(result["metrics"]) == {
        "faithfulness",
        "answer_relevancy",
        "context_precision_without_reference",
    }


def test_stage_scores_prefer_reference_based_ranking_metric():
    stages = build_stage_scores(
        {
            "context_precision_with_reference": {"average": 0.82},
            "context_precision_without_reference": {"average": 0.31},
            "context_recall": {"average": 0.76},
            "faithfulness": {"average": 0.68},
            "answer_relevancy": {"average": 0.9},
            "factual_correctness": {"average": 0.7},
        },
        threshold=0.7,
    )

    ranking = next(stage for stage in stages if stage["id"] == "ranking")
    answer = next(stage for stage in stages if stage["id"] == "answer")

    assert ranking["score"] == pytest.approx(0.82)
    assert ranking["metrics"] == ["context_precision_with_reference"]
    assert answer["score"] == pytest.approx(0.8)


@pytest.mark.asyncio
async def test_evaluation_records_are_persisted_and_isolated_by_user(tmp_path: Path, monkeypatch):
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    monkeypatch.setattr(
        "app.modules.evaluations.rag_service.build_model_snapshot",
        lambda: {
            "main": {"model": "main"},
            "embedding": {"model": "embedding"},
            "judge": {"model": "judge"},
        },
    )

    async def complete_without_external_models(evaluation_id: str):
        record = service._read_path(service.root / f"{evaluation_id}.json")
        record["status"] = "completed"
        record["progress"] = 100
        record["overallScore"] = 0.75
        service._write(record)

    monkeypatch.setattr(service, "_execute", complete_without_external_models)
    created = await service.create(
        user_id="user-a",
        name="baseline",
        dataset_name="dataset.json",
        dataset={
            "samples": [
                {
                    "user_input": "问题",
                    "response": "答案",
                    "retrieved_contexts": ["上下文"],
                }
            ]
        },
        threshold=0.7,
    )
    await service.wait(created["id"])

    assert service.get(created["id"], user_id="user-a")["status"] == "completed"
    assert service.list(user_id="user-a")[0]["overallScore"] == 0.75
    assert service.get(created["id"], user_id="user-b") is None
    assert service.list(user_id="user-b") == []


@pytest.mark.asyncio
async def test_evaluation_rejects_blank_name(tmp_path: Path):
    service = RagEvaluationService(root=tmp_path / "rag_runs")

    with pytest.raises(ValueError, match="名称不能为空"):
        await service.create(
            user_id="user-a",
            name="   ",
            dataset_name="dataset.json",
            dataset={"samples": [{"user_input": "问题"}]},
            threshold=0.7,
        )
