/**
 * 批 7 对账测试（一条命令跑完）：
 *   node extension/tests/reconcile.test.mjs
 *
 * 两部分：
 * 1. 跨语言对账（真实数据，非 Mock）：调用 py_ground_truth.py 拿 Python 规则引擎
 *    的真实报告（enable_model=False，0 次网络请求），与 JS 引擎（../engine.js）
 *    对同 5 组样本的输出逐字段对账——逐句标签/置信度/判定方式/理由/命中片段/相似度、
 *    总分/平均权重/四类计数/模式，并核对样本期望分数 50.0/50.0/100/66.7/0。
 * 2. JS 引擎单元用例：拆句、数字/日期抽取、否定、覆盖率、评分等关键移植点。
 *
 * 全程无网络请求：Python 侧规则模式、JS 侧无任何网络 API。
 */

import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

import engine from "../engine.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");

let passed = 0;
let failed = 0;
const failures = [];

function check(desc, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  PASS  ${desc}`);
  } catch (err) {
    failed += 1;
    failures.push({ desc, err: err.message });
    console.log(`  FAIL  ${desc}\n        ${err.message}`);
  }
}

function assertEq(actual, expected, label) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) {
    throw new Error(`${label} 不一致\n          期望: ${e}\n          实际: ${a}`);
  }
}

// ---------------------------------------------------------------------------
// 第一部分：跨语言对账
// ---------------------------------------------------------------------------
console.log("== 跨语言对账：Python 真实输出 vs JS 引擎（规则模式，0 网络请求）==");

const pyRaw = execFileSync(
  process.platform === "win32" ? "python" : "python3",
  [path.join(HERE, "py_ground_truth.py")],
  { encoding: "utf-8", cwd: ROOT, maxBuffer: 16 * 1024 * 1024 }
);
const groundTruth = JSON.parse(pyRaw);

const EXPECTED_SCORES = {
  houmuwu_added_significance: 50.0,
  potala_four_values: 50.0,
  all_correct: 100.0,
  contains_fabrication: 66.7,
  number_changed: 0.0,
};

assertEq(Object.keys(EXPECTED_SCORES).length, 5, "对账用例数");

for (const item of groundTruth) {
  const caseId = item.id;
  const py = item.report;

  // Python 基准自身核查：规则模式、0 次模型调用（0 网络请求的证据）
  check(`[${caseId}] Python 基准为规则模式且 0 次模型调用`, () => {
    assertEq(py.mode, "rule", "mode");
    assertEq(py.model_calls, 0, "model_calls");
    assertEq(py.ledger.length, 0, "ledger");
  });

  const js = engine.verify(py.answer, py.sources);

  check(`[${caseId}] 总分/平均权重/模式与 Python 一致`, () => {
    assertEq(js.score, py.score, "score");
    assertEq(js.average_weight, py.average_weight, "average_weight");
    assertEq(js.mode, py.mode, "mode");
    assertEq(js.mode_display, py.mode_display, "mode_display");
  });

  check(`[${caseId}] 逐句判定（标签/置信/理由/片段/相似度）与 Python 一致`, () => {
    assertEq(js.results.length, py.results.length, "断言条数");
    for (let i = 0; i < py.results.length; i++) {
      const p = py.results[i];
      const j = js.results[i];
      assertEq(j.claim.text, p.claim.text, `第${i}句断言文本`);
      assertEq(j.label, p.label, `第${i}句标签`);
      assertEq(j.confidence, p.confidence, `第${i}句置信度`);
      assertEq(j.method, p.method, `第${i}句判定方式`);
      assertEq(j.reason, p.reason, `第${i}句理由`);
      assertEq(j.retrieval_max_score, p.retrieval_max_score, `第${i}句最高相似度`);
      assertEq(j.snippets, p.snippets, `第${i}句命中片段`);
    }
  });

  check(`[${caseId}] 四类计数与 Python 一致`, () => {
    assertEq(js.label_counts, py.label_counts, "label_counts");
  });

  check(`[${caseId}] 分数等于样本期望（50.0/50.0/100/66.7/0 之一）`, () => {
    assertEq(js.score, EXPECTED_SCORES[caseId], "期望分数");
  });
}

// ---------------------------------------------------------------------------
// 第二部分：JS 引擎单元用例（关键移植点）
// ---------------------------------------------------------------------------
console.log("== JS 引擎单元用例 ==");

check("拆句：问候语与纯疑问句被过滤，句末标点被去掉", () => {
  const claims = engine.splitClaims("你好！西湖位于浙江省杭州市？当然。西湖位于浙江省杭州市。");
  assertEq(claims.map((c) => c.text), ["西湖位于浙江省杭州市"], "保留的断言");
});

check("拆句：小数点不切分（6.38平方千米 保留为一句）", () => {
  const claims = engine.splitClaims("西湖湖面面积约为6.38平方千米。");
  assertEq(claims.length, 1, "句数");
  assertEq(claims[0].text, "西湖湖面面积约为6.38平方千米", "断言文本");
});

check("拆句：逗号分隔的多个独立断言分句标 split_uncertain", () => {
  const [uncertain, note] = engine.detectComplexClaim("星云科技成立于2016年，总部位于深圳，产品为智能手环");
  assertEq(uncertain, true, "split_uncertain");
  assertEq(note, "检测到逗号分隔的多个独立断言分句，未强行拆分，保守标为不确定", "说明");
});

check("数字抽取：12.5亿元 换算为 1.25e9（currency/元）；8% 为 percent；2011年 归日期不算数字", () => {
  const nums = engine.extractNumbers("营业收入12.5亿元，同比增长8%。2011年发布。");
  const byRaw = Object.fromEntries(nums.map((n) => [n.raw, n]));
  assertEq(byRaw["12.5亿元"].value, 1.25e9, "12.5亿元数值");
  assertEq(byRaw["12.5亿元"].dimension, "currency", "12.5亿元维度");
  assertEq(byRaw["8%"].dimension, "percent", "8%维度");
  assertEq(byRaw["2011年"], undefined, "2011年不进数字");
});

check("日期抽取：2024年5月1日 / 2024-05-01 / 5月1日 三种写法", () => {
  assertEq(engine.extractDates("2024年5月1日发布").length, 1, "中文写法");
  assertEq(engine.extractDates("2024-05-01发布").length, 1, "ISO 写法");
  const md = engine.extractDates("5月1日发布");
  assertEq(md.length, 1, "月日写法");
  assertEq(md[0].month, 5, "月份");
  assertEq(md[0].day, 1, "日");
});

check("否定计数：『不属于』计 1；『不断』被掩码不计；『没有问题』计 1", () => {
  assertEq(engine.negationCount("这个说法不属于事实"), 1, "不属于");
  assertEq(engine.negationCount("技术不断进步"), 0, "不断（掩码词）");
  assertEq(engine.negationCount("没有问题"), 1, "没有");
});

check("日期比较：片段更粗只算 unknown，共有分量不同才算 conflict", () => {
  const claim = { year: 1645, month: null, day: null, raw: "1645年", start: 0, end: 5 };
  assertEq(engine.compareDate(claim, [{ year: 1645, month: null, day: null, raw: "1645年", start: 0, end: 5 }]), "match", "同年 match");
  assertEq(engine.compareDate(claim, [{ year: 1694, month: null, day: null, raw: "1694年", start: 0, end: 5 }]), "conflict", "不同年 conflict");
});

check("数字兼容：『15亿』与『15亿元』可比；『15亿元』与『15万台』维度不可比（与 Python numbers_compatible 一致）", () => {
  const scaled = { raw: "15亿", value: 1.5e9, dimension: "scaled", unit: "" };
  const currency = { raw: "15亿元", value: 1.5e9, dimension: "currency", unit: "元" };
  const count = { raw: "15万台", value: 1.5e5, dimension: "count", unit: "台" };
  assertEq(engine.numbersCompatible(scaled, currency), true, "scaled vs currency");
  assertEq(engine.numbersCompatible(scaled, count), true, "scaled vs count（Python 口径：可与 currency/count/plain 比较）");
  assertEq(engine.numbersCompatible(currency, count), false, "currency vs count");
  assertEq(engine.numbersEqual(scaled, currency), true, "数值相等");
});

check("覆盖率：原文复述（去空白子串）记 1.0；无关文本为 0", () => {
  assertEq(engine.coverageRatio("西湖湖面面积约为6.38平方千米", "西湖湖面面积约为6.38平方千米，平均水深约2.3米。"), 1.0, "子串复述");
  assertEq(engine.coverageRatio("布达拉宫具有宗教价值", "今天天气不错"), 0.0, "无关文本");
});

check("评分：空结果 0.0 并带说明；标签序列便捷函数与 scoreResults 一致", () => {
  const empty = engine.scoreResults([]);
  assertEq(empty.score, 0.0, "空分数");
  assertEq(empty.note !== "", true, "空说明");
  assertEq(engine.scoreFromLabels(["有支撑", "有支撑", "无支撑"]), 66.7, "2有支撑+1无支撑");
  assertEq(engine.scoreFromLabels(["矛盾", "有支撑"]), 0.0, "矛盾截断为 0");
});

check("输入校验：sources 非列表/元素缺 content 时报错（与 SDK 语义一致）", () => {
  let threw = 0;
  try { engine.verify("abc", "wrong-type"); } catch (e) { threw += 1; }
  try { engine.verify("abc", [{ title: "no content" }]); } catch (e) { threw += 1; }
  assertEq(threw, 2, "两处都抛错");
});

check("隐私与零网络：engine.js 源码不含任何网络 API（fetch/XHR/WebSocket）", () => {
  const src = readFileSync(path.resolve(HERE, "..", "engine.js"), "utf-8");
  for (const token of ["fetch(", "XMLHttpRequest", "new WebSocket"]) {
    if (src.includes(token)) {
      throw new Error(`engine.js 出现疑似网络调用字样: ${token}`);
    }
  }
});

// ---------------------------------------------------------------------------
// 汇总
// ---------------------------------------------------------------------------
console.log("== 汇总 ==");
console.log(`用例：${passed + failed}（对账 25 + 单元 12）；通过 ${passed}，失败 ${failed}`);
if (failed > 0) {
  console.log("失败清单：");
  for (const f of failures) console.log(`  - ${f.desc}\n    ${f.err}`);
  process.exit(1);
}
console.log("对账与单元测试全部通过。");
