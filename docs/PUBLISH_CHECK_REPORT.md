# GitHub 发布前检查报告

> 依据：`docs/PUBLISH_CHECKLIST.md`。只做检查与修复，**未创建远程仓库、未推送**。
> 检查时间：2027-01-01。本地已 `git init`（main 分支、零提交、无远程）用于 `git status` 验证；初始提交等归白确认第四节清单后执行。
> 判定语义零改动：本批只改了 .gitignore、pyproject 注释段、批 5 报告一处路径脱敏；引擎/评分/阈值未动（全量 179 测试两次全过佐证）。

## 一、安全与隐私（最优先，逐项实测）

| 检查项 | 结果 | 实测说明 |
|---|---|---|
| 全仓库疑似密钥扫描 | **通过** | 正则扫描 `sk-`、`Bearer`、`Authorization` 赋值、`API_KEY="..."` 赋值、43+ 位长随机串：命中仅两类——① README 第 39/45 行 `"你的Key"` 占位符（非真实 Key）；② `tests/test_presentation.py` 第 86 行 Mock 假数据 `"Bearer secret"`（测试替身，明确非真实值）。**未发现任何真实密钥材质**，无需停下报告 |
| 个人信息扫描 | **发现 1 处，已修复** | 批 5 报告曾写本机用户目录路径（用户名泄露），已改写为不含用户名的表述（修复记录见第五节）；其余命中仅为检查清单自身的描述文字与 `.venv/` 三方库内部字符串（不进仓库）。邮箱/手机号/学校姓名：无命中；`NOTICE` 无个人信息 |
| 历史数据库与演示数据 | **通过（不进仓库）** | `data/`（演示历史库、导出 JSON/CSV、日志）整体被 .gitignore 忽略；`git check-ignore` 实证 `data/`、`*.db` 均命中忽略规则。理由：核查历史属用户本地数据，公开仓库不应携带任何历史记录与演示产物 |
| 截图检查 | **通过** | 抽查 README 首屏 `01_home_desktop.png` 与 `06_history_list.png`：均为页面渲染内容（占位提示、虚构样本「星辰新能源/星云科技」、本机时间戳），无个人路径、无 Key、无用户名、无真实地址；其余 11 张为同批同环境同口径截图 |
| .gitignore 覆盖 | **补 5 类后通过** | 原有 `__pycache__/ *.py[cod] *.egg-info/ .venv/ venv/ .workbuddy/ data/ *.db *.sqlite3 .streamlit/secrets.toml .pytest_cache/`；本次补充 `.idea/ .vscode/ .env .env.* *.log dist/ build/ .DS_Store`（IDE 配置/环境变量文件/日志/构建产物，原清单缺 .idea 与日志类） |

**git status 验证**（本地 init 后 `git status --porcelain`）：待纳项恰 23 个目录/文件（明细见第四节）；`git check-ignore -v` 实证 `.venv/ data/ .idea/ .workbuddy/ __pycache__/` 全部被忽略；`.streamlit/config.toml` 将纳入（内容仅 `gatherUsageStats=false` 与 `toolbarMode`，无敏感信息，属运行配置可公开）。

## 二、仓库门面

| 检查项 | 结果 | 实测说明 |
|---|---|---|
| README 首屏 | **通过** | 一句话定位（逐句核查 + 中立核查层 + 「无支撑≠错误」）+ 首屏截图 + 快速开始均在首两屏内 |
| 快速开始 · 网页路径 | **通过** | 全新 venv（Python 3.13.14）安装后 `python -m streamlit run app.py` 启动，`http://localhost:8799` 返回 **HTTP 200** |
| 快速开始 · SDK 路径 | **通过** | 陌生目录（非仓库内）按 README 5 行示例原样运行：分数 100.0、规则模式、有支撑×2，与 README 注释口径一致 |
| 快速开始 · MCP 路径 | **通过（补一处说明）** | 激活 venv（Scripts 进 PATH）后 README 最小连接代码原样跑通：工具列表恰 2 个、`score=100.0 mode=rule`。**注意**：未激活 venv 时 `command="answer-verify-mcp"` 因不在 PATH 报 WinError 2——属标准 venv 行为，不是示例错误；已在报告「待归白决定事项」提议 README 加一句「先激活 venv 或全局安装」（未擅自改动，等确认） |
| LICENSE / NOTICE / pyproject 一致 | **通过（修一处）** | LICENSE 为 Apache-2.0 官方全文；NOTICE 齐全且无个人信息；pyproject `name/version/license/description` 与 README 一致。**修复**：原 `[project.urls]` 为 `example.invalid` 占位且注释写「不推 GitHub」，与本次发布目标矛盾——已删占位段，改为注释说明「远程仓库创建并经归白确认后补充」 |
| 未验证项如实保留 | **通过** | README「已知限制与未验证项」保留真实 429（10 次调用未触发）、账单口径未核对、GUI 客户端未实测、仅本机环境实测等；无准确率宣称、无编造数据 |

## 三、代码与测试

| 检查项 | 结果 | 实测说明 |
|---|---|---|
| 干净环境全量测试 | **通过** | 全新 venv `pip install -e ".[web,mcp]"`（168s，有 wheel 缓存）→ `python -m unittest discover -s tests -t .` → **Ran 179 tests in 17.140s, OK**（0 失败 0 错误） |
| 调试残留 | **通过** | 全仓库无 `TODO/FIXME/XXX/HACK`；`print()` 全部位于 CLI（`cli.py`/`sdk_cli.py`/`audit/export.py`）与演示脚本（`demo_e2e.py`）的正常输出路径，非调试遗留 |
| 大文件 | **通过** | 排除 `.venv/.workbuddy/data/.git` 后无 >1MB 文件；最大的 13 张截图共约 1.2MB（单张 34–193KB），是 README 引用的验收凭证，保留 |
| CI 配置 | **未做（可选项）** | 清单标注可选；是否加 GitHub Actions（unittest + 三版本矩阵，免费额度内）列入待归白决定 |

## 四、初始提交内容清单（等归白确认）

**进仓库（23 项，git status 实证）：**

| 内容 | 理由 |
|---|---|
| `README.md` `ROADMAP.md` `LICENSE` `NOTICE` `.gitignore` | 仓库门面与许可，缺一不可 |
| `pyproject.toml` `requirements.txt` | 安装与依赖定义（SDK/网页/MCP 三条安装路径） |
| `app.py` `cli.py` `demo_e2e.py` `sdk_cli.py` `mcp_server.py` `ai_answer_verifier.py` `config.py` `models.py` | 六个入口 + 配置 + 数据模型；全部经干净环境实测 |
| `engine/`（6 模块） `llm/gateway.py` `audit/`（store+export） `ui/` `samples/`（2 JSON + loader） | 核心实现与唯一数据源；`samples/` 两份样本均为重构样本且来源已在报告注明 |
| `tests/`（19 文件，179 用例） | 公开测试是可信度凭证，且 CI 需要 |
| `docs/`（6 份批报告 + 计划书 + 检查清单 + 13 张截图） | 开发过程可追溯；截图是 README 依赖资源。**注意**：批报告含内部分工称谓（归白/点墨）与过程叙述，是否随公开仓库发布见第六节待决事项 |
| `.streamlit/config.toml` | 关闭用量统计与 toolbar 配置，无敏感信息 |

**不进仓库（已被 .gitignore 覆盖，git status 零出现）：**

| 内容 | 理由 |
|---|---|
| `data/`（演示历史库 .db、导出 JSON/CSV、.log） | 用户本地核查历史与演示产物，公开仓库不携带任何记录数据 |
| `.venv/` | 本地虚拟环境，可由 README 步骤复现 |
| `.idea/` `.vscode/` | IDE 个人配置（workspace.xml 含本机路径类信息），无公开价值 |
| `.workbuddy/` | WorkBuddy 工作区记忆与日志，项目协作文档，不公开 |
| `__pycache__/` `*.egg-info/` `dist/` `build/` | 构建产物，可再生 |
| `.env` `.env.*` `*.log`（仓库根级散落时） | 环境变量与日志文件，防 Key 误入的第一道闸 |

## 五、发现的问题与修复记录

| # | 问题 | 修复 | 判定语义影响 |
|---|---|---|---|
| 1 | 批 5 报告含本机用户目录路径（含个人用户名，此报告自身也一度复述了该用户名，同属残留；均已脱敏，不在任何文件中复述其值） | `docs/BATCH5_REPORT.md` 与本报告均已改写为不含用户名的表述；全文复扫用户名与本机绝对路径（计数见第六节修订记录） | 无 |
| 2 | `.gitignore` 缺 `.idea/`（目录已存在且含本机工作区配置）与 `*.log`/`.env` 等 | 补 `.idea/ .vscode/ .env .env.* *.log dist/ build/ .DS_Store` | 无 |
| 3 | `pyproject.toml` `[project.urls]` 为 `example.invalid` 占位且注释「不推 GitHub」，与发布目标矛盾 | 删占位段，改注释说明仓库 URL 创建远程后经归白确认再补 | 无 |

## 六、待归白决定事项

1. **docs/ 批报告是否随公开仓库发布**：报告含内部分工称谓（归白/点墨/WorkBuddy）、审核过程与「0 元预算」等项目内语境。可选项：全部发布（过程透明）/ 移除 docs 只留截图 / 改写称谓后发布。涉及仓库公开形象，不擅自决定。
2. **README MCP 一节是否补一句 venv 激活说明**：实测确认未激活 venv 时 `answer-verify-mcp` 不在 PATH（WinError 2）。建议加「若命令找不到，请先激活虚拟环境或以 `python mcp_server.py` 运行」。等确认后补。
3. **CI 配置**：是否加 GitHub Actions（如 3.10–3.13 矩阵跑 unittest，免费额度内）。可选项，等确认。
4. **远程仓库归属与 URL**：个人账号还是组织、仓库名 `ai-answer-verifier` 是否沿用、pyproject `[project.urls]` 填什么。确认后填入。

## 七、仓库简介文案与 Topics 建议

- **中文简介**：逐句核查 AI 回答与给定出处：有支撑/无支撑/矛盾/不确定四类判定 + 可解释分数；「无支撑」≠「错误」。无 Key 规则模式可跑，模型调用封顶 5 次。
- **英文简介**：Sentence-level fact-support checker for AI answers against given sources — 4 verdicts, explainable score, "unsupported ≠ false", rule mode works without any API key.
- **Topics 建议**：`fact-checking` `llm` `mcp` `rag` `verification` `streamlit` `python` `hallucination-detection`（可选 `model-context-protocol` `glm`）。

## 八、交付说明

- 本报告交付后**停下等归白确认**：不创建远程仓库、不推送、不做初始提交。
- 本地 `.git` 已初始化（main、零提交、无远程）——仅为 status 验证所需；如归白希望回退，删除 `.git` 目录即可。
- 临时发布 venv 已清理，未在仓库留下任何安装产物。

---

## 九、批准后修订记录（2027-01-01，归白批准发布方案后、推送前）

归白批准：docs 公开、补 README 说明、加 CI、仓库 `mxm660/ai-answer-verifier`。推送前修订如下：

1. **报告自身脱敏（归白审出）**：本报告第五节复述问题时曾把本机用户名原样写出，同属残留；已改写。全仓库复扫（范围=初始提交全部 24 项，只报计数不报值）：用户名 **0 命中**；真实绝对路径（D 盘项目路径/用户目录）**0 命中**；唯一命中为 `docs/PUBLISH_CHECKLIST.md` 第 9 行占位描述「C:/Users/...」（检查项说明文字，不含真实用户名，非残留，保留）。
2. **README MCP 一节**：补「找不到 `answer-verify-mcp` 命令？」venv 激活说明（实测依据见第三节）。
3. **CI**：新增 `.github/workflows/ci.yml`（unittest，Python 3.10–3.13 × ubuntu-latest 矩阵，`pip install -e ".[web,mcp]"`）。**CI 结果未验证**——未推送、Actions 尚未运行；首次推送后生效。本地仅 3.13.14 实测过，3.10–3.12 由 CI 首跑覆盖。
4. **pyproject**：`[project.urls]` 填入 `https://github.com/mxm660/ai-answer-verifier`（Homepage/Repository/Issues）。
5. **全量测试复跑**：`Ran 179 tests in 17.709s, OK`（0 失败 0 错误）。
6. **发布包**：`ai-answer-verifier-publish.zip`（仓库根，1,467,025 bytes，74 个文件，单一顶层目录 `ai-answer-verifier/`）= 初始提交 23 项 + `.github/workflows/ci.yml`；实测不含 `data/ .venv .git __pycache__ .idea .workbuddy` 及任何 `.pyc/.db/.log`。`*.zip` 已加入 .gitignore（包本身不进仓库）。git status 复验恰 24 项待纳。

**本报告交付后停下，等点墨推送；未创建远程仓库、未推送。**

---

## 十、CI 首跑修复：mcp 库结构化返回兼容（2027-01-01，归白批准修复、点墨审核）

仓库已推送 `github.com/mxm660/ai-answer-verifier`，CI 首跑两项发现：

1. **发布包漏 `sdk_cli.py`**：点墨已补推，本次**未改动该文件**。
2. **Python 3.10 失败**：`tests/test_mcp_server.py` 的 `test_verify_result_structure_and_samples_match_sdk`
   断言 `'answer' not found in {'result': {'answer': ...}}`——3.10 上 pip 解析到的旧版 mcp 2.x
   会把工具结构化输出包一层 `{"result": ...}`，而新版直接返回工具字典；测试解析助手未兼容两种形态。

### 修复方案（只加兼容层，判定语义/评分/阈值零改动，未删未改任何测试断言）

新增统一解包助手 `mcp_server.unwrap_structured_payload(sc)`：dict 且仅含 `"result"` 一个键、
其值也是 dict 时视为包裹层并解包，否则原样返回（本仓库两工具负载均无顶层 `"result"` 键，不会误伤）。

### 改动文件清单（3 个代码文件 + 本报告）

| 文件 | diff 要点 |
|---|---|
| `mcp_server.py` | `SERVER_VERSION` 之后新增模块级 `unwrap_structured_payload()`（含 docstring 说明两种形态与判断标准）；工具实现与返回结构不动 |
| `tests/test_mcp_server.py` | `_result_payload()` 改为：取 `structured_content`（非 dict 则回退解析 JSON 文本）后统一过 `unwrap_structured_payload` 再返回；原有 `json.loads` 回退路径保留；所有断言原样未动 |
| `demo_e2e.py` | `step_mcp` 的 payload 解析同样过一遍 `unwrap_structured_payload`；`from mcp_server import ...` 放在 `mcp` 导入成功的 try 块内（`mcp_server.py` 依赖 mcp 包，保持无 mcp 环境可跳过该段）；其余步骤不动 |
| `docs/PUBLISH_CHECK_REPORT.md` | 本节 |

### 验证记录

- 解包助手单点验证：新版形态（直接字典）原样返回、旧版形态（`{"result": {...}}`）解包成功；
  边界（混合键、非 dict、`result` 值非 dict）均不误伤，全部通过。
- 全量测试本地复跑：`Ran 179 tests in 17.090s, OK`（0 失败 0 错误；用例数与修复前一致，179）。
- 未验证项如实说明：本地环境为 Python 3.13 + 新版 mcp（直接形态）；旧版包裹形态由 CI 3.10 环境真实覆盖，
  本地仅以构造数据验证了解包逻辑本身。CI 3.10 复跑结果待点墨推送后回看。

**本节交付后停下，等点墨取文件推送；未自行推送、未建远程。**
