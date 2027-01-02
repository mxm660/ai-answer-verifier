# AI 回答核查器

> 把任意 AI 回答和出处资料粘贴进来，逐句核查哪句有支撑、哪句无依据、哪句与出处矛盾，并给出可解释的可信度分数。

![首页截图](docs/screenshots/01_home_desktop.png)

## 定位

**中立核查层**：只依据你给出的出处作判断，不联网检索，不绑定任何模型厂商，不替用户下绝对对错结论。

- 输出的是**可信度**和逐句理由：拿不准就标「不确定」。
- 「无支撑」只表示“在所给出处里找不到依据”，**不等于“这句话是假的”**。
- 分数来自固定公式，**不是“正确概率”**。

第一阶段交付本地单页网页 + 命令行演示 + 本地历史；**第二阶段已全部交付**：SDK（`pip install` 后几行代码即可核查）、`answer-verify` 命令行（本仓库本地安装，不上传 PyPI）、本地 stdio MCP 服务器（`answer-verify-mcp`）与审计导出（JSON/CSV，见下文「审计导出」一节）；**第三阶段已交付**：浏览器插件（选中文本即核查 + 本页引用抓取，见下文「浏览器插件」一节）。

## 快速开始

环境要求：Python 3.10+（本项目仅在 **Python 3.13.14 / Streamlit 1.69.0 / SQLite 3.53.1 / Windows** 实测，其他版本未验证）。

```bash
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

打开终端提示的本机地址（默认 <http://localhost:8501>），点击「载入示例：全对」→「开始核查」即可看到结果。**无需配置 Key**：未设置 `ZHIPU_API_KEY` 时自动使用规则模式（0 次网络请求，功能完整可跑）。

命令行演示：

```bash
python cli.py --rule-only        # 跑三组固定样本，强制规则模式
python cli.py --json --rule-only # 输出结构化 JSON
```

可选：启用 GLM-4-Flash 模型增强（免费档，需自行向智谱申请 Key）：

```powershell
# PowerShell（Key 只放环境变量，不要写进代码或提交到仓库）
$env:ZHIPU_API_KEY = "你的Key"
python -m streamlit run app.py
```

```bash
# bash
export ZHIPU_API_KEY="你的Key"
python -m streamlit run app.py
```

单次核查模型调用硬上限为 **5 次 HTTP 尝试**（重试也占额度）；429 限流直接降级、不重试；超限自动降级规则模式，页面明示降级原因。Key 不写入代码、日志、账本、历史库或页面。

**新环境复现实测（2027-01-01，批 3 时点；当前全量测试数以「测试」一节为准）**：全新 `venv` 中 `pip install -r requirements.txt` 用时 57 秒（本机有 wheel 缓存，冷缓存会更久），`python -m streamlit run app.py` 健康检查通过耗时 1.7 秒，全量 119 个测试通过。详见 [docs/BATCH3_REPORT.md](docs/BATCH3_REPORT.md)。

## SDK 快速开始（批 4 起）

本仓库本地安装（不上传 PyPI），SDK 核心零第三方依赖：

```bash
pip install -e .                # 仓库根目录执行；装好后可用 answer-verify 命令
```

5 行代码核查（无 Key 规则模式，实测输出见下方注释口径）：

```python
from ai_answer_verifier import verify

report = verify("西湖位于浙江省杭州市。西湖面积约6.38平方千米。", ["西湖位于浙江省杭州市。西湖湖面面积约为6.38平方千米，平均水深约2.3米。"], enable_model=False)
print("分数:", report.score, "| 模式:", report.mode_display, "| 计数:", report.label_counts)
for r in report.results:
    print(r.label, "|", r.claim.text, "|", r.reason[:60])
```

要点：

- `sources` 每项接受字符串，或 `{"title": ..., "content": ..., "url": ...}` 结构化出处，语义与网页版一致。
- `report.to_dict()` 返回可 JSON 序列化的完整结构化报告（逐句判定、理由、命中片段与相似度、总分、四类计数、模式、模型调用账本）。
- `enable_model=True`（默认）且环境变量 `ZHIPU_API_KEY` 有 Key 时启用模型增强；无 Key 自动规则模式，`report.mode` 永远明示实际模式。
- `max_model_calls` 是单次核查模型 HTTP 尝试上限，硬约束 ≤5：传入 >5 的值会被钳制为 5，重试也占额度。

## MCP 服务器（批 5 起）

本地 **stdio** MCP 服务器（不监听任何公网/本地 TCP 端口），只提供两个工具：

| 工具 | 作用 |
|---|---|
| `verify_answer(answer, sources, enable_model?)` | 与 SDK `verify()` 相同的结构化结果：逐句判定、理由、命中片段与相似度、总分、四类计数；`mode` 与 `model_calls` 字段明示实际模式与模型调用次数 |
| `explain_verdicts()` | 四种判定的准确定义与评分口径，重点说明「无支撑 ≠ 错误」；不消耗模型调用额度 |

安装与启动：

```bash
pip install "ai-answer-verifier[mcp]"   # 仓库内本地安装；依赖官方 MCP Python SDK
answer-verify-mcp                       # 或仓库内 python mcp_server.py
```

客户端配置示例（通用 JSON 格式，与 Claude Desktop / Cursor 等客户端的 `mcpServers` 写法一致；本仓库只实测了官方 Python SDK 客户端，其他客户端未验证）：

> **找不到 `answer-verify-mcp` 命令？** 先激活安装它的虚拟环境（如 `source .venv/bin/activate` 或 Windows 的 `.venv\Scripts\activate`），或改用 `python mcp_server.py` 在仓库根目录运行服务器；客户端配置里的 `command` 也要相应指向可执行文件的实际路径。

```json
{
  "mcpServers": {
    "ai-answer-verifier": {
      "command": "answer-verify-mcp",
      "env": {}
    }
  }
}
```

用官方 Python SDK 客户端实测的最小连接代码：

```python
import asyncio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    async with stdio_client(StdioServerParameters(command="answer-verify-mcp")) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            res = await s.call_tool("verify_answer", {
                "answer": "西湖位于浙江省杭州市。",
                "sources": ["西湖位于浙江省杭州市。"],
            })
            print(res.structured_content)   # 与 SDK report.to_dict() 一致

asyncio.run(main())
```

说明：`enable_model` 默认 `false`（规则模式，不发网络请求），Agent 程序化调用更省额度；`true` 且配置了 `ZHIPU_API_KEY` 时启用模型增强，仍受单次 ≤5 次 HTTP 尝试封顶、429 直接降级。服务器日志只写 stderr，只记录输入长度与判定计数，**不含 Key、不回显完整用户输入**。

## 端到端演示（一条命令）

```bash
python demo_e2e.py
```

一条命令跑通「Agent 回答 → SDK 核查 → MCP 核查 → 审计导出」全流程（摘要块可截图）：

```text
================================================================
AI 回答核查器 · 端到端演示
工作目录：data\demo（演示专用历史库，不读写页面默认历史）
模型 Key：未配置（规则模式）
================================================================
步骤 1/4  SDK 核查（规则模式，0 次网络请求）
  #1 [后母戊鼎：模型自加意义] 分数 50.0 | 有支撑 1 / 无支撑 1 / 矛盾 0 / 不确定 0 | 模式 rule | 调用 0/5
  #2 [布达拉宫：四类价值] 分数 50.0 | 有支撑 1 / 无支撑 1 / 矛盾 0 / 不确定 0 | 模式 rule | 调用 0/5
步骤 2/4  MCP 核查（stdio 子进程真实连接，规则模式）
  #3 [布达拉宫：四类价值] 分数 50.0 | ... | 与 SDK 对账：分数 一致，逐句判定一致
步骤 3/4  调用封顶演示：未配置环境变量 ZHIPU_API_KEY，跳过模型演示（本次 0 次模型调用）
步骤 4/4  审计导出与核对
  JSON：data\demo\demo_audit_export.json（3 条 × 16 字段）
  CSV ：data\demo\demo_audit_export.csv（3 条，表头 16 列，UTF-8 带 BOM）
  字段核对：全部一致 | 隐私检查：通过（不含 Key 材质）
端到端演示完成 · 摘要 ...（逐条分数/模式/调用与导出路径）
```

说明：

- 演示用独立历史库（默认 `data/demo/`），每次运行先清空演示目录，不读写页面默认历史 `data/audit_history.db`。
- **无 Key**：规则模式完整跑通，0 次网络请求；**有 Key**：追加「调用封顶演示」（3 句模糊改写断言 + `max_model_calls=2`，发起 **2 次真实模型调用**，第 3 句被预算阻塞、`mode=rule_degraded`）。实测（2027-01-01）：2 次 HTTP 尝试全部 200，延迟 2444/1873ms，tokens 237/41/278 与 234/38/272，阻塞 1 条并明示降级原因。
- 未安装 mcp 包时步骤 2 自动跳过并明示，其余步骤照常。
- 输出与判定以 `samples/real_world_cases.json` 为数据源，与测试共用同一数据源。

## 审计导出（批 6 起）

核查历史可导出为 JSON / CSV 审计文件，用于回放、归档与对账：

```bash
python -m audit.export --format json --out audit_export.json   # 全量，时间正序
python -m audit.export --format csv  --out audit_export.csv    # CSV（UTF-8 带 BOM，Excel 可直接打开）
python -m audit.export --format json --out recent.json --limit 10 --order desc
```

每条记录 16 个字段（CSV 表头同序）：

| 字段 | 含义 |
|---|---|
| `run_id` / `created_at` | 历史库自增 id / 核查时间（ISO 8601，含时区） |
| `sample_id` / `sample_name` | 样本标识与名称（手动输入为空） |
| `mode` / `mode_display` / `degrade_reason` | 实际模式（rule / model / rule_degraded）、展示名与降级原因 |
| `score` / `average_weight` | 总分（`max(0, avg) × 100`）与平均权重 |
| `count_supported` / `count_uncertain` / `count_unsupported` / `count_contradicted` | 四类逐句判定计数 |
| `model_calls` / `blocked_calls` / `budget_limit` | 模型 HTTP 尝试次数 / 被阻塞断言数 / 本次预算上限（默认 5） |

约束：**只读导出**（经 `audit.store` 读取，不修改历史）；导出不含 Key、请求头、Authorization，也不含回答与出处正文（正文仍在历史库中，页面可逐条查看）；JSON 顶层带 `schema_version`（当前 1），字段只增不改名。模块内可用 `export.export_history_json / export_history_csv / collect_records`。

## 浏览器插件（第三阶段，`extension/`）

纯本地规则核查的 Manifest V3 扩展（Edge/Chrome 开发者模式加载，零第三方依赖，不上架商店）：在任意网页选中 AI 回答，右键「用核查器检查选中文本」或点工具栏图标打开侧边栏，粘贴出处后逐句四色判定 + 可信度分数；判定引擎与 Python 版逐函数一致并有跨语言对账测试（见「测试」一节）。

**加载方法**：Edge/Chrome → 扩展 → 开发者模式 → 「加载已解压的扩展」→ 选择仓库 `extension/` 目录。

**用法**：
1. 在任意网页选中 AI 回答文本 → 右键「用核查器检查选中文本」→ 侧边栏打开且文本已填入（可编辑；也可点工具栏图标打开后手动粘贴，或点「读取当前页面选中文本」）；
2. 出处粘贴到出处区，多段用单独一行 `---` 分隔；或点「抓取本页引用」从当前页只读提取引用链接（去重、限量 20 条，**只取链接标题**，正文仍需手动粘贴），勾选后一键填入出处；
3. 点「核查」→ 逐句四色卡片（有支撑=绿 / 不确定=琥珀 / 无支撑=灰 / 矛盾=红）+ 四类计数 + 总分。

**隐私**：
- 核查全部在本机完成，扩展不发起任何网络请求（实测有请求级断言）；选中文本与出处不上传、不落盘云端、不收集浏览记录。
- 权限仅 4 项：`sidePanel`（开侧边栏）、`contextMenus`（右键菜单）、`activeTab` + `scripting`（仅在你主动调用扩展——右键/点图标——后的当前标签页，临时授权读取选中文本与引用链接；不申请任何常驻站点权限）。
- 受 `activeTab` 限制：「读取当前页面选中文本」「抓取本页引用」需要在当前标签页上有过一次扩展调用（右键菜单或点图标）。自动化实测证实：无授权时扩展如实报错提示手动粘贴，不越权读取。
- 浏览器内置页（`chrome://` 等）与 `file://` 页面默认不可注入（Edge 默认不开启「允许访问文件网址」），提示手动粘贴。

**已知边界（如实）**：
- 插件第一版只有规则模式：改写句可能判「不确定」，不等于错误；「无支撑」只表示出处里找不到依据，不等于这句话是错的（界面底部常驻明示）。
- 抓不到引用时明示「未抓到引用，请手动粘贴」，不猜测、不伪造出处；不自动抓取链接正文。
- 豆包 / Kimi / ChatGPT 网页版实测为**未登录可达性记录**（2027-01-02，无账号未登录）：三站均可达且均出现登录墙，聊天功能需登录，选中核查与引用抓取在站内未实测；保底路径（选中即核查）不依赖站点结构。
- 扩展端到端手势链路（右键 → 授权 → 抓取）无法由自动化模拟真实手势，见批 9 报告的人工验证步骤。

截图见 `docs/screenshots/extension_*.png`（侧边栏核查结果、无出处提示、引用抓取面板）与 `site_*.png`（三站登录墙记录）。

## 判定口径与评分

| 标签 | 含义 |
|---|---|
| 有支撑 | 相关片段词面高度覆盖（≥ 0.90），且数字/日期/专名/否定未发现冲突 |
| 矛盾 | 相关片段给出与断言冲突的数字、日期、专名或否定极性 |
| 无支撑 | 出处里找不到达到相关性门槛（≥ 0.30）的片段；只表示所给出处没有依据，不等于断言为假 |
| 不确定 | 找得到相关片段但判不清；或复合句拆句不可靠、模型不可用/超限/失败 |

权重：有支撑 = 1，不确定 = 0.5，无支撑 = 0，矛盾 = -1。

```
avg = 权重之和 / 断言条数
score = max(0, avg) × 100        # 保留 1 位小数
```

示例：3 条有支撑 = 100.0；2 条有支撑 + 1 条无支撑 = 66.7；1 条矛盾 + 1 条有支撑 = 0.0；全部无支撑 = 0.0；全部不确定 = 50.0；无断言 = 0.0（备注“不评分”）。

## 示例数据

三组固定示例位于 `samples/sample_cases.json`，页面一键载入、CLI、测试共用**同一数据源**（页面代码不硬编码示例正文）：

| 示例 | 实际判定 | 分数 |
|---|---|---|
| 全对 | 有支撑 / 有支撑 / 有支撑 | 100.0 |
| 含编造 | 有支撑 / 有支撑 / 无支撑 | 66.7 |
| 改数字矛盾 | 矛盾 / 有支撑 | 0.0 |

另有 `samples/real_world_cases.json` 两组场景验收样本（「后母戊鼎：模型自加意义」「布达拉宫：四类价值」，由归白/点墨提供、按实际观察到的回答重构），规则模式下两组均为第 1 句「有支撑」、第 2 句出处外评价「无支撑」、0 条「矛盾」，分数均为 50.0；详见批 3 报告与 `tests/test_real_world_cases.py`。样本来源与局限见报告说明。

## 架构与层边界

```
Streamlit 页面 app.py（只收集输入、调用核查、展示结果；不含判定逻辑）
        ↓
engine/pipeline.py 编排
  splitter.py   纯规则拆句（绝不调用模型、不占预算；拆不干净的复合句标不确定）
  retriever.py  句子级切片 + 关键词/字符 n-gram 相似度 + 最低相关性门槛（无向量库）
  judge.py      规则先行（数字/日期/专名精确匹配、否定极性、词面高覆盖）；模糊句才交给模型
  scorer.py     固定公式评分 score = max(0, avg) × 100
        ↓
llm/gateway.py  唯一的网络出口（环境变量 Key、预算封顶 5 次、有限重试、429 熔断、账本；不含 Key）
audit/store.py  唯一读写 SQLite 的模块（保存/列表/读取/清空历史）
audit/export.py 审计导出（只读经 store 取数，输出 JSON/CSV，不含 Key）
models.py       Source / ClaimResult / VerifyReport 等结构化数据模型
```

- 页面层不含判定逻辑，引擎不依赖页面；页面不直接访问 SQLite、不直接发 HTTP。
- 只有 `llm/gateway.py` 发起网络请求；只有 `audit/store.py` 写历史库（审计导出只读，经同一入口取数）。
- 输入输出全部结构化，页面只读结构化报告，不解析自由文本。
- 随机与模型参数固定（`config.py`），样本判定可复现；不引入向量库、前端构建工具等重型依赖。

## 接口

**SDK 公共 API（推荐入口，第二阶段起）**：

```python
from ai_answer_verifier import verify

report = verify(
    "西湖位于浙江省杭州市。",
    ["西湖位于浙江省杭州市。"],                 # 或 [{"title": ..., "content": ..., "url": ...}]
    enable_model=False,          # True 时若环境变量有 Key 会尝试模型，仍受 5 次上限约束
    max_model_calls=5,           # 钳制范围 1–5，重试占额度
)
print(report.score, report.mode, report.label_counts)
for r in report.results:
    print(r.index, r.label, r.reason)
report.to_dict()                 # 可 JSON 序列化；VerifyReport.from_dict 可还原
```

`ai_answer_verifier` 是唯一推荐入口；`engine/`、`llm/` 内部模块签名可能随版本调整，不建议直接依赖。

**Python 内部接口**（引擎编排，网页版使用同一入口）：

```python
from engine.pipeline import verify
from models import Source

report = verify(
    "西湖位于浙江省杭州市。",
    [Source(title="西湖简介", content="西湖位于浙江省杭州市。")],
    enable_model=False,          # True 时若环境变量有 Key 会尝试模型，仍受 5 次上限约束
)
print(report.score, report.mode, report.label_counts)
for r in report.results:
    print(r.index, r.label, r.reason)
data = report.to_dict()          # 可 JSON 序列化；VerifyReport.from_dict 可还原
```

**命令行**（两种）：

- 演示 CLI：`python cli.py [--sample all_correct|contains_fabrication|number_changed] [--rule-only] [--json]`。
- SDK 随附 CLI：`answer-verify --input FILE|- [--json] [--rule-only] [--max-model-calls N]`，或 `answer-verify --answer-file FILE [--sources-file FILE]`（出处文件用只含 `---` 的行分隔多条出处；未给输入参数时从标准输入读 JSON）。退出码：`0` = 核查完成，`2` = 输入错误，`1` = 内部错误。

**MCP 服务器**：`answer-verify-mcp`（stdio），工具 `verify_answer` / `explain_verdicts`，见上文「MCP 服务器」一节。

**审计导出 CLI**：`python -m audit.export --format json|csv --out PATH [--db PATH] [--limit N] [--order asc|desc]`；退出码 `0` = 导出成功，`2` = 输入错误（参数不合法 / 显式指定的 `--db` 不存在），`1` = 内部错误。模块内入口：`audit.export.export_history_json / export_history_csv / collect_records`。

**端到端演示**：`python demo_e2e.py [--out-dir PATH] [--rule-only]`，见上文「端到端演示」一节。

**历史库**：`audit.store.save_run / list_runs / get_run / count_runs / clear_history`；默认 `data/audit_history.db`，可用环境变量 `AUDIT_DB_PATH` 覆盖。

尚未提供 HTTP API；公网部署与云端服务不在计划内。

## 配置（`config.py`）

| 配置 | 默认值 | 说明 |
|---|---|---|
| `API_KEY_ENV` | `ZHIPU_API_KEY` | 唯一读取 Key 的环境变量名 |
| `MAX_MODEL_CALLS_PER_VERIFY` | 5 | 单次核查 HTTP 尝试硬上限（重试占额度） |
| `MODEL_NAME` | `glm-4-flash` | 智谱免费档模型 |
| `MODEL_TEMPERATURE` / `MODEL_TOP_P` / `MODEL_MAX_TOKENS` | 0.01 / 0.7 / 400 | 固定生成参数 |
| `RETRIEVAL_MIN_SIMILARITY` | 0.30 | 相关性门槛，低于门槛视为未找到 → 无支撑 |
| `SUPPORT_MIN_COVERAGE` | 0.90 | 规则判“有支撑”所需词面覆盖 |
| `NEGATION_OVERLAP_MIN` | 0.35 | 否定极性冲突所需最小分句覆盖 |
| `HISTORY_LIST_LIMIT` | 50 | 页面历史列表最多展示条数 |

阈值由少量样本与反例人工校准得到固定值，未做大规模敏感性分析；修改阈值必须同步更新测试与说明。

## 测试

```bash
python -m unittest discover -s tests -t .
```

当前实测：**179 个测试全部通过**（0 失败 0 错误；17 个测试模块，覆盖拆句、检索门槛、数字/日期/专名/否定、评分、网关预算/429/Mock、历史库、审计导出、页面 AppTest、三组固定样本、两组真实场景样本、SDK 门面与 answer-verify CLI、MCP 服务器协议级测试、端到端演示脚本）。

浏览器插件另有三套检查（第三阶段）：
- **跨语言对账**（批 7）：`node extension/tests/reconcile.test.mjs` —— 37 用例全过，JS 引擎与 Python 版对同 5 组样本逐句逐字节一致；
- **Edge 真实加载实测**（批 8/9）：`D:/anaconda/python.exe extension/tests/edge_load_check.py` —— 扩展加载、菜单注册、选中自动填入、无出处不硬判、后母戊鼎 50.0、引用抓取链路、0 功能性外部网络请求；
- **三站登录墙记录**（批 9）：`extension/tests/site_login_wall_check.py` —— 豆包/Kimi/ChatGPT 未登录可达性如实记录（不登录、不冒充实测）。

模型相关测试全部使用**测试内 Mock transport**，并在测试与报告中明确标注；Mock 返回的 token/耗时不是真实模型数据。

## 已知限制与未验证项

**未验证项（如实保留）**

1. **真实 429 限流行为与账单口径未验证**：已用真实 Key 完成 10 次 GLM-4-Flash 调用（批 3 联调 7 次 + 批 4 验收 1 次 + 批 6 封顶演示 2 次，全部 200，结构化输出全部合法，单次核查 ≤5 次上限与批 6 `max_model_calls=2` 预算阻塞均实测生效）；真实 429 行为未触发、未验证，免费额度与账单口径未登录控制台核对。
2. 仅在本机 Python 3.13.14 + Streamlit 1.69.0 + SQLite 3.53.1 实测；其他 Python/Streamlit 版本、其他操作系统未验证。
3. 真实浏览器检查在 Windows 的 Microsoft Edge 159（headless）+ Playwright 1.66.1 完成（1440×1000 桌面与 390×844 窄屏），未覆盖 Firefox/Safari/移动真机。
4. 长文本性能、大数据量、多用户并发写、长时间运行未压测。

**已知限制（核查本身会错）**

1. 规则模式是词面匹配，不是语义理解：同义改写/语序变化容易落入「不确定」或「无支撑」；少数出处外评价若与出处共享较多关键词，会因“有相关片段但判不清”标「不确定」，而不是「无支撑」。
2. 复合句采用保守策略整句标「不确定」，拆句不消耗模型预算。
3. 专名依赖内置小型词表与命名模式；中文数字、复合单位（如“万台”）、只写月份的日期、否定极性启发式均覆盖有限。
4. 没有出处时只能判「无支撑」，不能判「矛盾」，也不能据此断言回答为假。
5. 历史记录为明文 SQLite 快照：无加密/账号/权限，适合本机单用户工具，不要存敏感资料；页面历史列表最多展示最近 50 条，无分页/单条删除；审计导出经 CLI/模块提供（见「审计导出」一节），页面内导出入口未实现；调整阈值后旧记录不重算。
6. 页面明细区按 Streamlit Markdown 展示（高亮区已做 HTML 转义）；含 Markdown 符号的原文可能影响排版。
7. 真实模型路径已做 10 次调用（全部成功），但真实 429 行为、账单口径与更多样本下的判定质量仍待后续验证。

## 开源许可

本项目采用 [Apache License 2.0](LICENSE)（官方全文），版权声明见 [NOTICE](NOTICE)。

选择理由：宽松、允许商用与修改，附带明确的专利授权与专利反制条款，适合作为“中立核查层”被其他工具/产品集成；相比 MIT 多一层专利保护。

## 路线图（第二阶段与第三阶段均已交付）

详见 [ROADMAP.md](ROADMAP.md)。第二阶段：**SDK（批 4）→ MCP（批 5）→ 审计导出（批 6）**，三批均已交付并通过审核；第三阶段（浏览器插件）：**JS 引擎移植（批 7）→ 侧边栏与右键入口（批 8）→ 引用抓取与收尾（批 9）**，均已交付。真实 429 行为与账单口径仍未验证（如实保留）。

## 设计取舍速览

- **为什么规则先行、模型兜底**：0 元预算、可离线、可复现、可解释；模型只处理规则判不清的模糊句，且最多 5 次 HTTP 尝试。
- **为什么输出可信度而不是对错**：证据有限，绝对对错断言会误导；四类标签 + 理由 + 命中片段让用户自己复核。
- **为什么模型调用必须收进 gateway**：预算、重试、429 降级、账本和 Key 隔离集中在一个出口，其他模块不可能绕过上限或泄露 Key。
- **为什么 SDK 只暴露门面**：公共 API 稳定可承诺，内部模块可自由重构；`verify()` 强制结构化输入输出，避免使用者解析自由文本。
- **为什么 SDK 而不是插件**：插件绑定宿主产品且容易被当成"替用户下结论"；SDK 保持中立核查层，便于接进 RAG/Agent 流水线和审计流程。

## 项目结构

```
app.py                  Streamlit 单页
cli.py                  命令行演示（三组固定样本）
demo_e2e.py             端到端演示（Agent 回答 → SDK/MCP 核查 → 审计导出，一条命令）
sdk_cli.py              answer-verify 命令行入口（SDK 随附）
mcp_server.py           本地 stdio MCP 服务器（verify_answer / explain_verdicts）
ai_answer_verifier.py   SDK 公共 API 门面（唯一推荐入口）
pyproject.toml          包定义（ai-answer-verifier 0.2.0，本地安装用）
config.py               固定阈值与模型参数
models.py               结构化数据模型
engine/                 splitter / retriever / judge / scorer / pipeline / textutil
llm/gateway.py          唯一网络出口
audit/store.py          唯一 SQLite 历史库入口（写）
audit/export.py         审计导出（JSON/CSV，只读）
ui/presentation.py      展示格式化与 HTML 转义
samples/                三组固定样本、两组真实场景样本、样本加载器
tests/                  单元测试（unittest）
extension/              浏览器插件（MV3：engine.js / manifest / sidepanel / background + 测试）
docs/                   批 1–9 交付报告、页面截图、第二/三阶段计划书
ROADMAP.md              第二/三阶段路线图（已完成）
LICENSE / NOTICE        Apache-2.0 许可与版权声明
```

## 文档

- [批 1 报告](docs/BATCH1_REPORT.md)：引擎、评分公式、规则边界
- [批 2 报告](docs/BATCH2_REPORT.md)：页面、SQLite 历史、降级与不白屏
- [批 3 报告](docs/BATCH3_REPORT.md)：联调状态、真实浏览器检查、真实样本验收、开源准备、最终实测与未验证项
- [批 4 报告](docs/BATCH4_REPORT.md)：SDK 打包、公共 API 门面、answer-verify CLI、新环境安装验收
- [批 5 报告](docs/BATCH5_REPORT.md)：MCP 服务器（stdio）、两个工具、协议级测试、日志隐私
- [批 6 报告](docs/BATCH6_REPORT.md)：审计导出、端到端演示、第二阶段收尾（三批实测汇总、未验证清单、兼容性）
- [批 7 报告](docs/BATCH7_REPORT.md)：JS 规则引擎移植、跨语言对账（37 用例）
- [批 8 报告](docs/BATCH8_REPORT.md)：侧边栏界面、右键入口、Edge 真实加载实测、权限说明
- [批 9 报告](docs/BATCH9_REPORT.md)：本页引用抓取、三站登录墙如实记录、第三阶段收尾
