# AI 回答核查器 · 批 2 交付报告

> 交付范围：评分公式修订（`score = max(0, avg) × 100`）、Streamlit 单页 `app.py`、展示格式化 `ui/presentation.py`、SQLite 历史库 `audit/store.py`、样本共用加载器 `samples/loader.py`、依赖清单与页面配置、批 2 测试。
> 明确未做：账号、插件、联网检索、自动改写、SDK、MCP、单条历史删除、分页、云端部署。
> 环境：Windows，Python 3.13.14，Streamlit 1.69.0，SQLite 3.53.1；`ZHIPU_API_KEY` **未配置**。所有模型路径均为 Mock transport（测试替身），不代表真实模型结果。

---

## 一、一页中文说明

**启动（一条命令）**
```bash
python -m pip install -r requirements.txt   # 首次安装 Streamlit（本机已装 1.69.0，免费开源，无费用）
python -m streamlit run app.py              # 一条命令启动单页
```
> 本机 `streamlit.exe` 不在 PATH，因此统一用 `python -m streamlit`。页面访问本机地址（默认 `http://localhost:8501`）。

**评分修订（按审核意见，权重不变）**
- 权重：有支撑 = 1，不确定 = 0.5，无支撑 = 0，矛盾 = -1。
- `avg = 权重之和 / 断言条数`；**`score = max(0, avg) × 100`**（保留 1 位小数，负平均截断为 0）。
- 边界：全有支撑 = 100.0；全不确定 = 50.0；**全无支撑 = 0.0**；全矛盾 = 0.0；矛盾多于有支撑（如 1 有支撑 + 2 矛盾，avg=-1/3）= 0.0；无断言 = 0.0（备注“不评分”）。
- 已同步：`engine/scorer.py`、`engine/pipeline.py` 备注、`samples/sample_cases.json` 期望（100.0 / 66.7 / 0.0）、`tests/test_scorer.py`、`tests/test_pipeline.py`、`docs/BATCH1_REPORT.md`（含修订记录）。页面明确展示“分数不是正确概率”。

**页面功能（`app.py`，单页，只收集输入与展示）**
- **输入**：一段 AI 回答 + 多条出处（每条含标题、可选链接、正文），可添加/删除出处；另有“仅用规则模式”勾选。
- **三组示例一键载入**：直接调用 `samples/loader.py` 读取 `samples/sample_cases.json`——与 CLI、批 1 测试、批 2 页面共用同一数据源，页面代码不硬编码示例正文；点击“载入示例”自动填入回答和全部出处。
- **结果展示**：
  - 分数 + 四类标签计数（有支撑 / 不确定 / 无支撑 / 矛盾）；
  - 核查模式、降级原因（有降级时用醒目警告条）、模型 HTTP 尝试次数/预算上限/被阻塞次数；账本表格逐条展示序号、用途、尝试、状态、HTTP 码、耗时、模型、token、说明；
  - **逐句高亮**：按断言原文偏移把回答分段着色并标 `[n]`，后面列出逐句明细（标签、判定方式、置信度、理由、命中片段及出处标题/相似度/偏移）；
  - 页面顶部与结果区均提示：**无支撑 ≠ 断言为假**、**分数不是正确概率**、判定只基于所给出处；
  - 无出处时仍允许核查，并明确提示“只能判无支撑，不等于断言为假”。
- **历史记录**：每次核查成功自动保存一条到本地 SQLite（默认 `data/audit_history.db`，可用环境变量 `AUDIT_DB_PATH` 覆盖）；历史列表展示时间、来源示例/手动、回答摘要、分数、四类计数、模式与调用次数；可点击“查看”重放完整结果；需勾选确认后“清空历史”；数据库文件持久化，重启应用/重开页面后保留。
- **不白屏**：模型/判定层抛异常、历史库写入失败、历史库读取失败、无 Key、429 限流、超预算均只显示页面提示/警告，页面继续可操作；内核错误不会冒泡成白屏。
- **Key 安全**：页面只显示环境变量 `ZHIPU_API_KEY` 是否配置，不显示值；历史库只存结构化报告，不含 Key、请求头；测试实测页面渲染文本与 `.db` 文件均不含测试假 Key。

**层边界**
- `app.py`：只做输入收集、调用 `engine.pipeline.verify`、调用 `audit.store`、展示；无判定规则，不直接 import `sqlite3`，不直接发起 HTTP。
- `ui/presentation.py`：纯格式化/HTML 转义/表格行映射，无判定逻辑。
- `audit/store.py`：**唯一** import `sqlite3` 的模块；只接收结构化 `VerifyReport`；唯一写库入口。
- `engine/`、`llm/gateway.py`：未新增判定逻辑、未引入页面依赖；`llm/gateway.py` 仍是唯一网络出口。
- `samples/sample_cases.json` 仍是示例唯一数据源（`samples/loader.py` 只负责读取）。

**历史库结构（`verify_runs` 表）**
`id`、`created_at`、`sample_id`、`sample_name`、`answer`、`score`、`average_weight`、`mode`、`mode_display`、`degrade_reason`、`model_calls`、`blocked_calls`、`budget_limit`、四类计数列、`report_json`（完整 `VerifyReport.to_dict()` 快照）。参数化 SQL；每次操作独立连接并提交。

---

## 二、逐项验收报告（实测）

### 验收 1：示例结果与批 1 一致

- **CLI 实测**：`python cli.py --rule-only` 退出码 0，样本期望核对“全部通过”：
  - 全对：`有支撑 / 有支撑 / 有支撑`，**100.0**
  - 含编造：`有支撑 / 有支撑 / 无支撑`，**66.7**
  - 改数字矛盾：`矛盾 / 有支撑`，**0.0**
- **页面实测（AppTest，同进程脚本测试）**：`test_three_samples_load_verify_and_match_batch1` 逐组点击“载入示例”→ 检查回答/出处与 JSON 完全一致 → 点击“开始核查”，三组页面结果的标签序列与分数均与批 1 修订后期望一致（100.0 / 66.7 / 0.0），`mode=rule`、`model_calls=0`、`ledger=[]`，指标卡与报告一致，高亮 HTML 存在；三条历史 `sample_id` 依次记录为 `number_changed`、`contains_fabrication`、`all_correct`（按新到旧）。
- **单一数据源实测**：`test_page_renders_disclaimers_and_uses_samples_as_single_source` 确认页面按钮来自 `load_cases()`，且 `app.py` 源码不含任何示例回答正文。

### 验收 2：历史功能（保存 / 查看 / 清空 / 重启保留）

| 项目 | 结果 | 实测证据 |
|---|---|---|
| 保存与读取 | 通过 | `test_store.py::test_save_list_get_roundtrip`：保存“含编造”得 id=1，`score=66.7`、计数 2/0/1/0，`get_run` 返回的 `report` 与 `report.to_dict()` 逐字段相等 |
| 列表顺序与上限 | 通过 | `test_list_newest_first_and_limit`：3 条按 id `[3,2,1]`；`limit=2` → `[3,2]`；`limit=0` → `[]` |
| 重启保留 | 通过 | `test_persistence_across_new_connections_and_restart`：保存后用独立 `sqlite3` 连接直接读文件，行数 1、id 一致；模块无内存缓存，重读成功。页面侧 `test_history_view_persists_across_restart_and_can_be_cleared` 新建 `AppTest`（全新会话状态）后仍显示“共 1 条”并可查看 |
| 页面查看历史 | 通过 | 点击 `view_run_1` 后 `viewing_run_id=1`，页面出现“历史记录 #1”、高亮 HTML 与“可信度分数 100.0” |
| 清空历史 | 通过 | 勾选确认后点击清空：`store.count_runs=0`、`viewing_run_id=None`、页面提示“已清空 1 条历史记录”、历史区显示“暂无历史记录”；再次新建 `AppTest` 仍为空；清空后新保存 id 从 1 重新开始 |
| 默认路径与覆盖 | 通过 | `test_default_db_path_and_env_override`：`AUDIT_DB_PATH` 生效；未设置时默认 `data/audit_history.db` |
| 不存 Key/请求头 | 通过 | `test_saved_file_contains_no_key_or_headers`：用假 Key + Mock 账本保存后，读取 `.db` 原始字节不含假 Key、`Authorization`、`Bearer` |

### 验收 3：降级明示，无 Key / 超限 / 429 不白屏

| 场景 | 结果 | 实测证据 |
|---|---|---|
| 无 Key 规则模式 | 通过（真运行） | 页面无 Key 状态显示“未检测到环境变量 ZHIPU_API_KEY”；输入模糊断言核查：`mode=rule`、`model_calls=0`、`blocked_calls=0`、`ledger=[]`、标签“不确定”、分数 50.0、账本表 0 个、页面显示“核查模式：规则模式”、无异常 |
| 429 降级（Mock） | 通过（Mock） | `FakeTransport` 返回 429：仅 1 次尝试、账本 1 条 `http_429`、`mode=rule_degraded`、警告条含“降级原因：HTTP 429 限流…1 条断言降级为规则保守判定”、标签“不确定”、分数 50.0、账本表格 1 个、无异常；页面渲染文本与 `.db` 原始字节均不含假 Key |
| 预算超限（Mock） | 通过（Mock） | 7 条模糊断言 + 200 Mock：HTTP 尝试 5 次、`blocked_calls=2`、账本 5 条、`mode=rule_degraded`、警告条含“调用预算已用尽（上限 5 次 HTTP 尝试）；2 条断言降级…”、分数 50.0、账本表格 1 个、调用摘要说明可见、无异常 |
| 核查异常不白屏 | 通过 | Mock 让 `engine.pipeline.verify` 抛 `RuntimeError`：页面显示“核查过程出现异常：RuntimeError…”，无未捕获异常，未写入历史 |
| 历史库写入失败 | 通过 | Mock `save_run` 抛错：核查结果仍显示（分数 100.0），页面警告“历史库写入失败（RuntimeError）”，无未捕获异常 |
| 历史库读取失败 | 通过 | Mock `list_runs` 抛错：页面警告“历史库读取失败（RuntimeError）。历史记录暂不可用，不影响本次核查。”，无未捕获异常 |
| 启动冒烟 | 通过 | `python -m streamlit run app.py --server.headless true --server.port 8765`（临时 `AUDIT_DB_PATH`）启动成功：`/_stcore/health` 返回 `ok`，`/` 返回 HTTP 200；测试后已停止进程并清理临时库 |

### 验收 4：测试全过与评分修订验证

- 全量实测：`python -m unittest discover -s tests -t .` → **Ran 115 tests, OK**（0 失败 0 错误，约 3.24s，Python 3.13.14，Streamlit 1.69.0）。
- 分模块实测（同一进程逐模块运行）：

| 模块 | 用例数 | 结果 | 耗时 |
|---|---|---|---|
| `test_textutil` | 7 | 通过 | 0.001s |
| `test_splitter` | 7 | 通过 | <0.001s |
| `test_retriever` | 7 | 通过 | <0.001s |
| `test_judge` | 27 | 通过 | 0.004s |
| `test_scorer` | 12 | 通过 | <0.001s |
| `test_gateway` | 15 | 通过 | 0.010s |
| `test_pipeline` | 8 | 通过 | 0.005s |
| `test_samples_e2e` | 6 | 通过 | 0.006s |
| `test_presentation` | 7 | 通过 | <0.001s |
| `test_store` | 9 | 通过 | 0.131s |
| `test_app` | 10 | 通过 | 3.007s |
| **合计** | **115** | **通过** | 约 3.24s |

- 评分修订专项（`test_scorer`）：固定权重不变；全有支撑 100.0；全矛盾 0.0；全无支撑 0.0；全不确定 50.0；有支撑+矛盾 0.0；矛盾+不确定 0.0；1 有支撑 + 2 矛盾（avg=-0.3333）截断为 0.0；2 有支撑 + 1 无支撑 = 66.7；空断言 0.0 且带“不评分”备注。
- 防篡改/注入：`test_highlight_escapes_user_html` 实测用户输入 `<b>西湖</b>` 在高亮区输出为 `&lt;b&gt;`，不产生原始 HTML 标签。

---

## 三、成本 / 调用报告

| 项目 | 实测 / 状态 |
|---|---|
| 批 2 真实模型 HTTP 请求次数 | **0 次**（环境未配置 `ZHIPU_API_KEY`；规则模式页面核查 0 次模型请求；模型路径页面测试全部用测试内 Mock transport） |
| 真实 API 现金支出 | **¥0**（未发生真实 API 调用；GLM-4-Flash 免费档额度/计费条款仍未经真实账单核对） |
| 依赖安装 | 本机通过 `python -m pip install streamlit` 安装开源 Streamlit 1.69.0（及依赖），无付费授权；这是一次性开发环境安装，未写入应用运行时费用 |
| Mock 数据声明 | 429/超限/200 Mock 返回的 token 数（如 11/7/18）为测试假数据，不是真实用量，不代表 GLM-4-Flash 表现 |
| 页面使用统计 | `.streamlit/config.toml` 设置 `gatherUsageStats = false`，关闭 Streamlit 使用统计收集；页面代码不调用外部网络（模型请求只能经 `llm/gateway.py`） |
| 单次核查调用上限 | 未变：`MAX_MODEL_CALLS_PER_VERIFY = 5`（按 HTTP 尝试计数，重试占额度）；页面 Mock 实测 7 条模糊断言只发 5 次、阻塞 2 条并明示降级原因 |
| 真实模型联调 / 延迟 / token / 限流 | **未验证**（无 Key，不能实测，不编造） |

**待有 Key 后（批 3 前必须补）**：设置 `ZHIPU_API_KEY` → `python cli.py` 验证规则/模型/账本；再 `python -m streamlit run app.py` 用模糊断言验证模型模式、429（若触发）、超限降级与页面展示；记录真实耗时/token/账单口径后再更新成本报告。

---

## 四、未验证项与已知问题清单

**未验证项**
1. **真实 GLM-4-Flash 联调**：鉴权、参数、响应字段、判定质量、真实 token 用量、延迟、真实 429 表现均未验证（无 Key）；沿用批 1 已知限制，审核要求在批 3 前补真实联调。
2. **真实浏览器人工视觉检查**：页面仅通过 Streamlit AppTest（同进程脚本测试）+ 本地服务健康检查/首页 200 验证；未在真实浏览器中逐项目视检查配色、窄屏布局、滚动与交互观感，也未截图。
3. **并发与长期运行**：SQLite 每操作独立连接（5s 超时），未做多用户并发写、长会话、大数据量压力测试；默认库未启用 WAL。
4. **依赖兼容范围**：仅在 Python 3.13.14 + Streamlit 1.69.0 实测；`requirements.txt` 写 `streamlit>=1.40`，更低版本未验证。

**已知问题（如实列出）**
1. **历史列表最多显示最近 50 条**（`HISTORY_LIST_LIMIT`，总条数另显示）；无分页/搜索，只能清空全部，不能单条删除。
2. **历史是快照**：查看历史展示保存时的 `report_json`，之后若调整引擎阈值/公式，旧记录不重算；这对审计可追溯是合理的，但需要知晓新旧记录口径可能不同。
3. **本地库含原文**：SQLite 明文保存回答、出处与判定结果，无加密、无账号/权限控制，定位为本机单用户工具；不要把敏感资料留在共享机器。
4. **页面详情区 Markdown**：断言原文/理由/片段在明细区按 Streamlit Markdown 展示（未 unsafe HTML，未做 Markdown 转义），含 Markdown 符号时可能影响排版；高亮区已做 HTML 转义。
5. **无 Key 状态与配置刷新**：Key 是否配置读取进程环境变量；给已运行的服务新增环境变量需重启服务。
6. **页面不暴露阈值**：检索门槛 0.30、支持阈值 0.90、预算上限 5 仍固定写在 `config.py`，页面不可调（符合“页面不含判定逻辑”的边界）。
7. **批 1 规则局限仍在**：词面匹配对同义改写保守、专名/单位/否定覆盖有限、复合句整句不确定等（详见 `docs/BATCH1_REPORT.md` 第四节），页面只如实展示这些判定，不做额外“聪明化”。
8. **自动保存失败可见但不可恢复**：历史库写入失败时页面保留当前结果并警告，但该次结果不会进历史，刷新后会丢失（页面无导出功能，导出不在本批范围）。

---

## 五、文件清单（实测行数）

- 页面与展示：`app.py`(416)、`ui/presentation.py`(133)、`ui/__init__.py`(1)、`.streamlit/config.toml`(2)、`requirements.txt`(1)
- 历史库：`audit/store.py`(193)、`audit/__init__.py`(1)
- 样本读取：`samples/loader.py`(17)
- 修订：`engine/scorer.py`(59)、`engine/pipeline.py`(141，仅备注)、`samples/sample_cases.json`(57，期望分数)、`cli.py`(122，改用 loader)、`config.py`(31)、`docs/BATCH1_REPORT.md`
- 批 2 新增测试：`tests/test_presentation.py`(100)、`tests/test_store.py`(150)、`tests/test_app.py`(296)
- 批 2 新增生产代码 761 行、新增测试 546 行；项目合计 4398 行（含全部测试与样本，实测 `wc -l`）。
