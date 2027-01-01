# AI 回答核查器 · 批 4 交付报告（第二阶段：SDK 打包与公共 API）

> 交付范围：`pyproject.toml`、SDK 公共 API 门面 `ai_answer_verifier.py`、`answer-verify` 命令行 `sdk_cli.py`、SDK/CLI 测试、README SDK 快速开始。
> 本批不包含 MCP 服务器与审计导出（按计划留给批 5/批 6）；未对外发布（不传 PyPI、不推 GitHub、不部署公网）。

## 一、一页说明

**SDK 门面（`ai_answer_verifier.py`，唯一推荐入口）**

```python
verify(answer, sources, *, enable_model=True, max_model_calls=5) -> VerifyReport
```

- `sources` 每项接受 **str** / **`{"title","content","url"}` dict** / **`Source`**，语义与网页版一致；不接受单个字符串/字典直接传（明确 TypeError，避免误用）。
- 返回 `VerifyReport`，`report.to_dict()` 可直接 JSON 序列化（含逐句判定、置信度、理由、命中片段与相似度、总分、四类计数、模式、模型调用账本）；`VerifyReport.from_dict` 可还原。
- **硬约束钳制**：`max_model_calls` 是单次核查模型 HTTP 尝试上限（重试占额度），类型必须是 int；>5 钳为 5，<1 钳为 1。SDK 不可能放大预算。
- **Key 只走环境变量 `ZHIPU_API_KEY`**：门面内部 `Gateway.from_env(budget=...)` 构造（构造本身不发请求）；无 Key 时规则模式完整可跑，`report.mode`/`mode_display` 永远明示实际模式。
- 另提供 `report_to_json()` 便捷序列化函数；`engine/`、`llm/` 内部模块不建议直接依赖（签名可能随版本调整）。

**CLI（`answer-verify`，`sdk_cli.py`）**

- 输入方式（二选一）：① `--input FILE|-`（JSON：`{"answer": str, "sources": [str|dict], "enable_model": bool?}`；未给输入参数时默认读标准输入 JSON）；② `--answer-file FILE [-]` + 可选 `--sources-file FILE [-]`（出处文件用只含 `---` 的行分隔）。
- 输出：默认人类可读摘要（含四类计数、模式、HTTP 尝试、逐句判定与片段、免责说明）；`--json` 输出与 `to_dict()` 一致的完整 JSON。
- 退出码：**0 = 核查完成**（判定结果好坏不影响）；**2 = 输入错误**（缺/空回答、文件不存在、JSON 不合法、`--max-model-calls` 越界、参数非法等）；1 = 内部错误。
- 其他：`--rule-only` 强制规则模式（0 网络请求）；`--version` 输出 `answer-verify 0.2.0`。

**打包（`pyproject.toml`）**

- 包名 `ai-answer-verifier`，版本 **0.2.0**，`requires-python >= 3.10`，Apache-2.0。
- **SDK 核心零第三方依赖**（仅标准库）；网页版依赖 Streamlit 放入可选附加组：`pip install "ai-answer-verifier[web]"`。这样 SDK 用户不用拖 57 秒的 Streamlit 安装（本批新 venv 实测 `pip install -e .` 仅 8 秒）。
- 入口点：`answer-verify = sdk_cli:main`；安装内容：`ai_answer_verifier`/`models`/`config`/`sdk_cli` 模块 + `engine`/`llm`/`audit`/`samples` 包（含样本 JSON 数据文件）。`ui/`、`app.py` 属网页层，不随 SDK 安装。
- **判定语义零改动**：本批未触碰 `engine/`（judging/评分/阈值）、`llm/gateway.py`、`models.py` 的任何逻辑，只新增门面与 CLI 两个新文件 + 打包定义。

## 二、逐项验收报告（全部实测）

| 验收项 | 结果 | 实测证据 |
|---|---|---|
| 1. 全新 venv `pip install -e .` 后 README 5 行示例原样跑通 | **通过** | 新 venv（Python 3.13.14）安装 8 秒；README 示例原样输出：`分数: 100.0 \| 模式: 规则模式 \| 计数: {'有支撑': 2, '无支撑': 0, '矛盾': 0, '不确定': 0}`，两条判定均「有支撑」，与报告一致 |
| 2a. 无 Key 时 SDK 规则模式可跑且模式明示 | 通过 | `enable_model=False` 与无 Key 输入均 `mode=rule`、`model_calls=0`、`blocked_calls=0`、账本空；`mode_display="规则模式"` |
| 2b. 有 Key 时单次 ≤5 次封顶仍生效 | 通过（新接线补 1 次真实调用） | 经 SDK 真实调用 GLM-4-Flash 1 次：`max_model_calls=1` → `budget_limit=1`、`model_calls=1`、HTTP 200、账本 `seq=1 attempt=1 status=ok latency_ms=1859 tokens=234/53/287`；传入 `max_model_calls=99` 被钳制为 5（SDK 测试断言）。超限阻塞路径本身批 3 已用真实 7 句组 + Mock 双向验证，本批 gateway 未改 |
| 3. 两组真实样本经 SDK 判定不变 | **通过** | 新 venv 经门面调用（`enable_model=False`）：`houmuwu_added_significance` → 有支撑/无支撑、50.0、矛盾 0、`mode=rule`、`model_calls=0`；`potala_four_values` → 有支撑/无支撑、50.0、矛盾 0；均与 `expected_labels`/`expected_score` 一致。SDK 单测同断言 |
| 4. CLI 三种输入方式与退出码实测 | **通过** | 见下表 |

**CLI 实测矩阵（全新 venv 的 `answer-verify.exe`）**

| 场景 | 输入 | 退出码 | 观察输出 |
|---|---|---:|---|
| 纯文本文件模式（正常） | `--answer-file` + `--sources-file` + `--rule-only` | **0** | 人类摘要：规则模式、100.0、有支撑 1 |
| JSON 标准输入（正常） | 管道 JSON + `--json` | **0** | 合法 JSON 报告（score 100.0、mode rule、budget 5） |
| 参数错误：文件不存在 | `--answer-file no_such_file.txt` | **2** | stderr `输入错误: 文件不存在或不可读：…` |
| 参数错误：空标准输入 | 无参数 + 空 stdin | **2** | `输入错误: 标准输入为空…` |
| 参数错误：`--max-model-calls 9` | 越界 | **2** | `输入错误: --max-model-calls 必须在 1–5 之间…` |
| 输入错误：JSON 缺 answer / JSON 不合法 / 顶层非对象 / 两输入方式同给 / 未知参数 | 单测覆盖 | **2** | `tests/test_sdk_cli.py` 19 用例全过 |

## 三、测试与成本/调用报告

- **全量测试（主环境）**：`python -m unittest discover -s tests -t .` → **Ran 157 tests in 3.477s, OK**（0 失败 0 错误；Python 3.13.14）。原 119 个全部保留且通过；新增 `test_sdk` 19 + `test_sdk_cli` 19 = 38 个。
- **全新 venv 测试**：SDK 不装 Streamlit，故在新 venv 运行不依赖 Streamlit 的 12 个模块 → **140 个测试全部通过（0.216s）**；`test_app`(10) 与 `test_presentation`(7) 需 Streamlit，仅在主环境运行（主环境全量 157 已含）。这是 SDK 零依赖设计的直接结果，如实记录。
- **真实模型调用（本批）**：**1 次**（验收 2b 新接线必需），HTTP 200，延迟 1859ms，tokens 234/53/287（total 287），`mode=model`；账本不含 Key（已断言无 `ZHIPU`/`Bearer` 字样）。
- **真实成本**：按 GLM-4-Flash 免费档假设 **¥0**；**未登录智谱控制台核对当期账单/额度**，不作为已验证承诺。累计真实调用：批 3 七次 + 本批一次 = 八次，全部成功。
- **Mock 与真实分开标识**：SDK/CLI 单测全部为规则模式或无模糊断言输入，0 次模型请求；未用 Mock 冒充真实结果。

## 四、已知问题与未验证项

**未验证项**

1. **真实 429 限流行为与账单口径**（沿承批 3）：仍未触发、未核对账单；本批未新增该验证。
2. **打包仅在 Windows + Python 3.13.14 + pip（本机缓存）实测**：其他操作系统、Python 3.10–3.12、冷缓存安装、`pip install`（非 editable）未验证。
3. **SDK 网页可选组 `[web]` 未在新环境实测安装**（主环境已有 Streamlit；组定义与 requirements.txt 一致，静态核对）。
4. 门面 docstring 中的 doctest 示例未接入 doctest 运行器（数值已人工核对与实测一致）。

**已知限制**

1. SDK 是**本地 editable 安装**，不上传 PyPI（硬约束）；`pip install -e .` 后源码目录移动/重命名会使安装失效。
2. 包内含 `engine/`/`llm/` 内部模块（未做命名空间隔离），"门面唯一入口"是**约定**而非强制：使用者仍可 import 内部模块；稳定性承诺只覆盖 `ai_answer_verifier` 公共 API。
3. CLI 纯文本出处切分依赖 `---` 分隔行；出处正文本身含 `---` 行时会被误切（JSON 输入无此限制）。
4. CLI 不写历史库（网页版才有 SQLite 历史）；CLI 的 `enable_model` 默认 True，无 Key 自动规则模式，有 Key 且出现模糊断言时会真实调用（可用 `--rule-only` 关闭）。
5. 判定引擎既有限制（词面匹配保守、复合句整句不确定、专名词表覆盖有限等）原样继承，见 README 与批 1/3 报告。

## 五、改动文件清单

- 新增：`pyproject.toml`(46 行)、`ai_answer_verifier.py`(168 行)、`sdk_cli.py`(265 行)、`tests/test_sdk.py`(184 行)、`tests/test_sdk_cli.py`(211 行)
- 修改：`README.md`（SDK 快速开始、接口、测试计数 157、项目结构、路线图状态；265 行）
- 未改动：`engine/`、`llm/gateway.py`、`models.py`、`config.py`、`app.py`、`audit/`、`samples/`（判定语义、评分公式、相似度门槛、预算上限零变化）
- 项目文本合计约 6572 行（含文档与测试，不含二进制截图）。

**批 4 到此停下，等待归白与点墨审核；不进入批 5（MCP）。** 审核三问（归白答）所涉设计依据：门面稳定 API 与内部自由重构的取舍、结构化返回避免使用者解析自由文本、0.2.0 表示"核心可用但 API 面未定"，已在第一节对应说明。
