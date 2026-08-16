# Ragas RAG 测评与优化教程

本文说明本项目如何使用 Ragas 评估 RAG，并回答两个核心问题：每个指标究竟在测什么，
指标低时应该沿哪条链路排查和优化。当前实现基于 Ragas 0.4 collections API，代码入口为
`app/evaluation/offline_eval_ragas.py`。

## 1. 先建立正确的评估视角

一次 RAG 请求包含三个主要阶段：

```text
user_input
    |
    v
召回：语料、切块、Embedding、查询改写、向量搜索
    |  主要看 Context Recall
    v
排序与过滤：RRF、TopK、阈值、相关性过滤
    |  主要看 Context Precision
    v
生成：理解问题、使用上下文、组织答案
    |  主要看 Faithfulness、Answer Relevancy、Factual Correctness
    v
response
```

指标不是一个综合质量分。不同指标分别回答不同问题：

| 指标 | 它回答的问题 | 当前实现是否需要 `reference` |
|---|---|---:|
| Faithfulness | 回答里的断言能否被检索上下文支撑？ | 否 |
| Answer Relevancy | 回答是否直接、完整地回应了用户问题？ | 否 |
| Context Precision Without Reference | 检索结果中，能支撑当前回答的 chunk 是否排在前面？ | 否 |
| Context Precision With Reference | 检索结果中，能支撑黄金答案的 chunk 是否排在前面？ | 是 |
| Context Recall | 黄金答案需要的信息是否都被召回？ | 是 |
| Factual Correctness | 回答与黄金答案的原子事实是否一致且完整？ | 是 |

因此不能只优化最低的数字，也不能只看所有指标的平均值。必须先判断低分属于召回、排序，
还是生成，然后修改对应阶段。

## 2. 裁判模型配置

裁判模型与主模型使用相同的 OpenAI-compatible API、API key 和 base URL，只单独配置模型名：

```dotenv
LLM_API_KEY=...
LLM_BASE_URL=https://your-openai-compatible-api/v1
LLM_MODEL=main-model

# 建议使用能力高于主模型、结构化输出稳定的模型
RAGAS_JUDGE_MODEL=stronger-judge-model

# Answer Relevancy 会使用该 Embedding 模型
EMBEDDING_MODEL=text-embedding-v4
```

`RAGAS_JUDGE_MODEL` 留空时回退到 `LLM_MODEL`。正式评估应固定裁判模型版本、提示词、
Embedding 模型和数据集，避免把裁判变化误认为 RAG 质量变化。LLM-as-a-judge 本身存在
随机性，关键回归建议重复运行或抽样人工复核。

## 3. 数据集格式

推荐格式：

```json
{
  "samples": [
    {
      "id": "case-001",
      "user_input": "用户问题",
      "response": "RAG 实际回答",
      "retrieved_contexts": [
        "按真实召回顺序保存的 chunk 1",
        "按真实召回顺序保存的 chunk 2"
      ],
      "reference": "黄金答案"
    }
  ]
}
```

字段说明：

| 字段 | 含义 | 是否必填 |
|---|---|---:|
| `id` | 稳定的用例 ID，便于跨版本对比 | 建议 |
| `user_input` | 用户原始问题 | 是 |
| `response` | 主模型实际生成的回答 | 可选 |
| `retrieved_contexts` | 最终交给生成模型的 chunk，顺序必须与线上一致 | 可选 |
| `reference` | 人工确认的黄金答案 | 正式评估建议提供 |
| `file_id` | 调用当前真实 RetrievalPipeline 时使用的文件 ID | 按需 |
| `full_text` | 真实检索模式下可附加的全文内容 | 按需 |

运行模式：

- `response` 和 `retrieved_contexts` 都存在：直接评估冻结结果，适合稳定复现实验。
- 缺少 `response`：使用主模型基于给定上下文生成回答。
- 缺少 `retrieved_contexts`：必须提供 `file_id`，脚本调用当前项目的真实检索链。
- 缺少 `reference`：只运行三个无参考指标；适合框架联调和趋势观察，不适合作为正式回归门禁。
- 兼容旧字段 `input`、`actual_output`、`retrieval_context`、`expected_output`。

`retrieved_contexts` 必须保存最终顺序。Context Precision 是排序敏感指标，如果把 chunk
改成集合、排序后再保存，测到的就不再是线上检索质量。

## 4. 在页面创建、继续和查看测评

进入工作台后，点击左侧的 **RAG** 进入 RAG 聚合入口，再切到 **测评管理**。当前页面将
**黄金数据集** 和 **测评列表** 拆成两个独立视图，避免数据集维护、任务运行和结果排查混在一起。

### 4.1 黄金数据集

在 **黄金数据集** 视图中上传 JSON / CSV / Excel 文件。上传后后端会校验并保存为黄金数据集，
页面可预览样本问题、黄金答案、分类、难度和问题类型。

推荐每条样本至少包含：

- `question`：问题。
- `ground_truth`：黄金答案。
- `contexts`：黄金答案依赖的参考上下文数组。

创建测评时，系统会将所选数据集快照写入测评记录。后续即使原数据集被删除或更新，历史测评仍能
追溯当时使用的问题、黄金答案和上下文。

### 4.2 创建测评

在 **测评列表** 视图点击 **创建新测评**，填写：

- 测评名称。
- 黄金数据集。
- 并发数，范围为 1 到 20。
- 通过阈值，默认 0.7。
- RAGAS 指标。
- 可选模型参数：`模型 URL`、`API Key`、`Model`。

模型参数全部可留空。留空时使用配置文件中的 `LLM_BASE_URL`、`LLM_API_KEY` 和
`RAGAS_JUDGE_MODEL`；`RAGAS_JUDGE_MODEL` 留空时继续回退到 `LLM_MODEL`。如果在页面填写
模型参数，只影响本次测评，不会修改配置文件。

创建成功后任务在后台运行。测评列表和详情面板每 3 秒轮询一次运行状态，展示进度百分比、状态、
错误信息和总分。

测评执行被提交到专用后台线程池，不在 FastAPI 主事件循环中直接运行。Ragas、RAG 端点或大模型 SDK
内部即使出现同步阻塞，也只会影响测评线程，不应阻塞刷新测评列表、查看详情、聊天等其它业务接口。

单个测评内部会按 `concurrency` 启动样本级 worker 线程并发执行。每个 worker 负责一条样本的
RAG 请求、必要的主 LLM 生成、Ragas 指标计算；主测评线程负责收集完成结果，写入 `partialCases`，
更新进度，最后调用 `build_report` 汇总所有样本。`concurrency` 最高限制为 20，建议根据模型限流、
RAG 端点承载能力和日志量逐步调大。

### 4.3 断点继续与失败重试

测评执行过程中会持续将已完成样本写入
`DATA_DIR/EVALUATION_RESULTS_DIR/rag_runs/<evaluation-id>.json` 的 `partialCases` 字段。
服务重启时，状态为 `queued` 或 `running` 的任务会自动重新入队，并从 `partialCases` 后继续执行。

如果任务进入 `failed` 状态，可以在 **测评列表** 或详情面板点击 **继续执行**。继续执行时可以重新填写
`模型 URL`、`API Key` 和 `Model`：

- 已完成样本不会重跑。
- 未完成样本使用新的模型参数继续执行。
- 不填写模型参数时，继续使用配置文件默认值。
- 继续执行会清空旧错误、重置完成时间，并重新生成模型快照和最终报告。

综合分是本次所有成功执行指标的平均值，只适合快速观察，不能代替逐阶段诊断。阶段分的聚合规则为：

| 阶段 | 使用指标 | 无黄金答案时 |
|---|---|---|
| 检索召回 | Context Recall | 暂无分数 |
| 排序过滤 | 优先使用 Context Precision With Reference，否则使用 Without Reference | 使用无参考版本 |
| 事实支撑 | Faithfulness | 正常计算 |
| 答案质量 | Answer Relevancy 与 Factual Correctness 的可用分数平均值 | 仅使用 Answer Relevancy |

页面创建的记录按用户隔离，默认保存在
`DATA_DIR/EVALUATION_RESULTS_DIR/rag_runs/<evaluation-id>.json`。接口返回测评详情时会对
`modelConfig.apiKey` 脱敏；本地任务文件需要保存本次覆盖的 key，以便失败后继续执行和服务重启后
断点恢复。

### 4.4 测评日志与排查

测评日志使用 `apis` logger 输出。日志不会打印大模型 base URL，也不会打印 API key。重点记录：

- 任务开始：测评 ID、名称、执行模式、样本数、已完成样本数、指标、裁判模型、并发数、阈值。
- 当前样本：样本序号、总数、样本 ID、问题、黄金答案、参考上下文摘要、难度、分类、问题类型。
- RAG 请求：当前样本调用的 RAG endpoint 路径和问题摘要，只打印路径，不打印 `http://0.0.0.0:8081` 这类 scheme、host、port。
- RAG 响应：当前样本的 RAG 答案和检索上下文摘要。
- 主 LLM 请求：模型名、问题、上下文数量、上下文字数、提示词长度。
- 主 LLM 结果：生成回答摘要。
- 测评 LLM 请求：裁判模型、指标名、阈值、传给 Ragas 指标的参数摘要。
- 测评 LLM 结果：指标分数、是否达标、Ragas 返回原因。
- 测评 LLM 失败：指标名、样本 ID 和异常信息。

典型日志关键字：

```text
RAG 测评开始
RAG 测评执行当前数据
RAG 测评跳过已完成数据
RAG 测评RAG请求
RAG 测评RAG响应
RAG 测评主LLM请求
RAG 测评主LLM结果
RAG 测评LLM请求
RAG 测评LLM结果
RAG 测评LLM失败
```

日志中的长文本会截断并标注原始字符数，避免一个超长上下文把日志打爆。排查单条失败样本时，优先按
`evaluation=<evaluation-id>` 和 `sample=<sample-id>` 过滤。

## 5. 命令行运行评估

```bash
# 只检查依赖、配置和数据格式，不产生模型调用费用
python -m app.evaluation.offline_eval_ragas --validate-only

# 使用内置 smoke 数据跑通链路
python -m app.evaluation.offline_eval_ragas

# 使用正式数据
python -m app.evaluation.offline_eval_ragas \
  --dataset path/to/golden.json \
  --threshold 0.75 \
  --output var/evaluations/ragas-golden.json

# 调试时只运行前 10 条
python -m app.evaluation.offline_eval_ragas \
  --dataset path/to/golden.json \
  --max-samples 10
```

默认报告路径为 `DATA_DIR/EVALUATION_RESULTS_DIR/ragas_eval_results.json`。当前
`--threshold` 是所有指标共用的工程门槛，默认值为 `0.7`。它不是 Ragas 官方统一标准；
正式阈值应根据人工标注、历史基线、业务风险和指标方差校准。

## 6. Faithfulness：忠实度

### 6.1 代表什么

Faithfulness 判断 `response` 中的事实断言是否能从 `retrieved_contexts` 推导出来。
Ragas 会先把回答拆成若干断言，再逐条判断上下文是否提供支持。可近似理解为：

```text
Faithfulness = 上下文可支持的回答断言数 / 回答断言总数
```

输入字段：`user_input`、`response`、`retrieved_contexts`。

它主要测“是否有依据”，不测依据本身是否符合黄金答案，也不测回答是否覆盖了问题的全部
要求。一个非常简短但有依据的回答可能忠实度很高，却依然不完整。

### 6.2 低分通常说明什么

- 模型使用自身知识补充了上下文中不存在的信息。
- 上下文只支持部分结论，模型把不确定信息表达成了确定事实。
- 检索结果包含冲突内容，模型进行了无依据的取舍或拼接。
- chunk 太长、噪声太多，模型没有正确识别可用证据。
- 回答中的数字、时间、实体或因果关系与上下文不一致。

### 6.3 如何定位

1. 将回答拆成最小事实断言，例如“产品 A 在 2025 年发布”应拆为实体、事件和时间。
2. 为每个断言标记支持它的 chunk 编号。
3. 没有证据的断言标记为“模型先验”，有冲突证据的标记为“证据冲突”。
4. 检查同一用例的 Context Precision。如果 Precision 也低，应先减少上下文噪声。
5. 检查 Factual Correctness。如果忠实度高但正确性低，问题可能是上下文或黄金答案覆盖。

### 6.4 如何提高分数

生成侧：

- 在生成提示词中明确要求“仅依据给定上下文回答；证据不足时说明无法确定”。
- 要求关键结论引用 chunk 编号，生成后再做一次“断言到证据”的自检。
- 降低 temperature，减少事实型问题上的随机扩写。
- 对数字、日期、专有名词增加二次核对步骤。
- 将“拒答正确”纳入提示词和黄金集，不强迫模型在证据不足时给出答案。

检索侧：

- 减少无关或冲突 chunk，优先优化 Context Precision。
- 保留标题、章节、时间和来源信息，让模型能判断证据边界与新旧版本。
- 对长 chunk 重新切分，避免一个 chunk 同时混合多个主题。

不要通过让回答变得极短来“刷高”忠实度。应同时观察 Answer Relevancy 和 Factual
Correctness，保证回答既有依据又完整正确。

参考：[Ragas Faithfulness 文档](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/)。

## 7. Answer Relevancy：回答相关性

### 7.1 代表什么

Answer Relevancy 判断回答是否对准用户问题。Ragas 会从 `response` 反向生成若干可能的
问题，再计算这些问题与原始 `user_input` 的 Embedding 相似度并取平均。直觉是：如果只看
回答就能反推出原问题，回答通常比较切题。

输入字段：`user_input`、`response`。该指标需要裁判 LLM 和 Embedding 模型，不使用
`reference`，也不直接检查事实真伪。

### 7.2 低分通常说明什么

- 回答只覆盖了复合问题的一部分。
- 回答包含大量背景、免责声明或重复内容，核心答案不突出。
- QueryRewriter 改变了原问题意图，检索和回答都围绕错误方向展开。
- 模型回答了相关主题，但没有回答用户要求的比较、原因、步骤或具体数值。
- 问题与回答语言、术语或实体不一致，导致反向问题的语义偏离。

### 7.3 如何定位

1. 将原问题拆成“主题、动作、约束、输出格式”四部分。
2. 检查回答是否逐项覆盖，例如“比较 A/B 并给建议”不能只介绍 A/B。
3. 查看 QueryRewriter 的变体，确认没有丢失实体、时间范围、否定词和限定条件。
4. 删除回答中的背景段落后人工判断是否更直接；若是，问题在答案组织而不是召回。
5. 对问题按 FACTUAL、COMPLEX、SPECIFIC 分类统计，定位低分集中在哪一类。

### 7.4 如何提高分数

- 提示主模型先给直接结论，再给依据和补充说明。
- 对复合问题生成检查清单，确保每个子问题都有明确答案。
- 限制无关背景、重复总结和模板化客套语。
- 对 `SPECIFIC` 类问题减少查询扩展，避免 `QueryRewriter` 引入主题漂移。
- 对比较、流程、列表类问题使用稳定的输出结构。
- 优化 Embedding 模型前先固定测试集，因为更换 Embedding 会直接改变这个指标的尺度。

Answer Relevancy 高不代表答案正确。例如一个围绕问题展开但事实错误的回答仍可能高分，
必须与 Faithfulness 和 Factual Correctness 联合判断。

参考：[Ragas Answer Relevancy 文档](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/answer_relevance/)。

## 8. Context Precision Without Reference：无参考上下文精确率

### 8.1 代表什么

该指标判断每个 `retrieved_contexts` 是否有助于支撑当前 `response`，并奖励相关 chunk
排在更前面。它对顺序敏感：相关 chunk 越早出现，得分通常越高。

可把它理解为一种平均精确率：在每个被判定为相关的排名位置 `k` 计算
`Precision@k = 前 k 个结果中的相关结果数 / k`，再对这些位置的 Precision 取平均。
所以同样一组 chunk，仅交换前后顺序也会改变分数。

输入字段：`user_input`、`response`、`retrieved_contexts`。

“Without Reference”意味着它把当前回答当作判断 chunk 是否有用的依据。回答如果本身
错误或遗漏关键信息，这个指标也可能给出误导性高分。因此它适合黄金集到位前做趋势观察，
不能替代带参考版本。

### 8.2 低分通常说明什么

- 初召回引入了大量只在关键词上相似、实际不能回答问题的 chunk。
- RRF 把多个查询变体共同出现但价值不高的 chunk 推到了前面。
- Dynamic TopK 的阈值过松，低质量结果进入最终上下文。
- LLM Relevance Filter 没有过滤掉高相似度噪声。
- chunk 太大，一个片段中相关内容占比很低。
- 元数据过滤不足，其他文件、章节或时间版本的内容占据前排。

### 8.3 如何定位

1. 保存并比较四个阶段的列表：原始向量召回、RRF 后、Dynamic TopK 后、LLM Filter 后。
2. 对最终 top-k 逐条标记“直接支撑、仅主题相关、无关、冲突”。
3. 记录第一个无关 chunk 的排名以及无关 chunk 占比。
4. 比较原问题与每个查询改写的召回结果，定位哪个变体引入噪声。
5. 检查 `file_id`、章节和时间过滤是否在搜索阶段生效。

### 8.4 如何提高分数

- 引入或调优 cross-encoder/LLM reranker，而不是只依赖向量相似度。
- 基于验证集调整 `top_k`、`min_score` 和 `drop_ratio`，每次只改一个变量。
- 对 FACTUAL 问题保留多查询，对 SPECIFIC 问题减少查询扩展。
- 让标题、章节路径、文档类型等元数据参与检索和排序。
- 调整 chunk 大小与 overlap，让每个 chunk 尽量围绕单一语义主题。
- 构造 hard negative：关键词高度相似但答案错误的片段，用于验证 reranker。

本项目特别需要注意：`RetrievalPipeline.retrieve()` 当前先从共享 Collection 取 top-k，
随后才在 Python 中按 `file_id` 过滤。其他文件的结果可能提前占满候选位。若 Precision 或
Recall 在多文件环境明显下降，应优先把 `file_id` 标量过滤下推到 Milvus 搜索表达式。

参考：[Ragas Context Precision 文档](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_precision/)。

## 9. Context Precision With Reference：带参考上下文精确率

### 9.1 代表什么

带参考版本不再以当前回答为准，而是判断每个 chunk 是否有助于生成 `reference`，并衡量
相关 chunk 是否排在无关 chunk 之前。它更适合正式黄金集，因为主模型回答错误时不会反过来
污染检索质量判断。

它与无参考版本使用相同的排序思想，区别只在于“相关”的判定依据从 `response` 换成了
`reference`。

输入字段：`user_input`、`reference`、`retrieved_contexts`。

### 9.2 低分通常说明什么

- 黄金答案所需证据存在，但排序靠后。
- 最终上下文混入大量与黄金答案无关的片段。
- 查询改写、RRF 权重或相似度排序偏向了错误主题。
- 黄金答案包含语料库中不存在的信息，导致所有 chunk 看起来都不相关。
- `reference` 写得过度详细，包含并非业务必需的事实。

### 9.3 如何定位

1. 将 `reference` 拆为原子事实，并为每个事实标记支持它的 chunk。
2. 查看支持 chunk 的实际排名，区分“已召回但靠后”和“完全未召回”。
3. 前者归 Precision/排序，后者归 Recall/初召回，不要混在一起调参数。
4. 检查低分是否集中在表格、长文档、跨章节问题或特定文档类型。
5. 人工复核 `reference` 是否忠于语料，排除黄金答案标注错误。

### 9.4 如何提高分数

- 为 reranker 增加与黄金事实匹配的训练或 few-shot 样本。
- 基于黄金集网格搜索 TopK、相似度阈值、RRF 的 `k` 和候选数。
- 将查询中的实体、章节、时间范围转成结构化过滤条件。
- 对标题与正文分别建权重，避免短标题或公共术语主导相似度。
- 记录每次调整的 Precision 与 Recall，防止通过缩小 TopK 提高 Precision 却损失 Recall。

优化目标不是“返回越少越好”，而是在不丢失必要证据的前提下，让高价值证据尽量靠前。

## 10. Context Recall：上下文召回率

### 10.1 代表什么

Context Recall 判断黄金答案中的必要事实有多少能由检索上下文支撑。Ragas 会把
`reference` 拆成若干断言，再检查每条断言能否归因到 `retrieved_contexts`：

```text
Context Recall = 上下文可支持的黄金答案断言数 / 黄金答案断言总数
```

输入字段：`user_input`、`reference`、`retrieved_contexts`。它必须有 `reference`。

### 10.2 低分通常说明什么

- 知识库根本没有黄金答案所需信息。
- 文档解析丢失了表格、图片文字、页眉标题或关键段落。
- chunk 切分把一个完整事实拆散，任何单个 chunk 都无法支撑结论。
- Embedding 对领域术语、缩写、编号或精确实体召回能力不足。
- TopK 太小或相似度阈值太高，正确 chunk 在候选阶段被截断。
- 查询改写数量不足，或者改写遗漏了关键限定条件。
- 先取共享 Collection 的 top-k 再按 `file_id` 过滤，导致目标文件候选被挤出。

### 10.3 如何定位

1. 把 `reference` 拆成事实清单，为每条事实搜索原始语料。
2. 原始语料不存在：归因到知识覆盖或黄金答案错误。
3. 原始语料存在但索引中不存在：归因到解析、清洗、切块或入库。
4. 索引中存在但大候选集找不到：归因到查询或 Embedding 初召回。
5. 大候选集存在、最终 top-k 消失：归因到 RRF、阈值、排序或过滤。
6. 按问题类型和文档类型统计漏召回事实，避免只修单个样本。

### 10.4 如何提高分数

语料与索引：

- 补齐缺失文档，增加索引完整性检查和入库数量监控。
- 修复 PDF 表格、扫描件 OCR、标题层级和跨页文本解析。
- 调整 chunk 大小和 overlap，保留标题、章节路径及相邻语义。
- 对领域缩写、产品编号和同义词增加规范化字段。

查询与检索：

- 使用原问题、多查询改写和关键词检索组成混合召回。
- 对精确实体使用 BM25/关键词通道，向量检索负责语义表达差异。
- 在 Precision 尚可时提高候选 TopK，再交给 reranker 收敛。
- 把 `file_id`、租户、版本等过滤条件下推到向量数据库。
- 对漏召回样本建立固定回归集，比较不同 Embedding 模型。

Recall 优化通常会带来更多噪声，因此提高 Recall 后必须重新检查 Context Precision，
不能只通过无限增大 TopK 获得表面改善。

参考：[Ragas Context Recall 文档](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall/)。

## 11. Factual Correctness：事实正确性

### 11.1 代表什么

Factual Correctness 比较 `response` 与 `reference` 的事实重合度。Ragas 将两者拆成原子
断言，并统计：

```text
TP：回答中存在、黄金答案中也存在的断言
FP：回答中存在、黄金答案中不存在或冲突的断言
FN：黄金答案中存在、回答中遗漏的断言

Precision = TP / (TP + FP)
Recall    = TP / (TP + FN)
F1        = Precision 与 Recall 的调和平均
```

当前代码使用 Ragas 默认 `mode="f1"`，同时惩罚错误新增和事实遗漏。输入字段为
`response`、`reference`；它不读取 `retrieved_contexts`。

### 11.2 低分通常说明什么

- 回答遗漏黄金答案中的关键事实，形成 FN。
- 回答包含黄金答案没有或与之冲突的事实，形成 FP。
- 检索上下文不完整，模型没有获得回答所需证据。
- 上下文完整但模型没有正确抽取、计算或综合。
- `reference` 不完整、过时、粒度不一致，造成裁判误判。
- 数字单位、时间范围、条件限定或实体指代存在细微差异。

### 11.3 如何定位

1. 对 response/reference 做原子事实 diff，分别列出 TP、FP、FN。
2. 对 FN 检查 Context Recall：证据没召回就修检索，证据已召回就修生成完整性。
3. 对 FP 检查 Faithfulness：没有上下文证据是幻觉，有证据则可能是黄金答案不完整或冲突。
4. 对数字和计算类错误单独归类，不要与普通知识缺失混合统计。
5. 人工复核低分样本的 `reference`，确认黄金答案包含所有允许表达的等价事实。

### 11.4 如何提高分数

- 提示模型覆盖问题要求的所有子项，并在生成后执行遗漏检查。
- 对事实型回答使用“结论、证据、条件”结构，避免省略适用范围。
- 对数字、日期和单位增加确定性校验或工具计算。
- 若 Context Recall 低，先补召回；若 Faithfulness 低，先约束无依据新增。
- 改善黄金答案：包含必要事实与可接受同义表达，但不加入语料无法支持的内容。
- 高风险业务可将 `atomicity` 和 `coverage` 调为 `high`，获得更细粒度的事实检查；这会
  增加裁判调用成本和分数敏感度。

不要把 Factual Correctness 当作单独的“答案质量总分”。它不评价表达是否切题，也不
证明事实来自检索证据，所以必须联合 Answer Relevancy 与 Faithfulness。

参考：[Ragas Factual Correctness 文档](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/factual_correctness/)。

## 12. 指标组合诊断

组合比单项分数更有定位价值：

| 现象 | 常见结论 | 优先动作 |
|---|---|---|
| Recall 低，Precision 高 | 返回内容较干净，但漏掉必要证据 | 扩大和改善初召回，不要先缩小 TopK |
| Recall 高，Precision 低 | 必要证据已找到，但噪声很多或排序差 | reranker、阈值、元数据过滤、缩减最终 TopK |
| Recall/Precision 高，Faithfulness 低 | 证据足够，但生成模型仍无依据扩写 | 强化证据约束、引用和生成后校验 |
| Faithfulness 高，Factual Correctness 低 | 回答忠于上下文，但上下文不完整/错误，或回答遗漏黄金事实 | 先看 Recall，再检查语料与 reference |
| Factual Correctness 高，Faithfulness 低 | 模型可能靠自身知识答对，但没有使用检索证据 | 这是脆弱的“碰巧正确”，应修证据约束 |
| Answer Relevancy 高，Factual Correctness 低 | 很切题，但事实错误或不完整 | 做事实 diff，再按 FP/FN 处理 |
| Factual Correctness 高，Answer Relevancy 低 | 包含正确事实，但结构冗余或没有直接回应要求 | 优化答案组织和子问题覆盖 |
| 所有指标都低 | 数据、链路或裁判配置可能存在系统性问题 | 先人工检查 5 至 10 条样本和字段映射 |

推荐调优顺序：

1. 先修数据质量与 Context Recall，保证必要证据存在并能进入候选集。
2. 再修 Context Precision，让有效证据排在前面并减少最终上下文噪声。
3. 然后修 Faithfulness，确保每条回答断言有证据。
4. 最后结合 Answer Relevancy 与 Factual Correctness 优化完整性、直接性和事实表达。
5. 每轮只修改一个主要变量，用同一数据集和裁判配置重跑。

## 13. 如何阅读 JSON 报告

单条用例结构：

```text
cases[].metrics.<metric>.score
cases[].metrics.<metric>.passed
cases[].metrics.<metric>.reason
cases[].metrics.<metric>.optimization.owner
cases[].metrics.<metric>.optimization.idea
cases[].metrics.<metric>.optimization.actions
cases[].metrics.<metric>.optimization.next_step
```

顶层 `summary` 是各指标平均分、成功用例数和失败用例数；`optimization_plan` 按平均分
从低到高排列。排在第一位的指标不一定要立即修改，先用本教程的组合诊断确认它是否是上游
根因。例如 Factual Correctness 低可能只是 Context Recall 低的下游表现。

不要只看平均分。正式报告至少同时观察：

- 低于阈值的用例比例。
- 最低分用例和业务关键用例。
- 按问题类型、文档类型、语言、长度分组后的分数。
- P10/P50 等分位数，避免少量高分掩盖长尾问题。
- `failed_cases`，指标执行失败不能按 0 分或跳过后继续发布。

## 14. 黄金数据集建设建议

正式黄金集到位后，评估质量首先取决于标注质量：

1. 问题应来自真实业务分布，覆盖事实、比较、总结、跨章节和无法回答等类型。
2. `reference` 应包含回答问题所需的最小完整事实，不追求固定措辞。
3. 黄金答案必须能被当前知识库支撑；无法支撑的问题应明确标注期望拒答。
4. 保留简单、困难和 hard negative 样本，不要只保留能稳定答对的案例。
5. 每条样本使用稳定 ID，并记录业务类别、风险等级和数据版本。
6. 至少双人复核高风险样本，解决 reference 事实冲突和粒度不一致。
7. 单独保留一部分数据作为回归集，不用于日常参数搜索，防止对评估集过拟合。

建议先用 30 至 50 条高质量样本校准指标和裁判，再扩展规模。用人工判断检查“高分是否真的
好、低分是否真的差”，确认裁判与业务标准一致后再设置发布门槛。

## 15. 常见误区

- 把 Faithfulness 当成事实正确性：它只证明回答能被当前上下文支持。
- 把 Answer Relevancy 当成正确性：切题的错误答案仍可能高分。
- 用无参考 Precision 代替黄金集：错误 response 会污染 chunk 相关性判断。
- 只提高 TopK：可能提升 Recall，同时显著降低 Precision 和 Faithfulness。
- 只看均值：长尾失败往往才是生产事故来源。
- 同时更换主模型、裁判模型、Embedding 和检索参数：结果变化将无法归因。
- 为了得分缩短答案或删除必要事实：可能提高忠实度，却损害正确性和完整性。
- 忽略裁判失败：API 超时或结构化输出失败是评估失败，不代表业务得分为零。

Ragas 官方指标总览见
[Available Metrics](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/)。
