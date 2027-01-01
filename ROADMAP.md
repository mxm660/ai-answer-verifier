# 第二阶段路线图（已全部完成）

第一阶段（已交付）：本地 Streamlit 单页 + 规则/模型核查引擎 + SQLite 历史 + CLI + 测试。
第二阶段（已交付，批 4→5→6）：**SDK → MCP → 审计导出**，与第一阶段层边界一致：只有 `llm/gateway.py` 发模型请求，只有 `audit/store.py` 写历史库（导出只读）。
原则不变：**中立核查层、0 元默认、无 Key 可跑、调用封顶 5 次、不编造、不装全知**。

## 2.0 SDK（Python）— 已完成（批 4）

- 交付：可本地安装的 Python 包 `ai-answer-verifier`（不上传 PyPI），公共 API 门面 `verify(answer, sources, *, enable_model=True, max_model_calls=5) -> VerifyReport`；`VerifyReport.to_dict()/from_dict()` 与 `schema_version`；`answer-verify` CLI（文件/标准输入/参数错误三种输入路径与退出码实测）。
- 约束落实：默认规则模式离线可用；模型调用收口 gateway（单次 ≤5 次 HTTP 尝试，传 >5 钳制为 5）；日志/异常/序列化不含 Key 与请求头。
- 实测：全新 venv 安装后 README 示例原样跑通；两组真实场景样本经 SDK 判定与网页一致（各 50.0、0 矛盾）；有 Key 验收调用 1 次 HTTP 200（封顶生效）。

## 2.1 MCP 服务 — 已完成（批 5）

- 交付：本地 stdio MCP 服务器（官方 MCP Python SDK，`answer-verify-mcp` 入口），**只提供两个工具**（按计划书批 5「只做这两个，不扩」）：`verify_answer`（与 SDK 相同结构化结果）与 `explain_verdicts`（四种判定定义，重点「无支撑 ≠ 错误」）。
- 与计划稿差异：计划稿曾建议 `get_report` / `list_reports` / `export_report` 历史类工具，按审核要求未做；历史只读访问可经 `audit.store` / 审计导出 CLI。
- 实测：官方 Python SDK 客户端真实子进程连接、列工具、调用、与 SDK 逐字段对账一致；无 Key 规则模式可调用；服务器日志只记长度与计数，不含 Key、不回显用户原文。Claude Desktop / Cursor 等其他客户端未验证（配置示例在 README，如实标注）。

## 2.2 审计导出 — 已完成（批 6）

- 交付：`audit/export.py` 导出 JSON 与 CSV（计划稿曾写「JSONL 默认」，实现按批 6 计划书交付 **JSON + CSV** 两种格式）；导出 CLI `python -m audit.export --format json|csv --out PATH [--db PATH] [--limit N] [--order asc|desc]`。
- 字段（16 个，CSV 表头同序）：`run_id`、`created_at`、`sample_id`、`sample_name`、`mode`、`mode_display`、`degrade_reason`、`score`、`average_weight`、四类计数（`count_supported/uncertain/unsupported/contradicted`）、`model_calls`、`blocked_calls`、`budget_limit`。
- 约束落实：只读（经 `audit.store` 取数，不修改历史）；不含 Key/请求头/Authorization；默认不导出回答与出处正文；JSON 顶层 `schema_version`，字段只增不改名；CSV UTF-8 带 BOM（Excel 直开）。
- 实测：端到端演示（`demo_e2e.py`）无 Key 与有 Key 双场景跑通，导出文件读回逐字段对账一致、隐私检查通过。
- 未做（如实保留，转后续方向）：哈希链/签名、`--include-sources` 选项、1000 条大批量导出压测。

## 端到端演示（批 6 附加交付）

`python demo_e2e.py`：Agent 回答 → SDK 核查 → MCP 核查（无 mcp 包自动跳过并明示）→ 有 Key 时封顶演示（真实调用受 `max_model_calls` 封顶）→ 审计导出与字段核对，输出摘要可截图进 README。

## 第三阶段候选（只列方向，未实现、未承诺）

- **插件**：绑定具体宿主产品的接入层；需先解决「辅助核查 vs 替用户下结论」的定位边界，否则不动。
- **企业版**：历史记录加密/账号/权限、导出文件哈希链/签名、审计追溯增强、批量导出与性能压测。
- **多模型判定**：在不绑定单一厂商的前提下支持更多免费档判定模型；仍需收口 gateway、保持封顶与降级语义。
- **评测与校准**：阈值校准与更大规模标注评测集（准确率只报实测，不编造）；真实 429 行为与账单口径补验。
- **页面与历史增强**：页面内导出入口、历史分页/单条删除/检索。

## 后续待验证（沿承，如实保留）

- 真实 429 限流下的降级表现（10 次真实调用均未触发 429，未验证）。
- GLM-4-Flash 免费额度与账单口径（未登录智谱控制台核对）。
- Claude Desktop / Cursor 等 MCP 客户端实测（只实测了官方 Python SDK 客户端）。

## 明确不做

云端账号与计费、联网检索、自动改写回答、绑定单一模型厂商、未经标注的准确率宣称。
