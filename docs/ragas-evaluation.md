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
EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1
EMBEDDING_API_KEY=ollama
EMBEDDING_MODEL=qwen3-embedding:8b
EMBEDDING_DIM=4096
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
- 缺少 `reference`：只运行 Faithfulness、Answer Relevancy 和无参考 Context Precision；适合框架联调和趋势观察，不适合作为正式回归门禁。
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

创建成功后任务在后台运行。测评列表和详情面板每 3 秒轮询一次运行状态，展示进度百分比、已完成样本数、
状态、错误信息和总分。进度按 `已完成样本数 / 总样本数` 计算并保留小数，例如 200 条数据每完成
1 条会增加 0.5%。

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
- RAG 请求：当前样本调用的 RAG endpoint 路径和问题摘要，只打印路径，不打印 `http://127.0.0.1:8080` 这类 scheme、host、port。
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
4. 检查同一用例的 Context Recall。如果 Recall 低，应先补齐必要证据。
5. 检查 Answer Relevancy。如果忠实度高但相关性低，问题通常在答案组织或问题理解。

### 6.4 如何提高分数

生成侧：

- 在生成提示词中明确要求“仅依据给定上下文回答；证据不足时说明无法确定”。
- 要求关键结论引用 chunk 编号，生成后再做一次“断言到证据”的自检。
- 降低 temperature，减少事实型问题上的随机扩写。
- 对数字、日期、专有名词增加二次核对步骤。
- 将“拒答正确”纳入提示词和黄金集，不强迫模型在证据不足时给出答案。

检索侧：

- 减少无关或冲突 chunk，避免干扰模型识别可用证据。
- 保留标题、章节、时间和来源信息，让模型能判断证据边界与新旧版本。
- 对长 chunk 重新切分，避免一个 chunk 同时混合多个主题。

不要通过让回答变得极短来“刷高”忠实度。应同时观察 Answer Relevancy 和 Context
Recall，保证回答既有依据、又切题，并且必要证据没有漏召回。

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
必须与 Faithfulness 和 Context Recall 联合判断。

参考：[Ragas Answer Relevancy 文档](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/answer_relevance/)。

## 8. Context Recall：上下文召回率

### 8.1 代表什么

Context Recall 判断黄金答案中的必要事实有多少能由检索上下文支撑。Ragas 会把
`reference` 拆成若干断言，再检查每条断言能否归因到 `retrieved_contexts`：

```text
Context Recall = 上下文可支持的黄金答案断言数 / 黄金答案断言总数
```

输入字段：`user_input`、`reference`、`retrieved_contexts`。它必须有 `reference`。

### 8.2 低分通常说明什么

- 知识库根本没有黄金答案所需信息。
- 文档解析丢失了表格、图片文字、页眉标题或关键段落。
- chunk 切分把一个完整事实拆散，任何单个 chunk 都无法支撑结论。
- Embedding 对领域术语、缩写、编号或精确实体召回能力不足。
- TopK 太小或相似度阈值太高，正确 chunk 在候选阶段被截断。
- 查询改写数量不足，或者改写遗漏了关键限定条件。
- 先取共享 Collection 的 top-k 再按 `file_id` 过滤，导致目标文件候选被挤出。

### 8.3 如何定位

1. 把 `reference` 拆成事实清单，为每条事实搜索原始语料。
2. 原始语料不存在：归因到知识覆盖或黄金答案错误。
3. 原始语料存在但索引中不存在：归因到解析、清洗、切块或入库。
4. 索引中存在但大候选集找不到：归因到查询或 Embedding 初召回。
5. 大候选集存在、最终 top-k 消失：归因到 RRF、阈值、排序或过滤。
6. 按问题类型和文档类型统计漏召回事实，避免只修单个样本。

### 8.4 如何提高分数

语料与索引：

- 补齐缺失文档，增加索引完整性检查和入库数量监控。
- 修复 PDF 表格、扫描件 OCR、标题层级和跨页文本解析。
- 调整 chunk 大小和 overlap，保留标题、章节路径及相邻语义。
- 对领域缩写、产品编号和同义词增加规范化字段。

查询与检索：

- 使用原问题、多查询改写和关键词检索组成混合召回。
- 对精确实体使用 BM25/关键词通道，向量检索负责语义表达差异。
- 在噪声可控时提高候选 TopK，再交给 reranker 收敛。
- 把 `file_id`、租户、版本等过滤条件下推到向量数据库。
- 对漏召回样本建立固定回归集，比较不同 Embedding 模型。

Recall 优化通常会带来更多噪声，因此提高 Recall 后必须抽查上下文质量和 Faithfulness，
不能只通过无限增大 TopK 获得表面改善。

参考：[Ragas Context Recall 文档](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall/)。

## 9. 指标组合诊断

组合比单项分数更有定位价值：

| 现象 | 常见结论 | 优先动作 |
|---|---|---|
| Context Recall 低，Faithfulness 低 | 必要证据没召回，生成只能猜或使用不充分证据 | 先补召回，再约束生成 |
| Context Recall 高，Faithfulness 低 | 证据已进入上下文，但模型仍无依据扩写或误用证据 | 强化证据约束、引用和生成后校验 |
| Faithfulness 高，Answer Relevancy 低 | 回答有依据，但没有直接覆盖用户问题 | 优化问题理解、答案结构和子问题覆盖 |
| Answer Relevancy 高，Faithfulness 低 | 很切题，但存在无证据断言 | 收紧提示词，要求证据不足时拒答或说明不确定 |
| Context Recall 低，Answer Relevancy 高 | 回答形式切题，但必要事实可能缺失 | 回到语料覆盖、切块和召回参数排查 |
| 所有指标都低 | 数据、链路或裁判配置可能存在系统性问题 | 先人工检查 5 至 10 条样本和字段映射 |

推荐调优顺序：

1. 先修数据质量与 Context Recall，保证必要证据存在并能进入候选集。
2. 再修 Faithfulness，确保每条回答断言有证据。
3. 最后结合 Answer Relevancy 优化完整性、直接性和答案组织。
4. 每轮只修改一个主要变量，用同一数据集和裁判配置重跑。

## 10. 如何阅读 JSON 报告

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
根因。例如 Faithfulness 低可能只是 Context Recall 低的下游表现。

不要只看平均分。正式报告至少同时观察：

- 低于阈值的用例比例。
- 最低分用例和业务关键用例。
- 按问题类型、文档类型、语言、长度分组后的分数。
- P10/P50 等分位数，避免少量高分掩盖长尾问题。
- `failed_cases`，指标执行失败不能按 0 分或跳过后继续发布。

## 11. 黄金数据集建设建议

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

## 12. 常见误区

- 把 Faithfulness 当成事实正确性：它只证明回答能被当前上下文支持。
- 把 Answer Relevancy 当成正确性：切题的错误答案仍可能高分。
- 缺少黄金答案时强行判断召回：Context Recall 必须依赖可靠的 `reference`。
- 只提高 TopK：可能提升 Recall，同时显著增加噪声并拉低 Faithfulness。
- 只看均值：长尾失败往往才是生产事故来源。
- 同时更换主模型、裁判模型、Embedding 和检索参数：结果变化将无法归因。
- 为了得分缩短答案或删除必要事实：可能提高忠实度，却损害正确性和完整性。
- 忽略裁判失败：API 超时或结构化输出失败是评估失败，不代表业务得分为零。

Ragas 官方指标总览见
[Available Metrics](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/)。
