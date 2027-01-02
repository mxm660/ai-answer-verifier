# 批 7 交付报告：JS 规则引擎移植 + 对账测试（第三阶段 · 浏览器插件）

> 状态：已交付，**停等归白与点墨审核**；未进批 8，未推送 GitHub。
> 硬约束核对：0 元（纯本地，无任何付费依赖）；判定语义/评分公式/阈值（0.30/0.90）零改动；
> 不破坏前两阶段（Python 179 测试复跑全过，插件代码只在 `extension/`）。

## 1. 交付内容

| 文件 | 说明 |
|---|---|
| `extension/engine.js` | Python 规则引擎逐函数移植：NFKC 归一 → 分句/小句 → 数字/日期/专名/否定事实抽取 → token 覆盖率 → 片段检索（门槛 0.30）→ 逐句判定 → 评分（`max(0,avg)*100`）。纯函数、零依赖、无 DOM、无任何网络 API；Node 与浏览器（MV3）均可直接运行 |
| `extension/tests/py_ground_truth.py` | 对账基准生成：用 Python SDK 门面（`enable_model=False` 规则模式）跑 5 组样本，输出真实报告 JSON。**不是 Mock——是 Python 引擎的真实执行结果**；0 次网络请求（脚本内断言 mode=rule、model_calls=0、ledger 空） |
| `extension/tests/reconcile.test.mjs` | Node 测试主脚本，一条命令跑完：`node extension/tests/reconcile.test.mjs` |

## 2. 接口对齐

`engine.verify(answer, sources[, options])` 与 Python SDK 门面 `verify()` 语义一致：

- `sources` 每项接受 `string` 或 `{title, content, url}`；元素缺 `content`、`sources` 非列表等输入校验报错，与 SDK 的 TypeError/ValueError 行为对齐；
- 返回与 `VerifyReport.to_dict()` 同构：逐句 `results`（label/confidence/reason/method/snippets/retrieval_max_score）、`score`、`average_weight`、`label_counts`、`mode`（恒为 `"rule"`）、`mode_display`、`model_calls`（恒 0）、`ledger`（恒空）、`notes`；
- 插件第一版只有规则模式（模型增强不在本阶段，计划书 §5 已明示浏览器放 Key 的风险留后续设计）。

移植过程中为跨语言一致性新写的辅助函数：`pyFormatG6`（模拟 Python `%.6g`，保证数字 token key 如 `1.25e+09` 两端一致）、`pyRound`（模拟 Python `round`）。

## 3. 对账结果（核心验收）

对账方式：**运行时实测对账**——Node 脚本实时调用 `py_ground_truth.py` 拿 Python 当前输出，再跑 JS 引擎对同一输入，逐字段比对。不落任何预生成结果文件，Python 侧改动会立刻在对账中暴露。

5 组样本全部通过：

| 样本 | 期望分数 | 实测 | 逐句判定 | 对账 |
|---|---|---|---|---|
| 后母戊鼎（模型自加意义） | 50.0 | 50.0 | 有支撑 / 无支撑 | ✅ |
| 布达拉宫（四类价值） | 50.0 | 50.0 | 有支撑 / 无支撑 | ✅ |
| 全对（固定示例） | 100 | 100.0 | 有支撑 × 3 | ✅ |
| 含编造（固定示例） | 66.7 | 66.7 | 有支撑 / 有支撑 / 无支撑 | ✅ |
| 改数字矛盾（固定示例） | 0 | 0.0 | 矛盾 / 有支撑 | ✅ |

对账粒度：逐句**标签、置信度、判定方式、理由全文、命中片段（含 source_index/text/start/end/score）、最高相似度**，以及总分、平均权重、四类计数、模式——全部与 Python 输出逐字节一致（理由里的中文文案与数值格式化 `%.2f` 均复刻）。

## 4. 测试用例数与结果

- 总计 **37 个用例全过（0 失败）**：
  - 跨语言对账 25 个（5 组样本 × 5 项检查：Python 基准 0 调用核查、分数/模式、逐句判定、四类计数、期望分数）；
  - JS 单元 12 个（拆句过滤与小数保护、复合句标记、数字换算、日期三写法、否定掩码、日期比较语义、数字兼容口径、覆盖率子串规则、评分公式与截断、输入校验、engine.js 源码无网络 API 静态扫描）。
- 运行命令：`node extension/tests/reconcile.test.mjs`（Node 22.23.4 实测，约 1.5s，含 Python 基准生成）。
- **Python 全量 179 测试复跑全过**：`Ran 179 tests in 14.706s, OK`（0 失败 0 错误）。

## 5. 0 网络请求核实

- Python 对账基准：`enable_model=False`，脚本内断言 `mode=="rule"`、`model_calls==0`、`ledger==[]`（对账测试第一项检查，5 组全过）；
- JS 引擎：源码无 `fetch(` / `XMLHttpRequest` / `new WebSocket`（对账测试静态扫描用例保证）；评分 notes 明示「未发起任何网络请求」；
- 全程未发起任何真实模型调用，本次批 7 真实成本 **¥0**。

## 6. Mock 与真实标识

- **真实**：对账基准（Python 引擎真实执行）、JS 引擎真实运行、Python 179 全量测试；
- **Mock**：本批无。历史沿用的 Mock 仅存在于既有 Python 测试（gateway 测试用 Mock LLM，已在批 1 报告声明），本批未新增任何 Mock。

## 7. 已知移植差异（如实声明，不影响对账样本）

1. **增补平面字符**：JS 字符串为 UTF-16，emoji 等增补平面字符的 `start/end` 偏移与 Python 码点偏移不一致（判定文本本身不受影响）；本仓库样本与测试数据不含此类字符。
2. **空白字符集**：JS `\s` 比 Python `isspace()` 多 `\ufeff`、少 `\x1c-\x1f`；仅当文本含这些控制字符时 strip 行为可能不同。
3. **rounding 平局**：`pyRound` 按双精度实值的十进制最近值取整，与 Python `round` 仅在十进制恰为正中平局且二进制可精确表示时处理不同（Python 取偶数）；对账数据未触及。
4. 专名词表未登录「后母戊鼎/布达拉宫」这类专名是 Python 版既有限制，移植保持一致（未偷偷扩表）。

## 8. 环境说明（如实记录）

- 本机 PATH 上的 `python` 在 2027-01-02 已变为 WorkBuddy 新内置解释器（3.13.12），未装 streamlit/mcp（首跑暴露 2 个 import error，非代码问题）；已改用工作区 `.venv` 复跑全量（给 `.venv` 补装了 `[mcp]` 依赖，`Ran 179 tests OK`）。CI（GitHub Actions）不受本机环境变化影响。
- WorkBuddy MCP 连接器用的 `.venv-mcp` 未改动，连接不受影响。

## 9. 批 8 前瞻（不实现）

`manifest.json`（MV3）、`sidepanel.html/js/css`、`background.js`（右键菜单 + 侧边栏开关）；侧边栏直接复用本批 `engine.verify()`；无出处时明示「无出处可核」不硬判。权限清单逐项说明按计划书批 8 验收执行。
