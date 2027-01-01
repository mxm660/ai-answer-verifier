"""固定配置：所有阈值、模型参数、预算上限集中在此，样本判定可复现。"""

# ---------- 硬约束 ----------
API_KEY_ENV = "ZHIPU_API_KEY"          # Key 只从该环境变量读取
MAX_MODEL_CALLS_PER_VERIFY = 5         # 单次核查 HTTP 尝试硬上限（重试也占额度）

# ---------- 模型（智谱 GLM-4-Flash 免费档） ----------
MODEL_NAME = "glm-4-flash"
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
# 固定生成参数，保证可复现
MODEL_TEMPERATURE = 0.01
MODEL_TOP_P = 0.7
MODEL_MAX_TOKENS = 400
MODEL_TIMEOUT_SECONDS = 30
# 每个断言因 5xx/网络错误最多重试 1 次（每次重试都计 1 次 HTTP 尝试）；429 不重试
MAX_RETRY_PER_CLAIM = 1
RETRY_BACKOFF_SECONDS = 0.5
# 注入模型上下文的片段限制
MAX_SNIPPETS_PER_CLAIM = 3
MAX_SNIPPET_CHARS_IN_PROMPT = 600

# ---------- 检索与判定阈值（批 1 固定版，调整需改此文件并重跑测试） ----------
RETRIEVAL_MIN_SIMILARITY = 0.30   # 非空片段的相关性门槛，低于门槛视为未找到 -> 无支撑
SUPPORT_MIN_COVERAGE = 0.90       # 规则判"有支撑"所需的词面覆盖下限（保守：近似原文复述）
NEGATION_OVERLAP_MIN = 0.35       # 否定极性冲突所需的最小分句覆盖
TOP_K_SNIPPETS = 3

# ---------- 批 2：历史库（只有 audit/store.py 读写） ----------
HISTORY_DB_ENV = "AUDIT_DB_PATH"            # 可用环境变量覆盖历史库文件路径（测试/自定义位置）
HISTORY_DB_FILENAME = "audit_history.db"    # 默认放在项目 data/ 下，重启后保留
HISTORY_LIST_LIMIT = 50                     # 页面历史列表最多展示条数
