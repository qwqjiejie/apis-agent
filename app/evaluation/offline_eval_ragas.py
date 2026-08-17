"""Offline RAG evaluation powered by Ragas 0.4 collections metrics.

Usage:
    python -m app.evaluation.offline_eval_ragas
    python -m app.evaluation.offline_eval_ragas --dataset path/to/dataset.json
    python -m app.evaluation.offline_eval_ragas --validate-only
"""

import argparse
import asyncio
import json
import logging
from pathlib import Path

from app.evaluation.ragas_runner import (
    build_metric_suite,
    build_ragas_clients,
    build_report,
    complete_sample,
    evaluate_sample,
    load_ragas_dataset,
)


logger = logging.getLogger("ragas_eval")
DATASET_DEFAULT = Path(__file__).resolve().parent / "datasets" / "ragas_smoke_dataset.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="使用 Ragas 执行 RAG 离线评估")
    parser.add_argument("--dataset", type=Path, default=DATASET_DEFAULT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--threshold", type=float, default=0.7)
    parser.add_argument("--max-samples", type=int, default=0, help="0 表示运行全部样本")
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="只校验依赖、配置和数据格式，不调用模型 API",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> Path | None:
    if not 0 <= args.threshold <= 1:
        raise ValueError("threshold 必须在 0 到 1 之间")
    if args.max_samples < 0:
        raise ValueError("max-samples 不能为负数")

    from app.config.settings import get_settings
    from app.evaluation.ragas_compat import prepare_ragas_imports

    prepare_ragas_imports()
    import ragas

    settings = get_settings()
    samples = load_ragas_dataset(args.dataset)
    if args.max_samples:
        samples = samples[: args.max_samples]

    logger.info("已加载 %d 条样本，裁判模型: %s", len(samples), settings.resolved_ragas_judge_model)
    if args.validate_only:
        logger.info("校验通过: ragas=%s, dataset=%s", ragas.__version__, args.dataset)
        return None

    judge, embeddings = build_ragas_clients()
    metrics = build_metric_suite(judge, embeddings)
    cases = []
    for index, sample in enumerate(samples, 1):
        try:
            completed = await complete_sample(sample)
            case = await evaluate_sample(
                completed,
                metrics,
                args.threshold,
                selected_metrics={"context_recall", "answer_relevancy"},
            )
        except Exception as exc:
            logger.exception("样本 %s 执行失败", sample.sample_id)
            case = {
                "id": sample.sample_id,
                "user_input": sample.user_input,
                "response": sample.response,
                "retrieved_contexts": sample.retrieved_contexts,
                "reference": sample.reference or None,
                "source_mode": sample.source_mode,
                "metrics": {},
                "error": f"{type(exc).__name__}: {exc}",
            }
        cases.append(case)
        scores = ", ".join(
            f"{name}={result['score']:.3f}" if result["score"] is not None else f"{name}=ERROR"
            for name, result in case.get("metrics", {}).items()
        )
        logger.info("[%d/%d] %s: %s", index, len(samples), sample.sample_id, scores or "FAILED")

    report = build_report(
        cases=cases,
        dataset_path=args.dataset,
        threshold=args.threshold,
        judge_model=settings.resolved_ragas_judge_model,
        ragas_version=ragas.__version__,
    )
    output_path = args.output or settings.evaluation_results_path / "ragas_eval_results.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    logger.info("评估报告已写入 %s", output_path)
    return output_path


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(run(parse_args()))


if __name__ == "__main__":
    main()
