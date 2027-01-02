# 路线图（第二阶段与第三阶段均已交付）

第一阶段（已交付）：本地 Streamlit 单页 + 规则/模型核查引擎 + SQLite 历史 + CLI + 测试。
第二阶段（已交付，批 4→5→6）：**SDK → MCP → 审计导出**，与第一阶段层边界一致：只有 `llm/gateway.py` 发模型请求，只有 `audit/store.py` 写历史库（导出只读）。
第三阶段（已交付，批 7→8→9）：**浏览器插件**，判定全部本地（复用批 7 JS 引擎），插件代码独立在 `extension/`，零第三方依赖、零网络请求。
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

## 3.0 JS 规则引擎移植 — 已完成（批 7）

- 交付：`extension/engine.js`，Python 规则引擎逐函数移植（拆句/检索/判定/评分），接口对齐 SDK `verify()`；判定语义、公式、阈值（0.30/0.90）零改动；纯函数、零依赖、无网络 API。
- 实测：跨语言对账 37 用例全过——后母戊鼎 50.0 / 布达拉宫 50.0 / 全对 100 / 含编造 66.7 / 改数字 0，逐句标签、置信、理由、命中片段逐字节一致；Python 179 测试全过。

## 3.1 侧边栏界面 + 右键入口 — 已完成（批 8）

- 交付：MV3 `manifest.json`（权限仅 sidePanel/contextMenus/activeTab/scripting，无 host_permissions）、`background.js`（右键菜单 + 侧边栏开关 + 文本传递，零判定逻辑）、三区侧边栏（待核查文本 / 出处 `---` 分隔 / 四色结果）；无出处明示「无出处可核」不硬判；「不确定≠错误」「无支撑≠错误」双提示常驻。
- 实测：Edge 开发者模式真实加载（Playwright channel=msedge），14 项检查全过——后母戊鼎样本跑出 50.0、判定有支撑/无支撑、0 扩展外网络请求；截图进 `docs/screenshots/`。原生右键菜单事件无法自动化触发，以同参数调用真实处理函数代替（如实标注），`sidePanel.open` 实测成功。

## 3.2 本页引用抓取 + 三站实测 + 收尾 — 已完成（批 9）

- 交付：侧边栏「抓取本页引用」——只读 DOM 提取当前页引用链接（去重、限量 20、只取标题，不抓正文），勾选后生成出处标题清单填入出处区；抓不到明示「未抓到引用，请手动粘贴」。**未新增任何权限**（复用 activeTab + scripting）。
- 如实记录（关键事实）：activeTab 只能由真实用户手势授予，自动化无法模拟——实测证实无手势时扩展如实报错提示手动粘贴、不越权读取；提取逻辑与 UI 链路（渲染/勾选/填入/核查）已实测全过（23 项），扩展端手势链路留人工验证。Edge 默认不注入 `file://` 页面（如实写进 README 已知边界）。
- 三站实测：豆包 / Kimi / ChatGPT 网页版为**未登录可达性记录**（无账号不登录，不冒充实测）：三站均可达且均出现登录墙；选中核查与引用抓取在站内未测，保底路径不依赖站点结构。记录与截图见 `docs/site_login_wall_check.json` 与 `docs/screenshots/site_*.png`。
- README 插件一节（加载方法/用法/隐私/已知边界）、测试三套、文档链接批 7–9 均已补齐。

## 后续候选（只列方向，未实现、未承诺）

- **企业版**：历史记录加密/账号/权限、导出文件哈希链/签名、审计追溯增强、批量导出与性能压测。
- **多模型判定**：在不绑定单一厂商的前提下支持更多免费档判定模型；仍需收口 gateway、保持封顶与降级语义。
- **插件增强**：模型增强的浏览器侧方案（本地代理或用户自带 Key 存扩展存储，需单独设计防泄露）、引用抓取按站点适配（当前只做通用提取）、上架商店评估（当前仅开发者模式）。
- **评测与校准**：阈值校准与更大规模标注评测集（准确率只报实测，不编造）；真实 429 行为与账单口径补验。
- **页面与历史增强**：页面内导出入口、历史分页/单条删除/检索。

## 后续待验证（沿承，如实保留）

- 真实 429 限流下的降级表现（10 次真实调用均未触发 429，未验证）。
- GLM-4-Flash 免费额度与账单口径（未登录智谱控制台核对）。
- Claude Desktop / Cursor 等 MCP 客户端实测（只实测了官方 Python SDK 客户端）。
- 插件：扩展端手势链路（真实右键/点图标 → activeTab 授权 → 抓取引用）需人工点选验证（自动化无法模拟真实手势）；三站登录后的选中核查与引用抓取（无账号未测）。

## 明确不做

云端账号与计费、联网检索、自动改写回答、绑定单一模型厂商、未经标注的准确率宣称。
