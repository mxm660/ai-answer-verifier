# AI回答核查器 · GitHub 发布前检查清单

> 目标：公开仓库 `ai-answer-verifier`。本清单只做检查与修复，**不创建远程仓库、不推送、不发布**，等归白确认后再推。
> 硬约束：不输出任何 Key 的值/长度/片段；发现疑似密钥只报文件与行号、立即停下报告。

## 一、安全与隐私（最优先，逐项实测）

- [ ] 全仓库扫描疑似密钥：`sk-`、Bearer、Authorization、API_KEY 赋值、长随机串；只报位置不报值
- [ ] 个人信息扫描：Windows 用户名路径（C:\Users\...）、D 盘绝对路径、邮箱、手机号、学校/姓名等个人信息
- [ ] 历史数据库与演示数据：`data/`、SQLite 文件、导出 JSON/CSV 是否该进仓库；默认不进，加 .gitignore 并说明
- [ ] 截图检查：README 截图里无个人信息、无 Key、无本机路径
- [ ] .gitignore 覆盖：__pycache__、venv、.env、data/、*.db、日志、IDE 配置；用 `git status` 验证无误纳文件

## 二、仓库门面

- [ ] README 首屏：一句话定位（逐句核查 AI 回答与出处；无支撑≠错误）、截图、快速开始
- [ ] 快速开始陌生人验证：全新 venv 按 README 原样跑通（网页/SDK/MCP 三条路径至少各一）
- [ ] LICENSE（Apache-2.0）+ NOTICE 齐全；pyproject 元数据（name/version/description/license）与 README 一致
- [ ] 未验证项如实保留（429、账单口径、GUI 客户端），不夸大准确率、无编造数据
- [ ] 仓库简介文案备好：一句话英文+中文；Topics 标签建议（如 mcp、llm、rag、fact-checking）

## 三、代码与测试

- [ ] 全量测试在干净环境通过（记录数字）；CI 配置可选（GitHub Actions 跑 unittest，免费额度内）
- [ ] 无调试残留、无 TODO 冒充完成、无大文件（>1MB 文件逐个说明去留）
- [ ] 初始提交内容清单列出：哪些文件进、哪些不进，附理由，等归白确认

## 四、交付

- 检查报告 `docs/PUBLISH_CHECK_REPORT.md`：逐项结果、发现的问题与修复、仍需归白决定的事项
- 交付后停下等审核；不创建远程仓库、不推送
