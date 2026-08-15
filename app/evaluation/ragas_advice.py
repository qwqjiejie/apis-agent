"""Actionable optimization guidance for Ragas metric results."""

from dataclasses import dataclass


@dataclass(frozen=True)
class MetricGuidance:
    owner: str
    idea: str
    actions: tuple[str, ...]


METRIC_DEFINITIONS: dict[str, dict[str, str]] = {
    "faithfulness": {
        "label": "忠实度",
        "stage": "grounding",
        "description": "回答中的事实断言有多少能够被检索上下文直接支撑。",
        "scoreMeaning": "越高表示越少出现无依据扩写；它不代表上下文本身正确或答案完整。",
        "inputs": "问题、回答、检索上下文",
    },
    "answer_relevancy": {
        "label": "回答相关性",
        "stage": "answer",
        "description": "回答是否直接、完整地回应了用户问题，而非只讨论相关主题。",
        "scoreMeaning": "越高表示越切题；它不直接判断事实是否正确。",
        "inputs": "问题、回答、Embedding",
    },
    "context_precision_without_reference": {
        "label": "上下文精确率（无参考）",
        "stage": "ranking",
        "description": "能够支撑当前回答的检索片段是否排在无关片段之前。",
        "scoreMeaning": "越高表示最终上下文更干净且排序更好，但错误回答可能影响判断。",
        "inputs": "问题、回答、按顺序排列的检索上下文",
    },
    "context_precision_with_reference": {
        "label": "上下文精确率（带参考）",
        "stage": "ranking",
        "description": "能够支撑黄金答案的检索片段是否排在无关片段之前。",
        "scoreMeaning": "越高表示检索排序越有效；需要高质量黄金答案。",
        "inputs": "问题、黄金答案、按顺序排列的检索上下文",
    },
    "context_recall": {
        "label": "上下文召回率",
        "stage": "retrieval",
        "description": "黄金答案所需的事实有多少已经进入最终检索上下文。",
        "scoreMeaning": "越高表示必要证据遗漏越少；必须提供黄金答案。",
        "inputs": "问题、黄金答案、检索上下文",
    },
    "factual_correctness": {
        "label": "事实正确性",
        "stage": "answer",
        "description": "回答与黄金答案之间的原子事实重合度，当前采用 Precision/Recall 的 F1。",
        "scoreMeaning": "越高表示错误新增和关键遗漏越少；它不判断事实是否来自检索证据。",
        "inputs": "回答、黄金答案",
    },
}


METRIC_GUIDANCE: dict[str, MetricGuidance] = {
    "faithfulness": MetricGuidance(
        owner="生成链路 / 上下文约束",
        idea="先让每个回答断言都能在检索证据中落点，再追求表达丰富度。",
        actions=(
            "在生成提示词中要求仅依据上下文作答，证据不足时明确拒答或说明不确定性。",
            "检查低分样本的断言与 chunk 对齐关系，减少无证据扩写和模型先验注入。",
            "降低生成随机性，并要求关键结论附带 chunk 编号或来源标识。",
            "若上下文本身含噪，先联动优化 Context Precision，而不是只修改回答提示词。",
        ),
    ),
    "answer_relevancy": MetricGuidance(
        owner="问题理解 / 答案组织",
        idea="答案首先覆盖用户真实意图，再控制背景信息和重复内容。",
        actions=(
            "将问题拆成必须回答的子问题，逐项检查答案是否覆盖。",
            "提示主模型先给直接结论，再给必要依据，删除与问题无关的背景段落。",
            "检查查询改写是否改变原意；对 SPECIFIC 类问题减少扩展查询。",
            "按问题类型建立回答模板，并对低分类型补充回归样本。",
        ),
    ),
    "context_precision_without_reference": MetricGuidance(
        owner="召回后过滤 / 排序",
        idea="让真正能支撑当前回答的 chunk 尽量排在前面，减少上下文噪声。",
        actions=(
            "记录各阶段候选集，定位噪声来自初召回、RRF 融合还是 LLM 过滤。",
            "加入或调优 reranker，并基于验证集调整相似度阈值、drop_ratio 与 TopK。",
            "增强 file_id、章节、时间等元数据过滤，避免跨文档误召回。",
            "重新评估 chunk 粒度；过大易混入噪声，过小会丢失语义边界。",
        ),
    ),
    "context_precision_with_reference": MetricGuidance(
        owner="召回后过滤 / 排序",
        idea="以黄金答案所需证据为准，让相关 chunk 排在无关 chunk 之前。",
        actions=(
            "逐条标注 top-k 中相关与无关 chunk，计算噪声首次出现的位置。",
            "加入或调优 reranker，并针对 hard negative 构造排序回归集。",
            "基于黄金集网格搜索 TopK、相似度阈值和 RRF 参数。",
            "检查切块标题、章节路径等元数据是否进入 embedding 或排序特征。",
        ),
    ),
    "context_recall": MetricGuidance(
        owner="知识覆盖 / 初召回",
        idea="先保证黄金答案需要的事实进入候选集，再用排序和过滤控制噪声。",
        actions=(
            "定位黄金答案中未被任何 chunk 支撑的事实，区分语料缺失与检索漏召回。",
            "对漏召回问题尝试多查询、关键词与向量混合检索，避免只依赖单路 embedding。",
            "检查切块重叠、表格解析和标题继承，修复跨 chunk 信息断裂。",
            "在 Precision 可接受的前提下提高候选 TopK，再交给 reranker 收敛上下文。",
        ),
    ),
    "factual_correctness": MetricGuidance(
        owner="端到端答案正确性",
        idea="把错误拆成遗漏、矛盾和无依据新增三类，分别回溯检索与生成环节。",
        actions=(
            "比较 response 与 reference 的原子事实，标记遗漏、冲突和额外断言。",
            "若证据已召回但答案错误，优化生成提示词、模型能力与长上下文注意力。",
            "若证据未召回，优先处理 Context Recall；若噪声干扰，优先处理 Context Precision。",
            "将高频错误事实加入回归集，并按业务风险为关键事实设置更高门槛。",
        ),
    ),
}


def build_metric_advice(metric: str, score: float, threshold: float) -> dict:
    guidance = METRIC_GUIDANCE[metric]
    passed = score >= threshold
    return {
        "priority": "observe" if passed else "high",
        "owner": guidance.owner,
        "idea": guidance.idea,
        "actions": list(guidance.actions),
        "next_step": (
            "保留为回归基线，并继续观察边界样本和分数方差。"
            if passed
            else f"先抽查该指标最低分样本，完成第一项动作后重跑；目标提升到 {threshold:.2f} 以上。"
        ),
    }


def get_metric_definition(metric: str) -> dict[str, str]:
    return dict(METRIC_DEFINITIONS[metric])
