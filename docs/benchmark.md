# 记录真实试验，再比较流程

`aiga benchmark FILE` 汇总用户已经记录的 JSONL 试验。它不会运行模型、产生审美分数、补全未知费用或宣布哪种工具最好。

可把 `arm` 设为 `no-skill`、`original`、`combined`、`commercial`，分别表示无 Skill、原工具、组合工具和商业产品。名称是你的实验分组标签，不是内置排名。

## 输入与运行

每行是一条任务试验；空行允许。相同 `(arm, task_id, run_id)` 只允许出现一次。下面仅展示输入格式，**不是实际评测结果**：

```json
{"arm":"combined","task_id":"item-lantern","model":"exact-model-version-used","seed":42,"budget_usd":1.0,"run_id":"replicate-01","attempts":2,"accepted":false,"technical_pass":true,"engine_pass":null,"cost_usd":null,"review_minutes":4.5,"duration_seconds":180,"blind_preference":null}
```

```sh
aiga benchmark trials.jsonl
aiga benchmark trials.jsonl > benchmark-report.json
```

代码也可直接调用：

```python
from gameart.benchmark import benchmark_file
report = benchmark_file("trials.jsonl")
```

## 字段定义

| 字段 | 要求与含义 |
| --- | --- |
| `arm` | 必填字符串，流程或产品分组 |
| `task_id` | 必填字符串，冻结后的同一任务/题目编号；不同需求不能复用编号 |
| `model` | 必填字符串，实际使用的模型与版本；无法取得时明确写 `unknown` |
| `budget_usd` | 必填非负有限数，本次任务预先声明的费用上限，不是实际支出 |
| `run_id` | 必填字符串，重复试验编号；需配对的不同分组使用相同编号 |
| `attempts` | 必填非负整数，实际产生候选输出的尝试次数；没有提交生成可为 0，已接受输出至少为 1 |
| `accepted` | 必填布尔值，按预先规定的验收标准接受该任务；失败和放弃任务也必须记录 |
| `technical_pass` | 必填布尔值，文件技术检查是否通过 |
| `engine_pass` | 必填布尔值或 `null`；未执行或无法验证引擎时必须为 `null` |
| `seed` | 可省略或为 `null`；有记录时为非负整数，不能把未知值填 0 |
| `cost_usd` | 可省略或为 `null`；实际已知费用，包含该任务所有失败尝试，不能用预算替代 |
| `review_minutes` | 可省略或为 `null`；实际人工审阅、反馈与验收耗时，包含失败任务投入 |
| `duration_seconds` | 可省略或为 `null`；该任务开始到结束的实际耗时，包括返工 |
| `blind_preference` | 可省略或为 `null`；一次已记录盲评判断的 `win`、`tie`、`loss`，不能填自评分数 |

金额、时间都必须是有限非负数。布尔值不能代替数字，未知字段与重复 JSON 字段会被拒绝。任务被接受但技术/引擎检查明确失败时，记录会保留，同时计入 `accepted_with_failed_gates`，便于检查验收口径是否混乱。

## 指标口径

接受率与一次通过率都以**全部记录任务**为分母，失败、放弃和未生成任务不会被删去。一次通过仅指 `accepted == true` 且 `attempts == 1`。它依赖记录者完整保留失败样本，报告不能识别未被写入文件的失败。

`cost_usd.per_accepted` = 所有任务的已知费用总额 ÷ 接受任务数。只有该分组每条任务的费用都已知、且至少有一条接受任务时才输出数值。缺费用时，该值为 `null`；另列已知总额、缺失数量和明确标为下界的 `known_total_per_accepted_lower_bound`。全缺失时已知总额仍为 `null`，不会输出 0。人工审阅与耗时遵循相同规则；`mean_over_known_trials` 仅平均已知任务，不能理解为完整组平均。

引擎通过率单列已检查分母和未验证数量，不把 `null` 当成功。时间总额是各任务秒数相加，不能当作并行执行时的总墙钟耗时。

盲评只输出原始胜/平/负计数与缺失数。当前输入没有对手编号、评审身份认证与随机化证据，不能据此计算可信的产品排名或统计显著性。

## 两类比较必须分开

`end_to_end` 保留每个分组的全部任务，反映所提供样本中的整体交付结果。多模型、未知模型会标记 `model_confounded: true`。即使此标记为 false，也可能存在不同任务、预算、操作人员或参考素材造成的混淆。

`same_model_comparisons` 只在声明模型与预算一致时分组，再按 `task_id + run_id + seed` 匹配各分组共同拥有的试验。输出匹配任务、剔除数量以及匹配样本的指标，不拿不相同的题目直接比较。所有分组都缺 seed 时仍可按其余字段匹配，但 `seed_recorded_for_all_matched_blocks` 会明确为 false。未知模型不能进入此类比较。

字段一致只能证明记录中口径一致。相同输入素材、真正的模型版本、提示词预算、评审独立性和留出题目未泄漏仍需独立保存的实验协议与原始证据；报告不会推断这些条件已经满足。商业产品如果不公开模型，适合做整体方案比较，不能把差异单独归因于工作流。

开始正式试验前，固定题目、验收标准、预算、重复次数和终止规则；同时保存失败输出、实际费用来源与盲评原始记录。不要在看到结果后只保留获胜样本或更改题目口径。
