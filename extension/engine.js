/**
 * AI 回答核查器 · 浏览器插件版规则引擎（批 7）。
 *
 * 由 Python 规则引擎逐函数移植（engine/textutil.py、splitter.py、retriever.py、
 * judge.py、scorer.py、pipeline.py），判定语义、评分公式、阈值与 Python 版完全一致：
 * - 「无支撑」只表示所给出处里找不到依据，不等于这句话是错的；
 * - 找得到相关片段但判不清 -> 不确定；
 * - 矛盾：相关片段给出冲突的数字/日期/专名/否定极性；
 * - 评分：score = max(0, avg) * 100，权重 有支撑=1 / 不确定=0.5 / 无支撑=0 / 矛盾=-1；
 * - 阈值：检索最低相似度 0.30、有支撑覆盖 0.90（与 config.py 一致，不许单独调整）。
 *
 * 约束：
 * - 纯函数、零依赖、无 DOM、无任何网络 API（fetch/XHR/WebSocket 都不存在于本文件）；
 * - 插件第一版只有规则模式（无模型增强），verify() 输出与 Python SDK 门面
 *   verify(answer, sources, enable_model=False) 的 VerifyReport.to_dict() 同构；
 * - 可在浏览器（MV3 扩展）与 Node（对账测试）中直接运行，不引入构建工具。
 *
 * 已知移植差异（不影响本仓库样本与测试，见 docs/BATCH7_REPORT.md）：
 * - JS 字符串为 UTF-16：增补平面字符（如生僻 emoji）的偏移与 Python 码点偏移不一致；
 * - 空白判定用 JS \s（比 Python 多 \ufeff、少 \x1c-\x1f）；大小写转换用 toLowerCase()。
 */

"use strict";

(function (root) {
  // ==========================================================================
  // 配置（与 config.py 一致；调整必须两端同步并重跑对账）
  // ==========================================================================
  const CONFIG = {
    RETRIEVAL_MIN_SIMILARITY: 0.30,  // 非空片段的相关性门槛，低于门槛视为未找到 -> 无支撑
    SUPPORT_MIN_COVERAGE: 0.90,      // 规则判"有支撑"所需的词面覆盖下限
    NEGATION_OVERLAP_MIN: 0.35,      // 否定极性冲突所需的最小分句覆盖
    TOP_K_SNIPPETS: 3,
    MAX_SNIPPET_CHARS: 300,          // 与 engine/retriever.py MAX_SNIPPET_CHARS 一致
    BUDGET_LIMIT: 5,                 // 单次核查模型 HTTP 尝试硬上限（JS 版恒为规则模式，仅口径对齐）
  };

  const LABEL_SUPPORTED = "有支撑";
  const LABEL_UNSUPPORTED = "无支撑";
  const LABEL_CONTRADICTED = "矛盾";
  const LABEL_UNCERTAIN = "不确定";
  const ALL_LABELS = [LABEL_SUPPORTED, LABEL_UNSUPPORTED, LABEL_CONTRADICTED, LABEL_UNCERTAIN];

  const METHOD_RULE = "rule";
  const METHOD_SPLIT_UNCERTAIN = "split_uncertain";

  const LABEL_WEIGHTS = {
    [LABEL_SUPPORTED]: 1.0,
    [LABEL_UNCERTAIN]: 0.5,
    [LABEL_UNSUPPORTED]: 0.0,
    [LABEL_CONTRADICTED]: -1.0,
  };

  const MODE_RULE = "rule";
  const MODE_DISPLAY = { [MODE_RULE]: "规则模式" };

  const SCORE_FORMULA_NOTE =
    "评分公式：有支撑=1、不确定=0.5、无支撑=0、矛盾=-1；" +
    "平均权重 avg 后按 max(0, avg)*100 映射到 0–100";

  // ==========================================================================
  // 数值格式化：模拟 Python "%.6g" / round(x, n)，保证 token key 与四舍五入两端一致
  // ==========================================================================

  /** 模拟 Python "%.6g"（6 位有效数字，必要时候科学计数法，指数至少 2 位）。 */
  function pyFormatG6(x) {
    if (!isFinite(x)) return String(x);
    if (x === 0) return "0";
    const sign = x < 0 ? "-" : "";
    const ax = Math.abs(x);
    let exp = Math.floor(Math.log10(ax));
    if (ax / Math.pow(10, exp) >= 10) exp += 1;
    if (exp < -4 || exp >= 6) {
      let mant = Number((ax / Math.pow(10, exp)).toPrecision(6));
      if (mant >= 10) { mant = Number((mant / 10).toPrecision(6)); exp += 1; }
      let ms = mant.toPrecision(6);
      if (ms.indexOf(".") >= 0) ms = ms.replace(/0+$/, "").replace(/\.$/, "");
      const es = String(Math.abs(exp)).padStart(2, "0");
      return sign + ms + "e" + (exp < 0 ? "-" : "+") + es;
    }
    const digits = Math.max(0, 6 - 1 - exp);
    let s = ax.toFixed(digits);
    if (s.indexOf(".") >= 0) s = s.replace(/0+$/, "").replace(/\.$/, "");
    return sign + s;
  }

  /**
   * 模拟 Python round(x, n)：按双精度实值的十进制展开取最近值。
   * 与 JS toFixed 同为"最近小数"，仅十进制恰在正中间的平局（二进制可精确表示时）
   * 处理不同（Python 取偶数）；本仓库样本与对账数据不触及该差异。
   */
  function pyRound(x, n) {
    return Number(x.toFixed(n));
  }

  function pyRound1(x) { return pyRound(x, 1); }
  function pyRound3(x) { return pyRound(x, 3); }
  function pyRound4(x) { return pyRound(x, 4); }

  // ==========================================================================
  // 基础归一化（对应 textutil.normalize_text / normalize_for_match）
  // ==========================================================================

  function normalizeText(text, lower) {
    if (lower === undefined) lower = true;
    let norm = (text || "").normalize("NFKC");
    norm = norm.replace(/\s+/g, " ").trim();
    return lower ? norm.toLowerCase() : norm;
  }

  function normalizeForMatch(text) {
    return normalizeText(text, true).replace(/\s+/g, "");
  }

  const ALNUM_RE = /[\p{L}\p{N}]/u;
  const ASCII_LETTER_RE = /[A-Za-z]/;
  const DIGIT_RE = /[0-9]/;
  const CJK_RUN_RE = /[\u4e00-\u9fff]+/g;

  function isAlnumChar(ch) {
    return ALNUM_RE.test(ch);
  }

  function pyLstripLen(seg) { return seg.length - seg.replace(/^\s+/, "").length; }
  function pyRstripLen(seg) { return seg.length - seg.replace(/\s+$/, "").length; }

  // ==========================================================================
  // 分句 / 小句（保留原文偏移）（对应 textutil.sentence_spans / clause_spans）
  // ==========================================================================

  const SENT_END_CHARS = "。！？!?；;\n";
  const CLAUSE_DELIMS = "，,；;。！？!?\n";

  function isSentEndChar(ch) { return SENT_END_CHARS.indexOf(ch) >= 0; }
  function isClauseDelim(ch) { return CLAUSE_DELIMS.indexOf(ch) >= 0; }

  function appendTrimmedSpans(spans, text, start, end) {
    const seg = text.slice(start, end);
    const lead = pyLstripLen(seg);
    const trail = pyRstripLen(seg);
    const s = start + lead;
    const e = end - trail;
    if (e <= s) return;
    const piece = text.slice(s, e);
    for (const ch of piece) {
      if (isAlnumChar(ch)) { spans.push([s, e, piece]); return; }
    }
    // 没有任何字母/数字/汉字 -> 丢弃（对应 Python 的 any(...) 检查）
  }

  function sentenceSpans(text) {
    if (!text) return [];
    const spans = [];
    const n = text.length;
    let start = 0;
    let i = 0;
    while (i < n) {
      const ch = text[i];
      let isEnd = isSentEndChar(ch);
      if (ch === ".") {
        const prevDigit = i > 0 && DIGIT_RE.test(text[i - 1]);
        const nextDigit = i + 1 < n && DIGIT_RE.test(text[i + 1]);
        const nextSpaceOrEnd = i + 1 >= n || /\s/.test(text[i + 1]);
        // 小数（前一字符与后一字符都是数字）不切；句末句点（后面空白或结尾）切
        if (nextSpaceOrEnd && !(prevDigit && nextDigit)) isEnd = true;
      }
      if (isEnd) {
        let end = i + 1;
        // 连续句末标点（如 ！？、...）合并到同一句
        while (end < n && isSentEndChar(text[end])) end += 1;
        appendTrimmedSpans(spans, text, start, end);
        start = end;
        i = end;
        continue;
      }
      i += 1;
    }
    if (start < n) appendTrimmedSpans(spans, text, start, n);
    return spans;
  }

  function clauseSpans(text) {
    const spans = [];
    const n = text.length;
    let start = 0;
    for (let i = 0; i < n; i++) {
      if (isClauseDelim(text[i])) {
        appendTrimmedSpans(spans, text, start, i);
        start = i + 1;
      }
    }
    if (start < n) appendTrimmedSpans(spans, text, start, n);
    return spans;
  }

  // ==========================================================================
  // 数字与日期事实（对应 textutil 的 NumberFact / DateFact 及抽取、比较函数）
  // ==========================================================================

  const UNIT_ALTERNATIVES = [
    "平方千米", "平方公里", "平方米", "立方千米", "立方米",
    "亿美元", "万美元", "亿元", "万元", "千元",
    "公里", "千米", "公斤", "千克", "厘米", "毫米", "个月", "小时", "分钟",
    "元", "亿", "万", "千", "百", "%", "年", "月", "日", "号",
    "个", "人", "名", "家", "座", "台", "件", "次", "倍", "米", "克", "吨", "秒",
  ];
  // 稳定排序：按长度降序（与 Python sorted(key=len, reverse=True) 的稳定序一致）
  const UNIT_PATTERN = UNIT_ALTERNATIVES.slice()
    .sort((a, b) => b.length - a.length)
    .map((u) => u.replace(/[.*+?^${}()|[\]\\%]/g, "\\$&"))
    .join("|");

  const NUMBER_RE = new RegExp(
    "(?<![\\d.])(\\d{1,3}(?:,\\d{3})+|\\d+)(?:\\.(\\d+))?\\s*(" + UNIT_PATTERN + ")?",
    "g"
  );

  const SCALE_FACTORS = { "亿": 1e8, "万": 1e4, "千": 1e3, "百": 1e2 };
  const COUNT_UNITS = ["个", "人", "名", "家", "座", "台", "件", "次", "倍"];

  const DATE_CN_RE = /(?<!\d)(\d{4})\s*年(?:\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*[日号])?)?/g;
  const DATE_ISO_RE = /(?<!\d)(\d{4})[-/.](\d{1,2})(?:[-/.](\d{1,2}))?(?!\d)/g;
  const DATE_MD_RE = /(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]/g;

  /** 返回 [换算系数, 归一化单位, 维度]（对应 textutil._parse_unit）。 */
  function parseUnit(unitText) {
    const u = (unitText || "").trim();
    if (!u) return [1.0, "", "plain"];
    if (u === "%") return [1.0, "%", "percent"];
    let factor = 1.0;
    let rest = u;
    for (const prefix of ["亿", "万", "千", "百"]) {
      if (rest.indexOf(prefix) === 0) {
        factor *= SCALE_FACTORS[prefix];
        rest = rest.slice(prefix.length);
        break;
      }
    }
    if (rest === "") return [factor, "", "scaled"];
    if (rest === "元" || rest === "美元") return [factor, rest, "currency"];
    if (COUNT_UNITS.indexOf(rest) >= 0) return [factor, rest, "count"];
    return [factor, rest, "measure"];
  }

  function extractDates(text) {
    if (!text) return [];
    const norm = normalizeText(text, false);
    const found = [];

    function add(y, m, d, s, e) {
      if (m !== null && m !== undefined && !(m >= 1 && m <= 12)) return;
      if (d !== null && d !== undefined && !(d >= 1 && d <= 31)) return;
      if (y !== null && y !== undefined && !(y >= 1000 && y <= 2999)) return;
      found.push([s, e, { year: y, month: m, day: d, raw: norm.slice(s, e), start: s, end: e }]);
    }

    let m;
    DATE_CN_RE.lastIndex = 0;
    while ((m = DATE_CN_RE.exec(norm)) !== null) {
      add(parseInt(m[1], 10), m[2] ? parseInt(m[2], 10) : null, m[3] ? parseInt(m[3], 10) : null, m.index, m.index + m[0].length);
    }
    DATE_ISO_RE.lastIndex = 0;
    while ((m = DATE_ISO_RE.exec(norm)) !== null) {
      add(parseInt(m[1], 10), parseInt(m[2], 10), m[3] ? parseInt(m[3], 10) : null, m.index, m.index + m[0].length);
    }
    DATE_MD_RE.lastIndex = 0;
    while ((m = DATE_MD_RE.exec(norm)) !== null) {
      add(null, parseInt(m[1], 10), parseInt(m[2], 10), m.index, m.index + m[0].length);
    }

    // 按起始位置排序，同起点取更长者；贪心去重叠（与 Python 稳定排序一致）
    found.sort((a, b) => (a[0] - b[0]) || ((b[1] - b[0]) - (a[1] - a[0])));
    const chosen = [];
    for (const item of found) {
      const s = item[0], e = item[1];
      let overlap = false;
      for (const c of chosen) {
        if (!(e <= c[0] || s >= c[1])) { overlap = true; break; }
      }
      if (!overlap) chosen.push(item);
    }
    chosen.sort((a, b) => a[0] - b[0]);
    return chosen.map((c) => c[2]);
  }

  function extractNumbers(text) {
    if (!text) return [];
    const norm = normalizeText(text, false);
    const dateSpans = extractDates(norm).map((d) => [d.start, d.end]);
    const out = [];
    let m;
    NUMBER_RE.lastIndex = 0;
    while ((m = NUMBER_RE.exec(norm)) !== null) {
      const s = m.index;
      const e = m.index + m[0].length;
      let inDate = false;
      for (const ds of dateSpans) {
        if (!(e <= ds[0] || s >= ds[1])) { inDate = true; break; }
      }
      if (inDate) continue;
      // 跳过字母紧邻的数字（如 GPT-4、3D）
      if (s > 0 && ASCII_LETTER_RE.test(norm[s - 1])) continue;
      if (e < norm.length && ASCII_LETTER_RE.test(norm[e])) continue;
      const intPart = m[1];
      const frac = m[2];
      const rawNum = intPart.replace(/,/g, "") + (frac !== undefined ? "." + frac : "");
      const base = parseFloat(rawNum);
      if (isNaN(base)) continue;
      const unitRaw = m[3] || "";
      const parsed = parseUnit(unitRaw);
      out.push({
        raw: norm.slice(s, e).trim(),
        value: base * parsed[0],
        dimension: parsed[2],
        unit: parsed[1],
        start: s,
        end: e,
      });
    }
    return out;
  }

  function numbersCompatible(a, b) {
    if (a.dimension === b.dimension) {
      if (a.dimension === "scaled" || a.dimension === "plain") return true;
      return a.unit === b.unit;
    }
    const dims = [a.dimension, b.dimension];
    if (dims.indexOf("scaled") >= 0 &&
        dims.every((d) => ["scaled", "currency", "count", "plain"].indexOf(d) >= 0)) {
      return true;
    }
    return false;
  }

  function numbersEqual(a, b) {
    if (!numbersCompatible(a, b)) return false;
    return Math.abs(a.value - b.value) <= 1e-9 * Math.max(1.0, Math.abs(a.value), Math.abs(b.value));
  }

  /**
   * 单个断言日期与一组片段日期比较，返回 match / conflict / unknown。
   * match：片段日期在断言明确给出的所有分量上完全相同（片段可更粗或更细）；
   * conflict：无 match 且存在片段日期在任一共有的明确分量上不同；
   * unknown：其余（片段更粗、缺少断言的较低分量）。
   */
  function compareDate(claimDate, snippetDates) {
    let conflict = false;
    for (const sd of snippetDates) {
      const cParts = [[claimDate.year, sd.year], [claimDate.month, sd.month], [claimDate.day, sd.day]];
      const cSpecified = cParts.filter((p) => p[0] !== null && p[0] !== undefined);
      if (cSpecified.length === 0) continue;
      const shared = cSpecified.filter((p) => p[1] !== null && p[1] !== undefined);
      if (shared.some((p) => p[0] !== p[1])) { conflict = true; continue; }
      if (cSpecified.every((p) => p[1] !== null && p[1] !== undefined && p[0] === p[1])) return "match";
    }
    return conflict ? "conflict" : "unknown";
  }

  // ==========================================================================
  // 专名（对应 textutil 专名抽取与比较）
  // ==========================================================================

  const PLACE_NAMES = [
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
  ];
  const AWARD_NAMES = [
    "诺贝尔文学奖", "诺贝尔和平奖", "诺贝尔物理学奖", "诺贝尔化学奖", "诺贝尔生理学或医学奖",
    "诺贝尔奖", "雨果奖", "星云奖", "奥斯卡金像奖", "奥斯卡奖", "茅盾文学奖", "鲁迅文学奖",
    "图灵奖", "普利策奖", "格莱美奖", "金鸡奖", "金马奖", "金像奖", "金球奖", "奥运金牌",
    "世界遗产名录",
  ];
  const ORG_SUFFIXES = ["大学", "学院", "医院", "银行", "集团", "公司", "研究院", "研究所",
    "博物馆", "图书馆", "基金会", "协会", "委员会", "出版社"];
  const ORG_RE = new RegExp("[\\u4e00-\\u9fff]{2,10}?(?:" + ORG_SUFFIXES.join("|") + ")", "g");
  const ORG_PREFIXES = [
    "总部位于", "总部设在", "总部在", "成立于", "毕业于", "就读于", "任职于", "坐落于",
    "设立在", "位于", "来自", "创办于", "创立于", "也在", "都在", "曾于", "落户",
    "在", "于", "从", "自", "由", "是", "为", "的", "了", "和", "与", "及", "并",
    "也", "都", "曾", "已", "将", "他", "她", "它", "我", "你", "其", "该", "本", "这", "那",
  ].sort((a, b) => b.length - a.length);
  const LATIN_STOPWORDS = new Set([
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "is", "are", "was", "were",
    "be", "with", "as", "by", "at", "from", "that", "this", "it", "its",
  ]);
  const LATIN_RE = /(?<![A-Za-z])[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)*(?![A-Za-z])/g;

  function trimOrg(term) {
    let changed = true;
    while (changed) {
      changed = false;
      for (const prefix of ORG_PREFIXES) {
        if (term.indexOf(prefix) === 0 && term.length - prefix.length >= 3) {
          term = term.slice(prefix.length);
          changed = true;
          break;
        }
      }
    }
    return term;
  }

  function extractProperNouns(text) {
    if (!text) return [];
    const normCase = (text || "").normalize("NFKC");
    const norm = normalizeText(text, true);
    const out = new Map(); // key: category + "\u0000" + term，保持插入序（对应 Python dict）

    function add(term, category, raw) {
      let termClean = normalizeText(term, true).replace(/\s+/g, "");
      if (!termClean) return;
      if ((category === "latin" || category === "org") && termClean.length < 2) return;
      const key = category + "\u0000" + termClean;
      if (!out.has(key)) out.set(key, { term: termClean, category: category, raw: raw });
    }

    let m;
    const WORK_RE = /《([^《》]{1,30})》/g;
    while ((m = WORK_RE.exec(normCase)) !== null) add(m[1], "work", m[0]);
    const TITLE_RE = /[「『]([^」』]{1,30})[」』]/g;
    while ((m = TITLE_RE.exec(normCase)) !== null) add(m[1], "title", m[0]);
    LATIN_RE.lastIndex = 0;
    while ((m = LATIN_RE.exec(normCase)) !== null) {
      const raw = m[0];
      const low = raw.toLowerCase();
      if (LATIN_STOPWORDS.has(low)) continue;
      add(low, "latin", raw);
    }
    for (const place of PLACE_NAMES) {
      if (norm.indexOf(place) >= 0) add(place, "place", place);
    }
    for (const award of AWARD_NAMES) {
      if (norm.indexOf(award) >= 0) add(award, "award", award);
    }
    ORG_RE.lastIndex = 0;
    while ((m = ORG_RE.exec(norm)) !== null) {
      const raw = m[0];
      const trimmed = trimOrg(raw);
      if (trimmed.length >= 3) add(trimmed, "org", raw);
    }
    return Array.from(out.values());
  }

  /** 同类专名比较：相同/包含视为兼容；机构名共享至少 2 字前缀视为兼容。 */
  function properNounsCompatible(a, b) {
    if (a.category !== b.category) return false;
    const x = a.term, y = b.term;
    if (x === y || x.indexOf(y) >= 0 || y.indexOf(x) >= 0) return true;
    if (a.category === "org") {
      let common = 0;
      for (let i = 0; i < Math.min(x.length, y.length); i++) {
        if (x[i] !== y[i]) break;
        common += 1;
      }
      return common >= 2;
    }
    if (a.category === "award" &&
        ((x === "诺贝尔奖" && y.indexOf("诺贝尔") === 0) ||
         (y === "诺贝尔奖" && x.indexOf("诺贝尔") === 0))) {
      return true;
    }
    return false;
  }

  // ==========================================================================
  // 否定极性（对应 textutil.negation_count）
  // ==========================================================================

  const NEGATION_MASK = ["不仅", "不但", "不少", "不断", "不同", "不久", "不错", "不管", "不论",
    "无论", "非常", "未来", "有意思"];
  const NEGATION_CUES = [
    "不可能", "不属于", "不包括", "不存在", "不是", "不会", "不能", "没有", "并未", "并不",
    "并非", "从未", "尚未", "不再", "无需", "未能", "不在", "不到", "不如",
    "不", "没", "无", "未", "非", "别", "莫", "勿",
  ].sort((a, b) => b.length - a.length);
  const NEGATION_MASK_SORTED = NEGATION_MASK.slice().sort((a, b) => b.length - a.length);

  function replaceAll(str, search, replacement) {
    return str.split(search).join(replacement);
  }

  function negationCount(text) {
    if (!text) return 0;
    let masked = (text || "").normalize("NFKC");
    for (const word of NEGATION_MASK_SORTED) {
      masked = replaceAll(masked, word, "□".repeat(word.length));
    }
    let count = 0;
    for (const cue of NEGATION_CUES) {
      const n = masked.split(cue).length - 1;
      if (n) {
        count += n;
        masked = replaceAll(masked, cue, "□".repeat(cue.length));
      }
    }
    return count;
  }

  // ==========================================================================
  // 检索分词与覆盖率（对应 textutil._token_items_cached / coverage_ratio）
  // ==========================================================================

  const STOP_BIGRAMS = new Set([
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
  ]);
  const STOP_CHARS = "的了是在和与及或也都就而之其为以于对把被让给从到由中上下个这那有会要可能是很更最等并且但";

  function isStopBigram(bg) {
    if (STOP_BIGRAMS.has(bg)) return true;
    for (const ch of bg) {
      if (STOP_CHARS.indexOf(ch) < 0) return false;
    }
    return true;
  }

  const TOKEN_CACHE = new Map();
  const TOKEN_SET_CACHE = new Map();

  /** 返回 {token: weight}；权重固定：数字/日期 2.2，拉丁 1.8，汉字二元组 1.0。 */
  function tokenWeights(text) {
    if (TOKEN_CACHE.has(text)) return TOKEN_CACHE.get(text);
    const weights = {};
    if (text) {
      const normCase = text.normalize("NFKC");
      const norm = normalizeText(text, true);

      function bump(token, w) {
        if (w > (weights[token] || 0.0)) weights[token] = w;
      }

      const dates = extractDates(norm);
      const numbers = extractNumbers(norm);
      for (const d of dates) {
        const key = "#date:" + String(d.year || 0).padStart(4, "0") + "-" +
          String(d.month || 0).padStart(2, "0") + "-" + String(d.day || 0).padStart(2, "0");
        bump(key, 2.2);
      }
      for (const n of numbers) {
        bump("#num:" + n.dimension + ":" + n.unit + ":" + pyFormatG6(n.value), 2.2);
      }
      let mm;
      LATIN_RE.lastIndex = 0;
      while ((mm = LATIN_RE.exec(normCase)) !== null) {
        const low = mm[0].toLowerCase();
        if (LATIN_STOPWORDS.has(low) || low.length < 2) continue;
        bump("#latin:" + low, 1.8);
      }
      // 数字/日期及其单位已由规范化 token 表达，避免再生成"亿元/万元"之类的单位二元组
      const masked = norm.split("");
      for (const fact of dates.concat(numbers)) {
        for (let pos = Math.max(0, fact.start); pos < Math.min(masked.length, fact.end); pos++) {
          masked[pos] = " ";
        }
      }
      const cjkText = masked.join("");
      let run;
      CJK_RUN_RE.lastIndex = 0;
      while ((run = CJK_RUN_RE.exec(cjkText)) !== null) {
        const r = run[0];
        if (r.length === 1) {
          if (STOP_CHARS.indexOf(r) < 0) bump(r, 1.0);
          continue;
        }
        for (let i = 0; i < r.length - 1; i++) {
          const bg = r.slice(i, i + 2);
          if (!isStopBigram(bg)) bump(bg, 1.0);
        }
      }
    }
    if (TOKEN_CACHE.size > 4096) TOKEN_CACHE.clear();
    TOKEN_CACHE.set(text, weights);
    return weights;
  }

  function tokenSet(text) {
    if (TOKEN_SET_CACHE.has(text)) return TOKEN_SET_CACHE.get(text);
    const s = new Set(Object.keys(tokenWeights(text)));
    if (TOKEN_SET_CACHE.size > 8192) TOKEN_SET_CACHE.clear();
    TOKEN_SET_CACHE.set(text, s);
    return s;
  }

  /**
   * 断言权重中有多少比例出现在片段里（0~1）；只衡量词面重合，不等于语义蕴含。
   * 额外规则：去掉空白后的断言原文完整出现在片段中（原文复述/子串）记 1.0。
   */
  function coverageRatio(claimText, snippetText) {
    const normClaim = normalizeForMatch(claimText);
    if (normClaim.length >= 4 && normalizeForMatch(snippetText).indexOf(normClaim) >= 0) {
      return 1.0;
    }
    const cw = tokenWeights(claimText);
    let total = 0.0;
    for (const k in cw) total += cw[k];
    if (total <= 0) return 0.0;
    const sw = tokenSet(snippetText);
    let matched = 0.0;
    for (const token in cw) {
      if (sw.has(token)) matched += cw[token];
    }
    return matched / total;
  }

  // ==========================================================================
  // 断言拆分（对应 splitter.py；纯规则，绝不调用模型、不消耗模型预算）
  // ==========================================================================

  const NON_CLAIM_RE = new RegExp(
    "^(?:你好|您好|嗨|哈喽|hi|hello|谢谢|感谢|多谢|不客气|好的|好|是的|对|对的|当然|" +
    "没问题|明白了|了解|收到|请问|拜托|很高兴为您服务|希望对你有帮助|" +
    "希望这些信息对你有帮助|希望以上内容对你有帮助|希望对你有所帮助|" +
    "以上|总之|欢迎提问|有什么可以帮您|还有什么可以帮你)" +
    "[呀啊哦吧呢嘛！!。.，,\\s~～]*$",
    "i"
  );

  const TRAILING_PUNCT_RE = /[。！!；;，,、 \t\r\n]+$/;

  const PAIRED_CONJUNCTIONS = [
    ["虽然", "但是"], ["虽然", "但"], ["尽管", "但"], ["尽管", "却"],
    ["不但", "而且"], ["不仅", "而且"], ["不仅", "还"], ["既", "又"],
    ["一方面", "另一方面"], ["一方面", "同时"], ["不是", "而是"], ["并非", "而是"],
  ];
  const COORD_CONJUNCTIONS = ["与此同时", "此外", "另外", "而且", "并且", "但是", "然而", "不过"];
  // 规则模式下的"独立谓语"探测词（保守清单，只用于发现疑似复合句，不用于语义理解）
  const CLAUSE_PREDICATES = ["成立于", "位于", "属于", "包括", "达到", "超过", "约为", "共有", "是", "为", "有"];
  const TIME_CLAUSE_RE = /^\d{4}年(?:\d{1,2}月)?(?:\d{1,2}[日号])?$/;
  const CLAUSE_SPLIT_RE = /[，,；;]/;

  function hasMeaningfulChars(text) {
    let count = 0;
    for (const ch of text) {
      if (isAlnumChar(ch)) count += 1;
      if (count >= 2) return true;
    }
    return false;
  }

  /** 返回 [是否疑似拆不干净的复合句, 说明]。纯启发式，宁可多标不确定。 */
  function detectComplexClaim(text) {
    for (const pair of PAIRED_CONJUNCTIONS) {
      if (text.indexOf(pair[0]) >= 0 && text.indexOf(pair[1]) >= 0) {
        return [true, "检测到关联结构「" + pair[0] + "…" + pair[1] + "」，不再拆句，保守标为不确定"];
      }
    }
    const clauses = text.split(CLAUSE_SPLIT_RE).map((c) => c.trim()).filter((c) => c);
    if (clauses.length >= 2) {
      let independent = 0;
      for (const clause of clauses) {
        if (TIME_CLAUSE_RE.test(clause)) continue;
        if (clause.length < 4) continue;
        if (CLAUSE_PREDICATES.some((p) => clause.indexOf(p) >= 0)) independent += 1;
      }
      if (independent >= 2) {
        return [true, "检测到逗号分隔的多个独立断言分句，未强行拆分，保守标为不确定"];
      }
    }
    for (const word of COORD_CONJUNCTIONS) {
      if (text.indexOf(word) >= 0) {
        return [true, "检测到并列/转折连接词「" + word + "」，未强行拆分，保守标为不确定"];
      }
    }
    return [false, ""];
  }

  /** 把 AI 回答拆成断言列表；只做规则切分，模型预算消耗为 0。 */
  function splitClaims(answer) {
    if (!answer || !answer.trim()) return [];
    const claims = [];
    for (const span of sentenceSpans(answer)) {
      const start = span[0];
      const core = span[2].trim();
      if (!core) continue;
      // 纯疑问句不核查
      if (core.replace(/\s+$/, "").endsWith("？") || core.replace(/\s+$/, "").endsWith("?")) continue;
      // 去掉句末标点（保留中间标点与事实内容）
      const trimmed = core.replace(TRAILING_PUNCT_RE, "").trim();
      if (!trimmed) continue;
      if (NON_CLAIM_RE.test(core) || NON_CLAIM_RE.test(trimmed)) continue;
      if (!hasMeaningfulChars(trimmed)) continue;
      const detected = detectComplexClaim(trimmed);
      claims.push({
        text: trimmed,
        start: start,
        end: start + trimmed.length,
        split_uncertain: detected[0],
        split_note: detected[1],
      });
    }
    return claims;
  }

  // ==========================================================================
  // 出处片段检索（对应 retriever.py）
  // ==========================================================================

  function splitLongSpan(text, start, end) {
    if (end - start <= CONFIG.MAX_SNIPPET_CHARS) {
      return [[start, end, text.slice(start, end)]];
    }
    const pieces = clauseSpans(text.slice(start, end));
    const chunks = [];
    let bufS = null, bufE = null;
    for (const piece of pieces) {
      const absS = start + piece[0];
      const absE = start + piece[1];
      if (bufS === null) {
        bufS = absS; bufE = absE;
      } else if (absE - bufS <= CONFIG.MAX_SNIPPET_CHARS) {
        bufE = absE;
      } else {
        chunks.push([bufS, bufE, text.slice(bufS, bufE)]);
        bufS = absS; bufE = absE;
      }
    }
    if (bufS !== null && bufE !== null) chunks.push([bufS, bufE, text.slice(bufS, bufE)]);
    // 单小句仍超长时硬切
    const final = [];
    for (const chunk of chunks) {
      let s = chunk[0];
      const e = chunk[1];
      while (e - s > CONFIG.MAX_SNIPPET_CHARS) {
        final.push([s, s + CONFIG.MAX_SNIPPET_CHARS, text.slice(s, s + CONFIG.MAX_SNIPPET_CHARS)]);
        s += CONFIG.MAX_SNIPPET_CHARS;
      }
      if (e > s) final.push([s, e, text.slice(s, e)]);
    }
    return final;
  }

  /** 把每条出处的正文切成句子级片段（长句再按小句切）。 */
  function buildSnippets(sources) {
    const snippets = [];
    const srcs = sources || [];
    for (let sourceIndex = 0; sourceIndex < srcs.length; sourceIndex++) {
      const content = srcs[sourceIndex].content || "";
      if (!content.trim()) continue;
      for (const span of sentenceSpans(content)) {
        for (const sub of splitLongSpan(content, span[0], span[1])) {
          const piece = sub[2];
          const pieceClean = piece.trim();
          if (!pieceClean) continue;
          // 校准偏移
          const lead = pyLstripLen(piece);
          const trail = pyRstripLen(piece);
          const snS = sub[0] + lead;
          const snE = sub[1] - trail;
          let hasAlnum = false;
          for (const ch of content.slice(snS, snE)) {
            if (isAlnumChar(ch)) { hasAlnum = true; break; }
          }
          if (!hasAlnum) continue;
          snippets.push({
            source_index: sourceIndex,
            source_title: srcs[sourceIndex].title,
            source_url: srcs[sourceIndex].url,
            text: content.slice(snS, snE),
            start: snS,
            end: snE,
            score: 0.0,
          });
        }
      }
    }
    return snippets;
  }

  /**
   * 返回 [达到门槛的 top_k 片段, 最高原始相似度]。
   * 最高相似度即使在门槛之下也会返回，仅用于解释"为什么判无支撑"。
   */
  function retrieve(claimText, snippets, threshold, topK) {
    if (threshold === undefined) threshold = CONFIG.RETRIEVAL_MIN_SIMILARITY;
    if (topK === undefined) topK = CONFIG.TOP_K_SNIPPETS;
    let best = 0.0;
    const scored = [];
    for (const snippet of snippets) {
      const score = coverageRatio(claimText, snippet.text);
      if (score > best) best = score;
      if (score >= threshold && score > 0.0) {
        const copy = Object.assign({}, snippet, { score: pyRound4(score) });
        scored.push(copy);
      }
    }
    scored.sort((a, b) => (b.score - a.score) || (a.source_index - b.source_index) || (a.start - b.start));
    return [scored.slice(0, topK), pyRound4(best)];
  }

  // ==========================================================================
  // 逐句判定（对应 judge.py；插件版只走规则，不注入模型判定函数）
  // ==========================================================================

  function makeResult(claim, index, snippets, label, confidence, reason, method, maxScore) {
    return {
      index: index,
      claim: {
        text: claim.text,
        start: claim.start,
        end: claim.end,
        split_uncertain: claim.split_uncertain,
        split_note: claim.split_note,
      },
      label: label,
      confidence: Math.max(0.0, Math.min(1.0, Number(confidence))),
      reason: reason,
      method: method,
      snippets: snippets.map((s) => ({
        source_index: s.source_index,
        source_title: s.source_title,
        source_url: s.source_url,
        text: s.text,
        start: s.start,
        end: s.end,
        score: s.score,
      })),
      retrieval_max_score: Number(maxScore),
    };
  }

  function pnPresent(claimPn, bundle) {
    if (bundle.normText.indexOf(claimPn.term) >= 0) return true;
    for (const sp of bundle.properNouns) {
      if (properNounsCompatible(claimPn, sp)) return true;
    }
    return false;
  }

  function bundleSnippet(snippet) {
    return {
      snippet: snippet,
      numbers: extractNumbers(snippet.text),
      dates: extractDates(snippet.text),
      properNouns: extractProperNouns(snippet.text),
      normText: normalizeForMatch(snippet.text),
    };
  }

  /**
   * 逐句判定（规则口径，固定）：
   * 无支撑：出处里找不到任何达到相关性门槛的片段（检索层已过滤）。
   * 不确定：找得到相关片段，但规则判不清，或拆句不可靠。
   * 矛盾：相关片段给出与断言冲突的数字/日期/专名/否定极性。
   * 有支撑：相关片段词面高度覆盖，且数字/日期/专名无冲突、无未证实的精确事实。
   */
  function judgeClaim(claim, index, snippets, options) {
    const opts = options || {};
    const retrievalMaxScore = opts.retrievalMaxScore !== undefined ? opts.retrievalMaxScore : 0.0;
    const retrievalThreshold = opts.retrievalThreshold !== undefined
      ? opts.retrievalThreshold : CONFIG.RETRIEVAL_MIN_SIMILARITY;
    const supportThreshold = opts.supportThreshold !== undefined
      ? opts.supportThreshold : CONFIG.SUPPORT_MIN_COVERAGE;
    const relSnippets = snippets || [];

    // 1) 拆句规则认为复合句不可靠：直接不确定
    if (claim.split_uncertain) {
      const note = claim.split_note || "复合句结构无法可靠拆分";
      return makeResult(claim, index, relSnippets, LABEL_UNCERTAIN, 0.3,
        "拆句规则：" + note + "（按保守策略标为不确定，不调用模型）",
        METHOD_SPLIT_UNCERTAIN, retrievalMaxScore);
    }

    // 2) 没有任何达到相关性门槛的片段 -> 无支撑（定义固定）
    if (relSnippets.length === 0) {
      return makeResult(claim, index, [], LABEL_UNSUPPORTED, 0.75,
        "规则：出处中没有达到相关性门槛（" + retrievalThreshold.toFixed(2) + "）的片段" +
        "（最高相似度 " + retrievalMaxScore.toFixed(2) + "），按无支撑处理；" +
        "这只表示所给出处未提供依据，不等于断言为假",
        METHOD_RULE, retrievalMaxScore);
    }

    const bundles = relSnippets.map(bundleSnippet);
    const claimNumbers = extractNumbers(claim.text);
    const claimDates = extractDates(claim.text);
    const claimPns = extractProperNouns(claim.text);

    // 3) 数字精确匹配：不等且同维度同单位（或 万/亿 与带单位可比）-> 矛盾
    for (const cn of claimNumbers) {
      let hasEqual = false;
      for (const b of bundles) {
        for (const sn of b.numbers) {
          if (numbersEqual(cn, sn)) { hasEqual = true; break; }
        }
        if (hasEqual) break;
      }
      if (hasEqual) continue;
      for (const b of bundles) {
        for (const sn of b.numbers) {
          if (numbersCompatible(cn, sn) && !numbersEqual(cn, sn)) {
            return makeResult(claim, index, relSnippets, LABEL_CONTRADICTED, 0.85,
              "规则：数字不一致——断言写「" + cn.raw + "」，" +
              "出处片段写「" + sn.raw + "」（" + b.snippet.source_title + "）",
              METHOD_RULE, retrievalMaxScore);
          }
        }
      }
    }

    // 4) 日期精确匹配：无匹配且共有分量冲突 -> 矛盾；片段更粗只算未证实
    for (const cd of claimDates) {
      const statuses = bundles.map((b) => compareDate(cd, b.dates));
      if (statuses.indexOf("match") >= 0) continue;
      for (let bi = 0; bi < bundles.length; bi++) {
        if (statuses[bi] !== "conflict") continue;
        const b = bundles[bi];
        let conflicting = null;
        for (const sd of b.dates) {
          const shared = [[cd.year, sd.year], [cd.month, sd.month], [cd.day, sd.day]];
          const relevant = shared.filter((p) => p[0] !== null && p[0] !== undefined &&
            p[1] !== null && p[1] !== undefined);
          if (relevant.length && relevant.some((p) => p[0] !== p[1])) { conflicting = sd; break; }
        }
        if (conflicting !== null) {
          return makeResult(claim, index, relSnippets, LABEL_CONTRADICTED, 0.85,
            "规则：日期不一致——断言写「" + cd.raw + "」，" +
            "出处片段写「" + conflicting.raw + "」（" + b.snippet.source_title + "）",
            METHOD_RULE, retrievalMaxScore);
        }
      }
    }

    // 5) 专名：断言专名未在相关片段出现，且片段中有同类不同专名 -> 矛盾
    for (const cp of claimPns) {
      let present = false;
      for (const b of bundles) {
        if (pnPresent(cp, b)) { present = true; break; }
      }
      if (present) continue;
      for (const b of bundles) {
        const sameCategory = b.properNouns.filter((sp) => sp.category === cp.category);
        if (sameCategory.length) {
          const sp = sameCategory[0];
          return makeResult(claim, index, relSnippets, LABEL_CONTRADICTED, 0.75,
            "规则：专名不一致——断言提到「" + cp.raw + "」，" +
            "出处片段为「" + sp.raw + "」（" + b.snippet.source_title + "）",
            METHOD_RULE, retrievalMaxScore);
        }
      }
    }

    // 6) 否定极性：在词面重合最高的小句上比较，极性相反 -> 矛盾
    const claimNeg = negationCount(claim.text);
    let bestClause = null;
    for (const b of bundles) {
      for (const clause of clauseSpans(b.snippet.text)) {
        const cov = coverageRatio(claim.text, clause[2]);
        if (bestClause === null || cov > bestClause.cov) {
          bestClause = { cov: cov, clause: clause[2], neg: negationCount(clause[2]) };
        }
      }
    }
    if (bestClause !== null) {
      const cov = bestClause.cov;
      const clauseNeg = bestClause.neg;
      if (cov >= CONFIG.NEGATION_OVERLAP_MIN && ((claimNeg > 0) !== (clauseNeg > 0))) {
        return makeResult(claim, index, relSnippets, LABEL_CONTRADICTED, 0.65,
          "规则：否定极性冲突——断言" + (claimNeg > 0 ? "含" : "不含") + "否定，" +
          "出处小句「" + bestClause.clause.slice(0, 40) + "」" + (clauseNeg > 0 ? "含" : "不含") + "否定" +
          "（词面覆盖 " + cov.toFixed(2) + "）",
          METHOD_RULE, retrievalMaxScore);
      }
    }

    // 7) 未证实的精确事实（无冲突但也没被片段覆盖）
    const unverified = [];
    for (const cn of claimNumbers) {
      let equal = false;
      for (const b of bundles) {
        for (const sn of b.numbers) {
          if (numbersEqual(cn, sn)) { equal = true; break; }
        }
        if (equal) break;
      }
      if (!equal) unverified.push("数字「" + cn.raw + "」未在相关片段中出现");
    }
    for (const cd of claimDates) {
      let matched = false;
      for (const b of bundles) {
        if (compareDate(cd, b.dates) === "match") { matched = true; break; }
      }
      if (!matched) unverified.push("日期「" + cd.raw + "」未在相关片段中完整出现");
    }
    for (const cp of claimPns) {
      let present = false;
      for (const b of bundles) {
        if (pnPresent(cp, b)) { present = true; break; }
      }
      if (!present) unverified.push("专名「" + cp.raw + "」未在相关片段中出现");
    }

    // 8) 词面覆盖足够高且无未证实精确事实 -> 有支撑
    let bestCov = 0.0;
    for (const b of bundles) {
      const cov = coverageRatio(claim.text, b.snippet.text);
      if (cov > bestCov) bestCov = cov;
    }
    if (unverified.length === 0 && bestCov >= supportThreshold) {
      const span = Math.max(1.0 - supportThreshold, 1e-6);
      const confidence = Math.min(0.95, 0.70 + 0.25 * (bestCov - supportThreshold) / span);
      return makeResult(claim, index, relSnippets, LABEL_SUPPORTED, pyRound3(confidence),
        "规则：词面覆盖 " + bestCov.toFixed(2) + " ≥ 有支撑阈值 " + supportThreshold.toFixed(2) + "，" +
        "数字/日期/专名/否定均未发现冲突（词面重合不等于语义蕴含，保留不确定性）",
        METHOD_RULE, retrievalMaxScore);
    }

    const gapDesc = unverified.length
      ? unverified.join("；")
      : "词面覆盖 " + bestCov.toFixed(2) + " 低于有支撑阈值 " + supportThreshold.toFixed(2);

    // 9) 模糊句：插件版无模型判定函数，保守标不确定
    return makeResult(claim, index, relSnippets, LABEL_UNCERTAIN, 0.35,
      "规则模式未能确认（" + gapDesc + "），按保守策略标为不确定",
      METHOD_RULE, retrievalMaxScore);
  }

  // ==========================================================================
  // 整体评分（对应 scorer.py；固定公式，不调参黑箱）
  // ==========================================================================

  function scoreResults(results) {
    const counts = {};
    for (const label of ALL_LABELS) counts[label] = 0;
    for (const r of results) {
      if (counts[r.label] !== undefined) counts[r.label] += 1;
    }
    if (results.length === 0) {
      return {
        score: 0.0,
        average_weight: 0.0,
        label_counts: counts,
        note: "无可核查断言，不评分（按保守约定记 0.0 分）",
      };
    }
    let total = 0.0;
    for (const r of results) total += (LABEL_WEIGHTS[r.label] !== undefined ? LABEL_WEIGHTS[r.label] : 0.0);
    const avg = total / results.length;
    const raw = Math.max(0.0, avg) * 100.0;
    const score = pyRound1(raw);
    return {
      score: Object.is(score, -0) ? 0.0 : score,
      average_weight: pyRound4(avg),
      label_counts: counts,
      note: "",
    };
  }

  function scoreFromLabels(labels) {
    if (!labels || labels.length === 0) return 0.0;
    let total = 0.0;
    for (const label of labels) total += (LABEL_WEIGHTS[label] !== undefined ? LABEL_WEIGHTS[label] : 0.0);
    return pyRound1(Math.max(0.0, total / labels.length) * 100.0);
  }

  // ==========================================================================
  // 核查编排（对应 pipeline.verify 的规则模式路径；接口与 SDK verify() 对齐）
  // ==========================================================================

  /** 出处归一：str -> {title:"", content, url:""}；dict -> {title, content, url}。 */
  function coerceSources(sources) {
    if (sources === null || sources === undefined) {
      throw new TypeError("sources 必须是列表（可为空列表），不能是 null/undefined");
    }
    if (typeof sources === "string" || !Array.isArray(sources)) {
      throw new TypeError("sources 必须是列表（每项为 string / {title,content,url}）");
    }
    const out = [];
    for (const item of sources) {
      if (typeof item === "string") {
        if (!item.trim()) throw new Error("字符串出处内容不能为空");
        out.push({ title: "", content: item, url: "" });
      } else if (item && typeof item === "object" && !Array.isArray(item)) {
        const content = String(item.content !== undefined && item.content !== null ? item.content : "");
        if (!content.trim()) throw new Error('结构化出处必须提供非空的 "content" 字段');
        out.push({
          title: String(item.title !== undefined && item.title !== null ? item.title : ""),
          content: content,
          url: String(item.url !== undefined && item.url !== null ? item.url : ""),
        });
      } else {
        throw new TypeError("sources 元素必须是 string / {title,content,url}，实际收到 " + typeof item);
      }
    }
    return out;
  }

  /**
   * 执行一次完整核查（规则模式）。
   *
   * 参数与 Python SDK 门面对齐：
   *   verify(answer, sources[, options])
   *   sources 每项为 string 或 {"title","content","url"}；
   *   options: { retrievalThreshold, supportThreshold, topK }（默认取 CONFIG，不改别动）。
   *
   * 返回与 Python VerifyReport.to_dict() 同构的对象（mode 恒为 "rule"，
   * model_calls/blocked_calls 恒为 0，ledger 恒为空——插件版不发任何网络请求）。
   */
  function verify(answer, sources, options) {
    const opts = options || {};
    const answerText = answer || "";
    const normalizedSources = coerceSources(sources);
    const retrievalThreshold = opts.retrievalThreshold !== undefined
      ? opts.retrievalThreshold : CONFIG.RETRIEVAL_MIN_SIMILARITY;
    const supportThreshold = opts.supportThreshold !== undefined
      ? opts.supportThreshold : CONFIG.SUPPORT_MIN_COVERAGE;
    const topK = opts.topK !== undefined ? opts.topK : CONFIG.TOP_K_SNIPPETS;

    const snippets = buildSnippets(normalizedSources);
    const claims = splitClaims(answerText);
    const results = [];
    for (let index = 0; index < claims.length; index++) {
      const claim = claims[index];
      const retrieved = retrieve(claim.text, snippets, retrievalThreshold, topK);
      results.push(judgeClaim(claim, index, retrieved[0], {
        retrievalMaxScore: retrieved[1],
        retrievalThreshold: retrievalThreshold,
        supportThreshold: supportThreshold,
      }));
    }

    const summary = scoreResults(results);
    const notes = [SCORE_FORMULA_NOTE];
    if (summary.note) notes.push(summary.note);
    notes.push("模型已被显式关闭（仅规则模式），未发起任何网络请求");

    return {
      answer: answerText,
      sources: normalizedSources,
      results: results.map((r) => ({
        index: r.index,
        claim: r.claim,
        label: r.label,
        confidence: pyRound3(r.confidence),
        reason: r.reason,
        method: r.method,
        snippets: r.snippets,
        retrieval_max_score: pyRound4(r.retrieval_max_score),
      })),
      score: summary.score,
      average_weight: summary.average_weight,
      label_counts: summary.label_counts,
      mode: MODE_RULE,
      mode_display: MODE_DISPLAY[MODE_RULE],
      degrade_reason: "",
      ledger: [],
      model_calls: 0,
      blocked_calls: 0,
      budget_limit: CONFIG.BUDGET_LIMIT,
      notes: notes,
    };
  }

  // ==========================================================================
  // 导出（Node: module.exports；浏览器: 全局 AIVerifier）
  // ==========================================================================

  const API = {
    CONFIG: CONFIG,
    LABELS: {
      SUPPORTED: LABEL_SUPPORTED,
      UNSUPPORTED: LABEL_UNSUPPORTED,
      CONTRADICTED: LABEL_CONTRADICTED,
      UNCERTAIN: LABEL_UNCERTAIN,
      ALL: ALL_LABELS,
      WEIGHTS: LABEL_WEIGHTS,
    },
    METHODS: { RULE: METHOD_RULE, SPLIT_UNCERTAIN: METHOD_SPLIT_UNCERTAIN },
    // 顶层主接口（与 Python SDK verify 对齐）
    verify: verify,
    scoreFromLabels: scoreFromLabels,
    // 分层函数（对账与单元测试用）
    normalizeText: normalizeText,
    normalizeForMatch: normalizeForMatch,
    sentenceSpans: sentenceSpans,
    clauseSpans: clauseSpans,
    splitClaims: splitClaims,
    detectComplexClaim: detectComplexClaim,
    buildSnippets: buildSnippets,
    retrieve: retrieve,
    judgeClaim: judgeClaim,
    scoreResults: scoreResults,
    coerceSources: coerceSources,
    extractNumbers: extractNumbers,
    extractDates: extractDates,
    extractProperNouns: extractProperNouns,
    negationCount: negationCount,
    coverageRatio: coverageRatio,
    numbersCompatible: numbersCompatible,
    numbersEqual: numbersEqual,
    compareDate: compareDate,
    properNounsCompatible: properNounsCompatible,
    tokenWeights: tokenWeights,
    _pyFormatG6: pyFormatG6,
    _pyRound: pyRound,
  };

  /* eslint-disable no-undef */
  if (typeof module !== "undefined" && module.exports) {
    module.exports = API;
  }
  if (typeof globalThis !== "undefined") {
    globalThis.AIVerifier = API;
  }
  /* eslint-enable no-undef */
})(this);
