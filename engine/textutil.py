"""共享文本工具：归一化、分句、事实抽取（数字/日期/专名/否定）、检索分词与覆盖率。

只做确定性纯规则处理，不访问网络、不调模型。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# 基础归一化
# ---------------------------------------------------------------------------

def normalize_text(text: str, *, lower: bool = True) -> str:
    """NFKC（全角转半角）+ 折叠空白；可选英文小写。"""
    norm = unicodedata.normalize("NFKC", text or "")
    norm = re.sub(r"\s+", " ", norm).strip()
    return norm.lower() if lower else norm


def normalize_for_match(text: str) -> str:
    """用于包含匹配的归一化：去空白、小写。"""
    return re.sub(r"\s+", "", normalize_text(text, lower=True))


# ---------------------------------------------------------------------------
# 分句 / 分句内小句：保留原文偏移
# ---------------------------------------------------------------------------

_SENT_END_CHARS = set("。！？!?；;\n")
_SENT_END_ASCII_PERIOD = "."


def sentence_spans(text: str) -> List[Tuple[int, int, str]]:
    """按句末标点切句，返回 (start, end, 原文片段)，偏移相对传入 text。

    不在小数点上切分（如 6.38）；句末标点跟随前句保留；纯空白/标点段丢弃。
    """
    if not text:
        return []
    spans: List[Tuple[int, int, str]] = []
    n = len(text)
    start = 0
    i = 0
    while i < n:
        ch = text[i]
        is_end = ch in _SENT_END_CHARS
        if ch == _SENT_END_ASCII_PERIOD:
            prev_digit = i > 0 and text[i - 1].isdigit()
            next_digit = i + 1 < n and text[i + 1].isdigit()
            next_space_or_end = i + 1 >= n or text[i + 1].isspace()
            # 小数（prev_digit 且 next_digit）不切；句末句点（后面空白或结尾）切
            if next_space_or_end and not (prev_digit and next_digit):
                is_end = True
        if is_end:
            end = i + 1
            # 连续句末标点（如 ！？、...）合并到同一句
            while end < n and text[end] in _SENT_END_CHARS:
                end += 1
            _append_trimmed_spans(spans, text, start, end)
            start = end
            i = end
            continue
        i += 1
    if start < n:
        _append_trimmed_spans(spans, text, start, n)
    return spans


def _append_trimmed_spans(spans: List[Tuple[int, int, str]], text: str, start: int, end: int) -> None:
    seg = text[start:end]
    lead = len(seg) - len(seg.lstrip())
    trail = len(seg) - len(seg.rstrip())
    s = start + lead
    e = end - trail
    if e <= s:
        return
    piece = text[s:e]
    if not any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in piece):
        return
    spans.append((s, e, piece))


_CLAUSE_DELIMS = set("，,；;。！？!?\n")


def clause_spans(text: str) -> List[Tuple[int, int, str]]:
    """把片段切成小句（按逗号/分号/句末标点），偏移相对 text。"""
    spans: List[Tuple[int, int, str]] = []
    n = len(text)
    start = 0
    for i, ch in enumerate(text):
        if ch in _CLAUSE_DELIMS:
            _append_trimmed_spans(spans, text, start, i)
            start = i + 1
    if start < n:
        _append_trimmed_spans(spans, text, start, n)
    return spans


# ---------------------------------------------------------------------------
# 数字与日期事实
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class NumberFact:
    raw: str
    value: float          # 已乘换算系数（万/亿/千/百）
    dimension: str        # percent / currency / count / scaled / measure / plain
    unit: str             # 归一化后的单位（如 元、平方千米、%）
    start: int
    end: int


@dataclass(frozen=True)
class DateFact:
    year: Optional[int]
    month: Optional[int]
    day: Optional[int]
    raw: str
    start: int
    end: int


_UNIT_ALTERNATIVES = [
    "平方千米", "平方公里", "平方米", "立方千米", "立方米",
    "亿美元", "万美元", "亿元", "万元", "千元",
    "公里", "千米", "公斤", "千克", "厘米", "毫米", "个月", "小时", "分钟",
    "元", "亿", "万", "千", "百", "%", "年", "月", "日", "号",
    "个", "人", "名", "家", "座", "台", "件", "次", "倍", "米", "克", "吨", "秒",
]
_UNIT_PATTERN = "|".join(re.escape(u) for u in sorted(_UNIT_ALTERNATIVES, key=len, reverse=True))
_NUMBER_RE = re.compile(
    r"(?<![\d.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(" + _UNIT_PATTERN + r")?"
)
_SCALE_FACTORS = {"亿": 1e8, "万": 1e4, "千": 1e3, "百": 1e2}
_COUNT_UNITS = {"个", "人", "名", "家", "座", "台", "件", "次", "倍"}

_DATE_CN_RE = re.compile(r"(?<!\d)(\d{4})\s*年(?:\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*[日号])?)?")
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})(?:[-/.](\d{1,2}))?(?!\d)")
_DATE_MD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")


def _parse_unit(unit_text: str) -> Tuple[float, str, str]:
    """返回 (换算系数, 归一化单位, 维度)。"""
    u = (unit_text or "").strip()
    if not u:
        return 1.0, "", "plain"
    if u == "%":
        return 1.0, "%", "percent"
    factor = 1.0
    rest = u
    for prefix in ("亿", "万", "千", "百"):
        if rest.startswith(prefix):
            factor *= _SCALE_FACTORS[prefix]
            rest = rest[len(prefix):]
            break
    if rest == "":
        return factor, "", "scaled"
    if rest in ("元", "美元"):
        return factor, rest, "currency"
    if rest in _COUNT_UNITS:
        return factor, rest, "count"
    return factor, rest, "measure"


def extract_dates(text: str) -> List[DateFact]:
    """抽取日期：2024年、2024年5月、2024年5月1日、2024-05-01、5月1日。"""
    if not text:
        return []
    norm = normalize_text(text, lower=False)
    found: List[Tuple[int, int, DateFact]] = []

    def _add(y: Optional[int], m: Optional[int], d: Optional[int], s: int, e: int) -> None:
        if m is not None and not (1 <= m <= 12):
            return
        if d is not None and not (1 <= d <= 31):
            return
        if y is not None and not (1000 <= y <= 2999):
            return
        raw = norm[s:e]
        found.append((s, e, DateFact(y, m, d, raw, s, e)))

    for m in _DATE_CN_RE.finditer(norm):
        _add(int(m.group(1)), int(m.group(2)) if m.group(2) else None,
             int(m.group(3)) if m.group(3) else None, m.start(), m.end())
    for m in _DATE_ISO_RE.finditer(norm):
        _add(int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else None,
             m.start(), m.end())
    for m in _DATE_MD_RE.finditer(norm):
        _add(None, int(m.group(1)), int(m.group(2)), m.start(), m.end())

    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    chosen: List[Tuple[int, int, DateFact]] = []
    for s, e, fact in found:
        if any(not (e <= cs or s >= ce) for cs, ce, _ in chosen):
            continue
        chosen.append((s, e, fact))
    chosen.sort(key=lambda item: item[0])
    return [fact for _, _, fact in chosen]


def extract_numbers(text: str) -> List[NumberFact]:
    """抽取数字（排除日期里的数字与拉丁标识符内的数字）。"""
    if not text:
        return []
    norm = normalize_text(text, lower=False)
    date_spans = [(d.start, d.end) for d in extract_dates(norm)]
    out: List[NumberFact] = []
    for m in _NUMBER_RE.finditer(norm):
        s, e = m.start(), m.end()
        if any(not (e <= ds or s >= de) for ds, de in date_spans):
            continue
        # 跳过字母紧邻的数字（如 GPT-4、3D）
        if s > 0 and (norm[s - 1].isalpha() and ord(norm[s - 1]) < 128):
            continue
        if e < len(norm) and (norm[e].isalpha() and ord(norm[e]) < 128):
            continue
        int_part = m.group(1)
        frac = m.group(2)
        raw_num = int_part.replace(",", "") + (("." + frac) if frac is not None else "")
        try:
            value = float(raw_num)
        except ValueError:
            continue
        unit_raw = m.group(3) or ""
        factor, unit, dimension = _parse_unit(unit_raw)
        # "30年" 之类非日期时长保留为 measure；"2024年" 已被日期排除
        out.append(NumberFact(
            raw=norm[s:e].strip(),
            value=value * factor,
            dimension=dimension,
            unit=unit,
            start=s,
            end=e,
        ))
    return out


def numbers_compatible(a: NumberFact, b: NumberFact) -> bool:
    """维度与单位是否可比。scaled（不带单位的 万/亿）可与 currency/count/plain 比较。"""
    if a.dimension == b.dimension:
        if a.dimension in ("scaled", "plain"):
            return True
        return a.unit == b.unit
    pair = {a.dimension, b.dimension}
    if "scaled" in pair and pair <= {"scaled", "currency", "count", "plain"}:
        return True
    return False


def numbers_equal(a: NumberFact, b: NumberFact) -> bool:
    if not numbers_compatible(a, b):
        return False
    return abs(a.value - b.value) <= 1e-9 * max(1.0, abs(a.value), abs(b.value))


def compare_date(claim_date: DateFact, snippet_dates: Sequence[DateFact]) -> str:
    """单个断言日期与一组片段日期比较，返回 match / conflict / unknown。

    - match：存在片段日期在所有断言明确给出的分量上完全相同（片段可以更粗或更细）。
    - conflict：没有任何 match，且存在片段日期在任一共有的明确分量上不同。
    - unknown：其余（片段更粗、缺少断言的较低分量）。
    """
    conflict = False
    for sd in snippet_dates:
        c_parts = [(claim_date.year, sd.year), (claim_date.month, sd.month), (claim_date.day, sd.day)]
        c_specified = [(a, b) for a, b in c_parts if a is not None]
        if not c_specified:
            continue
        shared = [(a, b) for a, b in c_specified if b is not None]
        if any(a != b for a, b in shared):
            conflict = True
            continue
        if all(b is not None and a == b for a, b in c_specified):
            return "match"
    return "conflict" if conflict else "unknown"


# ---------------------------------------------------------------------------
# 专名（建在小型词表 + 引号/拉丁/机构后缀规则上；未登录专名是已知限制）
# ---------------------------------------------------------------------------

_PLACE_NAMES = [
    "中国", "北京", "上海", "天津", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南", "广东",
    "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾", "内蒙古", "广西",
    "西藏", "宁夏", "新疆", "香港", "澳门", "杭州", "南京", "苏州", "宁波", "温州",
    "合肥", "福州", "厦门", "济南", "青岛", "郑州", "武汉", "长沙", "广州", "深圳",
    "珠海", "成都", "西安", "昆明", "大连", "沈阳", "哈尔滨", "长春", "石家庄", "太原",
    "南昌", "贵阳", "兰州", "乌鲁木齐", "拉萨", "银川", "西宁", "呼和浩特", "南宁", "海口",
    "三亚", "西湖", "美国", "日本", "英国", "法国", "德国", "俄罗斯", "印度", "韩国",
    "新加坡", "加拿大", "澳大利亚", "意大利", "西班牙", "巴西", "巴黎", "伦敦", "纽约",
    "东京", "华盛顿", "洛杉矶", "旧金山", "柏林", "罗马", "莫斯科", "悉尼", "首尔", "曼谷",
    "迪拜", "硅谷", "欧洲", "亚洲", "非洲", "美洲",
]
_AWARD_NAMES = [
    "诺贝尔文学奖", "诺贝尔和平奖", "诺贝尔物理学奖", "诺贝尔化学奖", "诺贝尔生理学或医学奖",
    "诺贝尔奖", "雨果奖", "星云奖", "奥斯卡金像奖", "奥斯卡奖", "茅盾文学奖", "鲁迅文学奖",
    "图灵奖", "普利策奖", "格莱美奖", "金鸡奖", "金马奖", "金像奖", "金球奖", "奥运金牌",
    "世界遗产名录",
]
_ORG_SUFFIXES = ("大学", "学院", "医院", "银行", "集团", "公司", "研究院", "研究所",
                 "博物馆", "图书馆", "基金会", "协会", "委员会", "出版社")
_ORG_RE = re.compile(
    r"[\u4e00-\u9fff]{2,10}?(?:" + "|".join(_ORG_SUFFIXES) + r")"
)
_ORG_PREFIXES = sorted([
    "总部位于", "总部设在", "总部在", "成立于", "毕业于", "就读于", "任职于", "坐落于",
    "设立在", "位于", "来自", "创办于", "创立于", "也在", "都在", "曾于", "落户",
    "在", "于", "从", "自", "由", "是", "为", "的", "了", "和", "与", "及", "并",
    "也", "都", "曾", "已", "将", "他", "她", "它", "我", "你", "其", "该", "本", "这", "那",
], key=len, reverse=True)
_LATIN_STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "is", "are", "was", "were",
    "be", "with", "as", "by", "at", "from", "that", "this", "it", "its",
}
_LATIN_RE = re.compile(r"(?<![A-Za-z])[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)*(?![A-Za-z])")


@dataclass(frozen=True)
class ProperNoun:
    term: str       # 归一化后的词面
    category: str   # work / title / latin / place / award / org
    raw: str


def _trim_org(term: str) -> str:
    changed = True
    while changed:
        changed = False
        for prefix in _ORG_PREFIXES:
            if term.startswith(prefix) and len(term) - len(prefix) >= 3:
                term = term[len(prefix):]
                changed = True
                break
    return term


def extract_proper_nouns(text: str) -> List[ProperNoun]:
    if not text:
        return []
    norm_case = unicodedata.normalize("NFKC", text)
    norm = normalize_text(text, lower=True)
    out: Dict[Tuple[str, str], ProperNoun] = {}

    def add(term: str, category: str, raw: str) -> None:
        term_clean = normalize_text(term, lower=True)
        term_clean = re.sub(r"\s+", "", term_clean)
        if not term_clean:
            return
        if category in ("latin", "org") and len(term_clean) < 2:
            return
        out.setdefault((category, term_clean), ProperNoun(term_clean, category, raw))

    for m in re.finditer(r"《([^《》]{1,30})》", norm_case):
        add(m.group(1), "work", m.group(0))
    for m in re.finditer(r"[「『]([^」』]{1,30})[」』]", norm_case):
        add(m.group(1), "title", m.group(0))
    for m in _LATIN_RE.finditer(norm_case):
        raw = m.group(0)
        low = raw.lower()
        if low in _LATIN_STOPWORDS:
            continue
        add(low, "latin", raw)
    for place in _PLACE_NAMES:
        if place in norm:
            add(place, "place", place)
    for award in _AWARD_NAMES:
        if award in norm:
            add(award, "award", award)
    for m in _ORG_RE.finditer(norm):
        raw = m.group(0)
        trimmed = _trim_org(raw)
        if len(trimmed) >= 3:
            add(trimmed, "org", raw)
    return list(out.values())


def proper_nouns_compatible(a: ProperNoun, b: ProperNoun) -> bool:
    """同类专名比较：相同/包含视为兼容；机构名共享至少 2 字前缀视为兼容。"""
    if a.category != b.category:
        return False
    x, y = a.term, b.term
    if x == y or x in y or y in x:
        return True
    if a.category == "org":
        common = 0
        for cx, cy in zip(x, y):
            if cx != cy:
                break
            common += 1
        return common >= 2
    if a.category == "award" and (x == "诺贝尔奖" and y.startswith("诺贝尔")
                                  or y == "诺贝尔奖" and x.startswith("诺贝尔")):
        return True
    return False


# ---------------------------------------------------------------------------
# 否定极性（启发式；已知限制见交付说明）
# ---------------------------------------------------------------------------

_NEGATION_MASK = ["不仅", "不但", "不少", "不断", "不同", "不久", "不错", "不管", "不论",
                  "无论", "非常", "未来", "有意思"]
_NEGATION_CUES = sorted([
    "不可能", "不属于", "不包括", "不存在", "不是", "不会", "不能", "没有", "并未", "并不",
    "并非", "从未", "尚未", "不再", "无需", "未能", "不在", "不到", "不如",
    "不", "没", "无", "未", "非", "别", "莫", "勿",
], key=len, reverse=True)


def negation_count(text: str) -> int:
    if not text:
        return 0
    masked = unicodedata.normalize("NFKC", text)
    for word in sorted(_NEGATION_MASK, key=len, reverse=True):
        masked = masked.replace(word, "□" * len(word))
    count = 0
    for cue in _NEGATION_CUES:
        n = masked.count(cue)
        if n:
            count += n
            masked = masked.replace(cue, "□" * len(cue))
    return count


# ---------------------------------------------------------------------------
# 检索分词与覆盖率（向量的轻量替代：数字/日期/拉丁/汉字二元组加权集合）
# ---------------------------------------------------------------------------

_STOP_BIGRAMS = {
    "的是", "是什", "什么", "怎么", "如何", "为什", "可以", "一个", "这个", "那个", "这些",
    "那些", "一些", "我们", "他们", "她们", "它们", "你们", "以及", "或者", "而且", "并且",
    "但是", "然而", "不过", "虽然", "尽管", "因为", "所以", "因此", "由于", "如果", "那么",
    "即使", "无论", "不管", "作为", "成为", "进行", "通过", "根据", "按照", "关于", "对于",
    "方面", "情况", "问题", "主要", "包括", "例如", "比如", "此外", "同时", "其中", "之一",
    "第一", "第二", "第三", "以上", "以下", "之后", "之前", "以后", "以前", "之间", "左右",
    "大约", "约为", "共计", "分别", "相关", "有关", "不同", "相同", "各种", "所有", "全部",
    "部分", "很多", "许多", "大量", "少量", "这种", "那种", "一种", "一样", "一直", "一定",
    "非常", "比较", "更加", "最为", "十分", "特别", "尤其", "已经", "正在", "将会", "需要",
    "应该", "必须", "可能", "能够", "我们", "自己", "目前", "曾经", "同时",
}
_STOP_CHARS = set("的了是在和与及或也都就而之其为以于对把被让给从到由中上下个这那有会要可能是很更最等并且但")


def _is_stop_bigram(bg: str) -> bool:
    if bg in _STOP_BIGRAMS:
        return True
    return all(ch in _STOP_CHARS for ch in bg)


@lru_cache(maxsize=4096)
def _token_items_cached(text: str) -> Tuple[Tuple[str, float], ...]:
    """返回 ((token, weight), ...)，权重固定：数字/日期/拉丁 2.2，汉字二元组 1.0。"""
    if not text:
        return tuple()
    norm_case = unicodedata.normalize("NFKC", text)
    norm = normalize_text(text, lower=True)
    weights: Dict[str, float] = {}

    def bump(token: str, w: float) -> None:
        if w > weights.get(token, 0.0):
            weights[token] = w

    dates = extract_dates(norm)
    numbers = extract_numbers(norm)
    for d in dates:
        key = f"#date:{d.year or 0:04d}-{d.month or 0:02d}-{d.day or 0:02d}"
        bump(key, 2.2)
    for n in numbers:
        val = f"{n.value:.6g}"
        bump(f"#num:{n.dimension}:{n.unit}:{val}", 2.2)
    for m in _LATIN_RE.finditer(norm_case):
        low = m.group(0).lower()
        if low in _LATIN_STOPWORDS or len(low) < 2:
            continue
        bump(f"#latin:{low}", 1.8)
    # 数字/日期及其单位已由规范化 token 表达，避免再生成"亿元/万元"之类的单位二元组造成口径不一致
    masked = list(norm)
    for fact in list(dates) + list(numbers):
        for pos in range(max(0, fact.start), min(len(masked), fact.end)):
            masked[pos] = " "
    cjk_text = "".join(masked)
    for run in re.findall(r"[\u4e00-\u9fff]+", cjk_text):
        if len(run) == 1:
            if run not in _STOP_CHARS:
                bump(run, 1.0)
            continue
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if not _is_stop_bigram(bg):
                bump(bg, 1.0)
    return tuple(weights.items())


def token_weights(text: str) -> Dict[str, float]:
    return dict(_token_items_cached(text))


@lru_cache(maxsize=8192)
def _token_set_cached(text: str) -> FrozenSet[str]:
    return frozenset(token for token, _ in _token_items_cached(text))


def coverage_ratio(claim_text: str, snippet_text: str) -> float:
    """断言权重中有多少比例出现在片段里（0~1）；只衡量词面重合，不等于语义蕴含。

    额外规则：去掉空白后的断言原文完整出现在片段中（原文复述/子串）记 1.0，
    避免跨词边界二元组（如"技总"对"技成…总部"）使逐字复述被低估。
    """
    norm_claim = normalize_for_match(claim_text)
    if len(norm_claim) >= 4 and norm_claim in normalize_for_match(snippet_text):
        return 1.0
    cw = token_weights(claim_text)
    total = sum(cw.values())
    if total <= 0:
        return 0.0
    sw = _token_set_cached(snippet_text)
    matched = sum(w for token, w in cw.items() if token in sw)
    return matched / total
