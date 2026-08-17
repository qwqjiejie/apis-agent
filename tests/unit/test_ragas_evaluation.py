import json
import asyncio
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.evaluation.ragas_advice import build_metric_advice
from app.evaluation.ragas_runner import (
    RagEvaluationSample,
    build_report,
    evaluate_sample,
    load_ragas_dataset,
    _ragas_judge_model_kwargs,
)
from app.modules.evaluations.rag_service import (
    RagEvaluationService,
    _progress_percentage,
    _runner_lease,
    _url_path,
    build_runtime_model_config,
    build_stage_scores,
    default_rag_evaluation_endpoint,
)
from app.modules.evaluations.rag_service import GoldenDatasetService, normalize_metric_names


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


def test_report_marks_partial_metric_coverage_as_incomplete(tmp_path: Path):
    cases = [
        {
            "metrics": {
                "answer_relevancy": {"score": 0.95},
                "context_recall": {"score": None, "reason": "TimeoutError"},
            }
        }
    ]

    report = build_report(
        cases=cases,
        dataset_path=tmp_path / "dataset.json",
        threshold=0.7,
        judge_model="judge-model",
        ragas_version="0.4.3",
        expected_metrics={"answer_relevancy", "context_recall"},
        total_cases=2,
    )

    relevancy = report["summary"]["answer_relevancy"]
    assert relevancy["average"] == 0.95
    assert relevancy["coverage"] == 0.5
    assert relevancy["full_coverage"] is False
    assert relevancy["passed"] is False
    assert report["summary"]["context_recall"]["failed_cases"] == 2


def test_report_summary_uses_expected_metrics_only(tmp_path: Path):
    report = build_report(
        cases=[
            {
                "metrics": {
                    "faithfulness": {"score": 0.9},
                    "context_precision_without_reference": {"score": 0.8},
                    "factual_correctness": {"score": 0.7},
                }
            }
        ],
        dataset_path=tmp_path / "dataset.json",
        threshold=0.7,
        judge_model="judge-model",
        ragas_version="0.4.3",
        expected_metrics={"faithfulness", "context_precision_without_reference"},
    )

    assert set(report["summary"]) == {
        "faithfulness",
        "context_precision_without_reference",
    }


def test_ragas_judge_model_kwargs_enforce_compact_json_prompt():
    class FakeSettings:
        ragas_judge_max_tokens = 256
        ragas_judge_disable_thinking = True
        ragas_judge_system_prompt = ""

    kwargs = _ragas_judge_model_kwargs(FakeSettings())

    assert kwargs["temperature"] == 0
    assert kwargs["max_tokens"] == 256
    assert kwargs["extra_body"] == {"enable_thinking": False}
    assert "只输出合法 JSON" in kwargs["system_prompt"]
    assert '{"reason":"一句话理由","score":0.0}' in kwargs["system_prompt"]


def test_overall_score_requires_complete_metric_coverage(tmp_path: Path):
    service = RagEvaluationService(root=tmp_path / "runs")

    score = service._weighted_overall(
        {
            "answer_relevancy": {
                "average": 0.95,
                "full_coverage": False,
            },
            "context_recall": {
                "average": 1.0,
                "full_coverage": True,
            },
        },
        {},
    )

    assert score is None


def test_overall_score_uses_only_selected_metrics(tmp_path: Path):
    service = RagEvaluationService(root=tmp_path / "runs")

    score = service._weighted_overall(
        {
            "faithfulness": {
                "average": 0.8,
                "full_coverage": True,
            },
            "answer_relevancy": {
                "average": 0.4,
                "full_coverage": True,
            },
            "context_recall": {
                "average": None,
                "full_coverage": False,
            },
        },
        {},
        selected_metrics={"faithfulness", "answer_relevancy"},
    )

    assert score == pytest.approx(0.6)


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


@pytest.mark.asyncio
async def test_metric_timeout_is_recorded_and_next_metric_continues(monkeypatch):
    class FakeResult:
        value = 0.8
        reason = "ok"

    class SlowMetric:
        async def ascore(self, **kwargs):
            await asyncio.sleep(0.05)
            return FakeResult()

    class FastMetric:
        async def ascore(self, **kwargs):
            return FakeResult()

    monkeypatch.setattr("app.evaluation.ragas_runner._metric_timeout_seconds", lambda: 0.01)
    sample = RagEvaluationSample(
        sample_id="sample-1",
        user_input="question",
        response="answer",
        retrieved_contexts=["context"],
    )

    result = await evaluate_sample(
        sample,
        {
            "faithfulness": SlowMetric(),
            "answer_relevancy": FastMetric(),
        },
        threshold=0.7,
        selected_metrics={"faithfulness", "answer_relevancy"},
    )

    assert result["metrics"]["faithfulness"]["score"] is None
    assert "TimeoutError" in result["metrics"]["faithfulness"]["reason"]
    assert result["metrics"]["answer_relevancy"]["score"] == 0.8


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


def test_golden_dataset_upload_normalizes_json_records(tmp_path: Path):
    service = GoldenDatasetService(root=tmp_path / "datasets")
    created = service.create(
        user_id="user-a",
        name="Java 黄金集",
        filename="golden.json",
        content=json.dumps([
            {
                "id": 1,
                "question": "Java 是值传递吗？",
                "ground_truth": "Java 只有值传递。",
                "contexts": ["Java 中只有值传递。"],
                "difficulty": "easy",
                "category": "Java基础",
                "question_type": "factual",
            }
        ]).encode("utf-8"),
    )

    preview = service.preview(created["id"], user_id="user-a", limit=10, offset=0)

    assert created["item_count"] == 1
    assert preview["items"][0]["ground_truth"] == "Java 只有值传递。"
    assert service.list(user_id="user-b") == []


def test_golden_dataset_rejects_invalid_difficulty(tmp_path: Path):
    service = GoldenDatasetService(root=tmp_path / "datasets")

    with pytest.raises(ValueError, match="difficulty"):
        service.create(
            user_id="user-a",
            name="bad",
            filename="golden.json",
            content=json.dumps([
                {
                    "question": "q",
                    "ground_truth": "a",
                    "contexts": ["c"],
                    "difficulty": "impossible",
                }
            ]).encode("utf-8"),
        )


def test_public_metric_names_map_to_ragas_metric_keys():
    selected = normalize_metric_names(["Faithfulness", "Context Precision", "Answer Correctness"])

    assert "faithfulness" in selected
    assert "context_precision_with_reference" in selected
    assert "context_precision_without_reference" in selected
    assert "factual_correctness" in selected


def test_unsupported_metric_names_are_rejected():
    with pytest.raises(ValueError, match="不支持的 RAGAS 指标"):
        normalize_metric_names(["not_a_metric"])


def test_runtime_model_config_accepts_optional_overrides():
    config = build_runtime_model_config(
        model_url="https://model.example.com/v1",
        model_key="secret",
        model="judge-v2",
    )

    assert config["baseUrl"] == "https://model.example.com/v1"
    assert config["apiKey"] == "secret"
    assert config["model"] == "judge-v2"
    assert config["baseUrlSource"] == "request"


def test_default_rag_evaluation_endpoint_targets_local_backend(monkeypatch):
    class FakeSettings:
        server_host = "0.0.0.0"
        server_port = 8080

    monkeypatch.setattr(
        "app.modules.evaluations.rag_service.get_settings",
        lambda: FakeSettings(),
    )

    assert default_rag_evaluation_endpoint() == "http://127.0.0.1:8080/api/v1/rag/chat"


def test_url_path_removes_scheme_host_and_port():
    assert _url_path("http://0.0.0.0:8081/api/v1/rag/chat") == "/api/v1/rag/chat"
    assert _url_path("https://rag.example.com/query?tenant=demo") == "/query?tenant=demo"


def test_progress_percentage_tracks_each_sample_for_large_dataset():
    assert _progress_percentage(1, 200) == 0.5
    assert _progress_percentage(2, 200) == 1
    assert _progress_percentage(199, 200) == 99.5


@pytest.mark.asyncio
async def test_call_rag_endpoint_accepts_sse_chat_response(tmp_path: Path):
    class FakeResponse:
        headers = {"content-type": "text/event-stream; charset=utf-8"}
        text = "\n".join([
            'data: {"type":"text","content":"Java "}',
            'data: {"type":"text","content":"只有值传递。"}',
            'data: {"type":"complete","answer":"Java 只有值传递。","sources":[{"text":"Java 中只有值传递。"}]}',
            "data: [DONE]",
        ])

        def raise_for_status(self):
            return None

        def json(self):
            raise json.JSONDecodeError("Expecting value", "", 0)

    class FakeClient:
        async def post(self, endpoint, json=None, headers=None):
            assert endpoint == "http://localhost/api/v1/rag/chat"
            assert json["question"] == "Java 是值传递吗？"
            assert "text/event-stream" in headers["Accept"]
            return FakeResponse()

    service = RagEvaluationService(root=tmp_path / "rag_runs")

    answer, contexts = await service._call_rag_endpoint(
        FakeClient(),
        "http://localhost/api/v1/rag/chat",
        "Java 是值传递吗？",
    )

    assert answer == "Java 只有值传递。"
    assert contexts == ["Java 中只有值传递。"]


@pytest.mark.asyncio
async def test_evaluation_records_are_persisted_and_isolated_by_user(tmp_path: Path, monkeypatch):
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    monkeypatch.setattr(
        "app.modules.evaluations.rag_service.build_model_snapshot",
        lambda model_config=None: {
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
async def test_evaluation_can_be_created_from_uploaded_dataset(tmp_path: Path, monkeypatch):
    dataset_service = GoldenDatasetService(root=tmp_path / "datasets")
    dataset_item = dataset_service.create(
        user_id="user-a",
        name="Java 黄金集",
        filename="golden.json",
        content=json.dumps([
            {
                "question": "Java 是值传递吗？",
                "ground_truth": "Java 只有值传递。",
                "contexts": ["Java 中只有值传递。"],
            }
        ]).encode("utf-8"),
    )
    dataset = dataset_service.get(dataset_item["id"], user_id="user-a")
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    monkeypatch.setattr(
        "app.modules.evaluations.rag_service.build_model_snapshot",
        lambda model_config=None: {
            "main": {"model": "main"},
            "embedding": {"model": "embedding"},
            "judge": {"model": "judge"},
            "framework": {"version": "test"},
        },
    )

    async def complete_without_external_endpoint(evaluation_id: str):
        record = service._read_path(service.root / f"{evaluation_id}.json")
        record["status"] = "completed"
        record["progress"] = 100
        record["partialCases"] = []
        service._write(record)

    monkeypatch.setattr(service, "_execute", complete_without_external_endpoint)

    created = await service.create_from_dataset(
        user_id="user-a",
        name="endpoint eval",
        dataset=dataset,
        rag_endpoint="https://rag.example.com/query",
        metrics=["faithfulness", "answer_correctness"],
        concurrency=3,
    )
    await service.wait(created["id"])
    record = service.get(created["id"], user_id="user-a")

    assert record["dataset"]["id"] == dataset_item["id"]
    assert record["ragEndpoint"] == "https://rag.example.com/query"
    assert record["concurrency"] == 3
    assert record["selectedMetrics"] == ["factual_correctness", "faithfulness"]


@pytest.mark.asyncio
async def test_evaluation_model_override_is_persisted_and_sanitized(tmp_path: Path, monkeypatch):
    dataset_service = GoldenDatasetService(root=tmp_path / "datasets")
    dataset_item = dataset_service.create(
        user_id="user-a",
        name="Java 黄金集",
        filename="golden.json",
        content=json.dumps([
            {
                "question": "Java 是值传递吗？",
                "ground_truth": "Java 只有值传递。",
                "contexts": ["Java 中只有值传递。"],
            }
        ]).encode("utf-8"),
    )
    dataset = dataset_service.get(dataset_item["id"], user_id="user-a")
    service = RagEvaluationService(root=tmp_path / "rag_runs")

    async def hold_queued(evaluation_id: str):
        record = service._read_path(service.root / f"{evaluation_id}.json")
        record["status"] = "queued"
        service._write(record)

    monkeypatch.setattr(service, "_execute", hold_queued)

    created = await service.create_from_dataset(
        user_id="user-a",
        name="custom model eval",
        dataset=dataset,
        rag_endpoint="https://rag.example.com/query",
        metrics=["faithfulness"],
        model_url="https://model.example.com/v1",
        model_key="secret-key",
        model="judge-v2",
    )
    await service.wait(created["id"])

    raw_record = service._read_path(service.root / f"{created['id']}.json")
    public_record = service.get(created["id"], user_id="user-a")

    assert raw_record["modelConfig"]["apiKey"] == "secret-key"
    assert raw_record["modelConfig"]["baseUrl"] == "https://model.example.com/v1"
    assert raw_record["modelConfig"]["model"] == "judge-v2"
    assert public_record["modelConfig"]["apiKey"] == ""
    assert public_record["modelConfig"]["apiKeyConfigured"] is True


@pytest.mark.asyncio
async def test_execute_resumes_from_partial_cases(tmp_path: Path, monkeypatch):
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    existing_case = {
        "id": "sample-1",
        "user_input": "问题 1",
        "response": "答案 1",
        "retrieved_contexts": ["上下文 1"],
        "reference": "答案 1",
        "metrics": {"faithfulness": {"score": 0.8, "passed": True}},
    }
    record = {
        "id": "eval1",
        "userId": "user-a",
        "name": "resume eval",
        "status": "queued",
        "progress": 48,
        "threshold": 0.7,
        "createdAt": "2026-01-01T00:00:00+00:00",
        "startedAt": "2026-01-01T00:00:00+00:00",
        "completedAt": None,
        "error": None,
        "modelConfig": {"apiKey": "key", "baseUrl": "https://model.example.com/v1", "model": "judge"},
        "models": {"judge": {"model": "judge"}, "framework": {"version": "test"}},
        "dataset": {
            "name": "dataset.json",
            "sampleCount": 2,
            "referenceCount": 2,
            "referenceCoverage": 1.0,
            "sizeBytes": 1,
            "samples": [
                {
                    "id": "sample-1",
                    "user_input": "问题 1",
                    "response": "答案 1",
                    "retrieved_contexts": ["上下文 1"],
                    "reference": "答案 1",
                },
                {
                    "id": "sample-2",
                    "user_input": "问题 2",
                    "response": "答案 2",
                    "retrieved_contexts": ["上下文 2"],
                    "reference": "答案 2",
                },
            ],
        },
        "partialCases": [existing_case],
        "overallScore": None,
        "stages": [],
        "metricDefinitions": {},
        "report": None,
    }
    service._write(record)
    completed_samples = []

    monkeypatch.setattr(
        "app.modules.evaluations.rag_service._build_ragas_runtime",
        lambda model_config=None: (None, None, {"faithfulness": object()}),
    )

    async def fake_complete(sample, model_config=None, log_context=None):
        completed_samples.append(sample.sample_id)
        return sample

    async def fake_evaluate(
        sample,
        metrics,
        threshold,
        selected_metrics=None,
        runtime_log_context=None,
    ):
        return {
            "id": sample.sample_id,
            "user_input": sample.user_input,
            "response": sample.response,
            "retrieved_contexts": sample.retrieved_contexts,
            "reference": sample.reference,
            "metrics": {"faithfulness": {"score": 0.9, "passed": True}},
        }

    monkeypatch.setattr("app.modules.evaluations.rag_service.complete_sample", fake_complete)
    monkeypatch.setattr("app.modules.evaluations.rag_service.evaluate_sample", fake_evaluate)

    await service._execute("eval1")
    resumed = service._read_path(service.root / "eval1.json")

    assert completed_samples == ["sample-2"]
    assert resumed["status"] == "completed"
    assert resumed["progress"] == 100
    assert [case["id"] for case in resumed["partialCases"]] == ["sample-1", "sample-2"]


@pytest.mark.asyncio
async def test_evaluation_execution_uses_background_thread(tmp_path: Path, monkeypatch):
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    caller_thread_id = threading.get_ident()
    observed = {}

    async def capture_thread(evaluation_id: str):
        observed["evaluation_id"] = evaluation_id
        observed["thread_id"] = threading.get_ident()

    monkeypatch.setattr(service, "_execute", capture_thread)

    assert service._schedule("eval-thread") is True
    await service.wait("eval-thread")

    assert observed["evaluation_id"] == "eval-thread"
    assert observed["thread_id"] != caller_thread_id


def test_failed_evaluation_can_resume_with_new_model_config(tmp_path: Path, monkeypatch):
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    monkeypatch.setattr(service, "_schedule", lambda evaluation_id: True)
    record = {
        "id": "eval1",
        "userId": "user-a",
        "name": "resume eval",
        "status": "failed",
        "progress": 25,
        "threshold": 0.7,
        "createdAt": "2026-01-01T00:00:00+00:00",
        "startedAt": "2026-01-01T00:00:00+00:00",
        "completedAt": "2026-01-01T00:01:00+00:00",
        "error": "bad key",
        "modelConfig": {"apiKey": "old", "baseUrl": "https://old.example.com/v1", "model": "old"},
        "models": {"judge": {"model": "old"}, "framework": {"version": "test"}},
        "dataset": {
            "name": "dataset.json",
            "sampleCount": 4,
            "referenceCount": 4,
            "referenceCoverage": 1.0,
            "sizeBytes": 1,
            "samples": [],
        },
        "partialCases": [{"id": "sample-1", "metrics": {"faithfulness": {"score": 0.8}}}],
        "overallScore": None,
        "stages": [],
        "metricDefinitions": {},
        "report": None,
    }
    service._write(record)

    resumed = service.resume(
        "eval1",
        user_id="user-a",
        model_url="https://new.example.com/v1",
        model_key="new-key",
        model="judge-v2",
    )
    raw_record = service._read_path(service.root / "eval1.json")

    assert resumed["status"] == "queued"
    assert raw_record["status"] == "queued"
    assert raw_record["progress"] == 25
    assert raw_record["error"] is None
    assert raw_record["completedAt"] is None
    assert raw_record["modelConfig"]["apiKey"] == "new-key"
    assert raw_record["modelConfig"]["baseUrl"] == "https://new.example.com/v1"
    assert raw_record["modelConfig"]["model"] == "judge-v2"


def test_sample_worker_count_is_limited_by_task_concurrency(tmp_path: Path):
    service = RagEvaluationService(root=tmp_path / "rag_runs")

    assert service._sample_worker_count({"concurrency": 3}, total=10) == 3
    assert service._sample_worker_count({"concurrency": 30}, total=25) == 20
    assert service._sample_worker_count({"concurrency": 8}, total=2) == 2


@pytest.mark.asyncio
async def test_database_execution_uses_configured_concurrency(tmp_path: Path, monkeypatch):
    service = RagEvaluationService(root=tmp_path / "unused")
    payloads = [{"case": {"sampleId": str(index)}} for index in range(6)]
    active = 0
    max_active = 0

    monkeypatch.setattr(service, "_database_worker_count", lambda evaluation_id: 3)
    monkeypatch.setattr(service, "_refresh_database_progress", lambda evaluation_id: None)
    monkeypatch.setattr(service, "_finish_database_evaluation", lambda evaluation_id: None)

    def fake_claim(evaluation_id):
        return payloads.pop(0) if payloads else None

    async def fake_execute(payload):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1

    monkeypatch.setattr(service, "_claim_next_database_case", fake_claim)
    monkeypatch.setattr(service, "_execute_database_case", fake_execute)

    await service._execute_database("eval1")

    assert max_active == 3


@pytest.mark.asyncio
async def test_database_case_uses_requested_judge_model_config(tmp_path: Path, monkeypatch):
    service = RagEvaluationService(root=tmp_path / "unused")
    captured = {}

    def fake_build_runtime(model_config=None):
        captured["runtime_model_config"] = model_config
        return None, None, {"faithfulness": object()}

    async def fake_complete(sample, model_config=None, log_context=None):
        captured["complete_model_config"] = model_config
        return sample

    async def fake_evaluate(
        sample,
        metrics,
        threshold,
        selected_metrics=None,
        runtime_log_context=None,
    ):
        captured["judge_model_log"] = runtime_log_context["judge_model"]
        return {
            "id": sample.sample_id,
            "user_input": sample.user_input,
            "response": sample.response,
            "retrieved_contexts": sample.retrieved_contexts,
            "reference": sample.reference,
            "metrics": {"faithfulness": {"score": 0.9, "passed": True}},
        }

    monkeypatch.setattr("app.modules.evaluations.rag_service._build_ragas_runtime", fake_build_runtime)
    monkeypatch.setattr("app.modules.evaluations.rag_service.complete_sample", fake_complete)
    monkeypatch.setattr("app.modules.evaluations.rag_service.evaluate_sample", fake_evaluate)
    monkeypatch.setattr(service, "_write_database_case_success", lambda *args, **kwargs: None)

    await service._execute_database_case(
        {
            "task": {
                "id": "eval1",
                "threshold": 0.7,
                "ragEndpoint": None,
                "selectedMetrics": ["faithfulness"],
                "modelConfig": {
                    "apiKey": "requested-key",
                    "baseUrl": "https://judge.example.com/v1",
                    "model": "judge-v2",
                },
                "models": {"judge": {"model": "judge-v2"}},
            },
            "case": {
                "caseId": "case-1",
                "sampleId": "sample-1",
                "index": 1,
                "question": "问题",
                "reference": "答案",
                "referenceContexts": ["上下文"],
                "response": "回答",
                "retrievedContexts": ["上下文"],
                "difficulty": "",
                "category": "",
                "questionType": "",
                "sourceMode": "pipeline",
            },
        }
    )

    expected = {
        "api_key": "requested-key",
        "base_url": "https://judge.example.com/v1",
        "model": "judge-v2",
    }
    assert captured["complete_model_config"] == expected
    assert captured["runtime_model_config"] == expected
    assert captured["judge_model_log"] == "judge-v2"


@pytest.mark.asyncio
async def test_database_create_from_dataset_preserves_requested_concurrency(
    tmp_path: Path,
    monkeypatch,
):
    service = RagEvaluationService(root=tmp_path / "unused")
    captured = {}

    monkeypatch.setattr(
        RagEvaluationService,
        "_use_database",
        property(lambda self: True),
    )
    monkeypatch.setattr(
        "app.modules.evaluations.rag_service.build_runtime_model_config",
        lambda **kwargs: {
            "baseUrl": "https://model.example.com/v1",
            "apiKey": "key",
            "model": "judge",
            "baseUrlSource": "request",
            "apiKeySource": "request",
            "modelSource": "request",
        },
    )

    def fake_create_database_evaluation(**kwargs):
        captured.update(kwargs)
        return {"id": "eval-db", "status": "queued"}

    monkeypatch.setattr(service, "_create_database_evaluation", fake_create_database_evaluation)

    created = await service.create_from_dataset(
        user_id="user-a",
        name="db eval",
        dataset={
            "id": "dataset-1",
            "name": "golden.json",
            "items": [
                {
                    "id": "sample-1",
                    "question": "问题",
                    "ground_truth": "答案",
                    "contexts": ["上下文"],
                }
            ],
        },
        rag_endpoint="http://localhost:8080/api/v1/rag/chat",
        metrics=["faithfulness"],
        concurrency=7,
    )

    assert created["id"] == "eval-db"
    assert captured["concurrency"] == 7


def test_running_evaluation_with_active_runner_is_not_reclaimed(tmp_path: Path):
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    record = {
        "id": "eval1",
        "userId": "user-a",
        "name": "active eval",
        "status": "running",
        "progress": 0,
        "threshold": 0.7,
        "createdAt": "2026-01-01T00:00:00+00:00",
        "startedAt": "2026-01-01T00:00:00+00:00",
        "completedAt": None,
        "error": None,
        "runner": _runner_lease("runner-a"),
        "models": {"judge": {"model": "judge"}, "framework": {"version": "test"}},
        "dataset": {
            "name": "dataset.json",
            "sampleCount": 1,
            "referenceCount": 1,
            "referenceCoverage": 1.0,
            "sizeBytes": 1,
            "samples": [],
        },
        "partialCases": [],
        "overallScore": None,
        "stages": [],
        "metricDefinitions": {},
        "report": None,
    }
    service._write(record)

    claimed = service._claim_execution("eval1", "runner-b")
    stored = service._read_path(service.root / "eval1.json")

    assert claimed is None
    assert stored["runner"]["id"] == "runner-a"


def test_stale_runner_can_be_reclaimed(tmp_path: Path):
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    record = {
        "id": "eval1",
        "userId": "user-a",
        "name": "stale eval",
        "status": "running",
        "progress": 0,
        "threshold": 0.7,
        "createdAt": "2026-01-01T00:00:00+00:00",
        "startedAt": "2026-01-01T00:00:00+00:00",
        "completedAt": None,
        "error": None,
        "runner": {
            "id": "runner-a",
            "heartbeatAt": "2026-01-01T00:00:00+00:00",
            "expiresAt": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
        },
        "models": {"judge": {"model": "judge"}, "framework": {"version": "test"}},
        "dataset": {
            "name": "dataset.json",
            "sampleCount": 1,
            "referenceCount": 1,
            "referenceCoverage": 1.0,
            "sizeBytes": 1,
            "samples": [],
        },
        "partialCases": [],
        "overallScore": None,
        "stages": [],
        "metricDefinitions": {},
        "report": None,
    }
    service._write(record)

    claimed = service._claim_execution("eval1", "runner-b")

    assert claimed is not None
    assert claimed["runner"]["id"] == "runner-b"
    assert claimed["status"] == "running"


def test_partial_case_persist_merges_latest_file_state(tmp_path: Path):
    service = RagEvaluationService(root=tmp_path / "rag_runs")
    record = {
        "id": "eval1",
        "userId": "user-a",
        "name": "merge eval",
        "status": "running",
        "progress": 20,
        "threshold": 0.7,
        "createdAt": "2026-01-01T00:00:00+00:00",
        "startedAt": "2026-01-01T00:00:00+00:00",
        "completedAt": None,
        "error": None,
        "runner": _runner_lease("runner-a"),
        "models": {"judge": {"model": "judge"}, "framework": {"version": "test"}},
        "dataset": {
            "name": "dataset.json",
            "sampleCount": 3,
            "referenceCount": 3,
            "referenceCoverage": 1.0,
            "sizeBytes": 1,
            "samples": [],
        },
        "partialCases": [{"id": "sample-1", "metrics": {}}],
        "overallScore": None,
        "stages": [],
        "metricDefinitions": {},
        "report": None,
    }
    service._write(record)
    stale_record = dict(record)
    stale_record["partialCases"] = []

    updated, cases_by_id = service._persist_partial_cases(
        evaluation_id="eval1",
        runner_id="runner-a",
        record=stale_record,
        cases_by_id={"sample-2": {"id": "sample-2", "metrics": {}}},
        sample_ids=["sample-1", "sample-2", "sample-3"],
    )

    assert [case["id"] for case in updated["partialCases"]] == ["sample-1", "sample-2"]
    assert sorted(cases_by_id) == ["sample-1", "sample-2"]
    assert updated["progress"] == 66.67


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
