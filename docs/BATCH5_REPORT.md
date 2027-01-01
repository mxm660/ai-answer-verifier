# AI 回答核查器 · 批 5 交付报告（第二阶段：MCP 服务器）

> 交付范围：本地 stdio MCP 服务器 `mcp_server.py`（`verify_answer` / `explain_verdicts` 两个工具）、打包入口 `answer-verify-mcp`、协议级测试 `tests/test_mcp_server.py`、README「MCP 服务器」章节。
> 本批不包含审计导出（按计划留给批 6）；不监听任何公网端口；不对外发布。

## 一、一页说明

**服务器（`mcp_server.py`）**

- 官方 MCP Python SDK **v2.4.1**（`MCPServer`，v1 的 FastMCP 在 2.x 更名；安装无依赖冲突，未私自换实现）。传输 **stdio**（`server.run(transport="stdio")`），无 TCP/HTTP 监听。
- **只做两个工具**，未扩其他：
  - `verify_answer(answer, sources, enable_model=False)`：复用 SDK 门面 `ai_answer_verifier.verify`，返回与 SDK `VerifyReport.to_dict()` **完全一致**的 14 字段结构化结果（逐句判定、理由、命中片段与相似度、总分、四类计数、**mode 与 model_calls/blocked_calls/budget_limit 明示**、账本）。`enable_model` 默认 **false**：Agent 程序化调用默认走规则模式、不发网络请求，避免无意消耗额度；设 `true` 且环境变量有 Key 才启用模型增强，仍受单次 ≤5 次 HTTP 尝试封顶、429 直接降级。
  - `explain_verdicts()`：四种判定准确定义、评分权重与公式、调用封顶说明；**重点声明「无支撑 ≠ 错误」**（无支撑只说明证据不足）；明确"判定供人工复核，不作为自动事实裁决"。不消耗模型调用额度。
- **工具描述即产品**：`verify_answer` 描述写明何时调用（Agent 有回答+出处时）、输入格式（sources 每项 str 或 `{title,content,url}`）、判定语义、封顶与降级行为、能力边界（不联网检索、不夸大准确率、"不作为自动事实裁决"）；`explain_verdicts` 描述写明在转述结果前调用以获取权威口径。
- 输出同时提供 `structuredContent`（`structured_output=True`）与 JSON 文本内容，新旧客户端均可消费。
- **日志隐私**：日志只写 stderr（stdout 是 JSON-RPC 通道），只记录输入长度、出处数与判定计数（`answer_len=%d sources=%d ... mode=%s model_calls=%d`），**不含 Key、不回显用户原文**；协议测试用真实子进程 stderr 断言了这一点。
- 无 Key 完整可调用：`enable_model=True` 但无 Key 时自动规则模式并在 `notes` 明示（协议测试覆盖）。

**打包**

- 新增可选附加组：`pip install "ai-answer-verifier[mcp]"`（依赖 `mcp>=2,<3`）；入口命令 `answer-verify-mcp = mcp_server:main`。
- 过程中发现并修复一个打包遗漏：`pyproject.toml` 的 `py-modules` 未包含 `mcp_server`，导致安装后的入口命令 `ModuleNotFoundError`；已修复并在全新 venv 复测通过（该问题只影响安装后入口，仓库内运行不受影响）。
- 判定语义、评分公式、相似度门槛、gateway、models **零改动**。

## 二、逐项验收报告（全部实测）

| 验收项 | 结果 | 实测证据 |
|---|---|---|
| 1. 客户端能连上、列工具、完成真实调用 | **通过** | 官方 SDK 客户端（`stdio_client` + `ClientSession`，子进程真实连接）`initialize` → `list_tools()` 返回恰好 2 个工具 → `call_tool` 返回 14 字段结构化结果（`structured_content` 为 dict） |
| 2. 两组样本经 MCP 判定与 SDK/网页一致 | **通过** | `houmuwu_added_significance` 与 `potala_four_values` 经 MCP 调用：分数均 **50.0**、标签均 `有支撑/无支撑`、0 矛盾、`mode=rule`、`model_calls=0`、`budget_limit=5`；与 SDK 进程内调用 `to_dict()` 逐字段对账一致 |
| 3. 服务器日志不含 Key、不回显完整输入 | **通过** | 协议测试捕获真实子进程 stderr：含 `answer_len=`/计数行；**不含**用户原文句、`Bearer`、`ZHIPU_API_KEY`、`sk-` |
| 4. 全量测试全过；未验证客户端如实列出 | **通过** | 全量 **167 个通过**（157 + MCP 新增 10）；未验证客户端见下表 |

**MCP 协议级测试矩阵（`tests/test_mcp_server.py`，10 用例全过，约 9.2s）**

| 用例 | 实测 |
|---|---|
| `test_exactly_two_tools` | 恰好 `explain_verdicts` + `verify_answer` 两个工具 |
| `test_tool_descriptions_cover_contract` | verify 描述含 enable_model/四种标签/HTTP/429/降级/mode/"不作为自动事实裁决"；explain 描述含「无支撑 ≠ 错误」 |
| `test_verify_result_structure_and_samples_match_sdk` | 14 字段齐全；两组样本与 SDK 对账一致 |
| `test_explain_verdicts_content` | 四种定义齐全、权重 1/0.5/0/-1、公式 `max(0, avg)`、封顶 5、"不是「正确概率」" |
| `test_no_key_rule_mode_callable` | 无 Key 环境子进程 + `enable_model=True` → `mode=rule`、0 调用、notes 明示 `ZHIPU_API_KEY` 缺失 |
| `test_invalid_sources_rejected_at_protocol` | `sources` 传错类型 → 协议层 schema 校验 `is_error=True`，错误信息**不回显用户输入** |
| `test_server_log_privacy` | 服务器 stderr 只含长度/计数，不含原文/Key 材质 |
| 3 个单元用例 | 工具函数输入校验返回 `{"error": ...}`；explain 结构完整 |

**入口命令（全新 venv 实测）**

- `pip install -e ".[mcp]"` 用时 **25s**（本机缓存），`answer-verify-mcp.exe` 生成于 venv Scripts；
- 在**与仓库无关的本地目录**（用户主目录下与项目无关的路径，此处不写明以避免泄露个人信息）经协议连接成功：`list_tools` 返回 2 工具、布达拉宫样本调用 `有支撑/无支撑`、50.0、`mode=rule`、0 调用。

## 三、客户端配置示例与验证状态（如实）

| 客户端 | 状态 | 说明 |
|---|---|---|
| 官方 MCP Python SDK 客户端（stdio） | **已实测** | 本机 mcp 2.4.1，真实子进程连接、列工具、调用、对账 |
| 通用 JSON 配置写法（Claude Desktop / Cursor 等 `mcpServers` 格式） | **已写入 README，客户端本身未验证** | 本机未安装这些客户端，无法实测；JSON 结构与官方 stdio 服务器通用写法一致 |
| 其他语言/第三方 MCP 客户端 | 未验证 | 如实保留 |

## 四、测试与成本/调用报告

- **全量测试（主环境）**：`python -m unittest discover -s tests -t .` → **Ran 167 tests in 13.101s, OK**（0 失败 0 错误；Python 3.13.14 / mcp 2.4.1）。原 157 个全部保留通过；新增 `test_mcp_server` 10 个。
- **真实模型调用（本批）**：**0 次**。验收只要求无 Key 可调用与协议一致性，规则模式即可覆盖；模型路径与批 3/4 相同（gateway 零改动），未重复消耗真实额度。**真实成本 ¥0**（无调用；账单口径仍未核对，沿承批 3/4 未验证项）。
- **Mock 与真实分开标识**：MCP 测试全部为规则模式/无 Key 环境，无模型请求；未用 Mock 冒充真实模型行为。

## 五、已知问题与未验证项

**未验证项**

1. **真实 429 限流行为与账单口径**（沿承批 3/4，未触发、未核对）。
2. **Claude Desktop / Cursor / 其他 GUI MCP 客户端**：配置示例已写入 README（通用 `mcpServers` JSON），但本机未安装这些客户端，未实测连接。
3. **mcp 1.x 客户端兼容性**：服务器按官方 SDK v2.4.1 实现；旧版客户端能否连接未验证。
4. **Windows 之外的 stdio 子进程行为**（服务器在 Windows + Python 3.13.14 实测）；`answer-verify-mcp` 对 `--help` 等参数不解析（直接当服务器启动，无参数处理），多客户端 CLI 约定差异未验证。

**已知限制**

1. `mcp` 依赖只在可选附加组 `[mcp]`：仅装基础包（SDK）时运行 `answer-verify-mcp` 会报 `ModuleNotFoundError`，需 `pip install "ai-answer-verifier[mcp]"`（README 已注明）。
2. 工具通过 pydantic schema 校验输入：`sources` 必须是列表（类型错误在协议层报错，不进入工具函数的 `{"error": ...}` 分支）；`answer` 为空字符串视为合法输入，返回 0 断言报告（与 SDK/网页语义一致）。
3. MCP 服务器不写历史库（审计导出属批 6）；`enable_model` 默认 false 是本批的**工具层默认值**（SDK/网页默认 true），原因与权衡已写入工具描述与 README。
4. 服务器日志为 stderr 纯文本，无日志文件落盘/轮转；长会话高并发未压测。

## 六、改动文件清单

- 新增：`mcp_server.py`(173 行)、`tests/test_mcp_server.py`(260 行)、`docs/BATCH5_REPORT.md`
- 修改：`pyproject.toml`（`[mcp]` 可选组、`answer-verify-mcp` 入口、`py-modules` 补 `mcp_server`；50 行）、`README.md`（MCP 章节、接口、测试计数 167、项目结构、文档链接；321 行）
- 未改动：`engine/`、`llm/gateway.py`、`models.py`、`config.py`、`app.py`、`audit/`、`samples/`、`ai_answer_verifier.py`、`sdk_cli.py`

**批 5 到此停下，等待归白与点墨审核；不进入批 6（审计导出）。**
