/**
 * AI 回答核查器 · 侧边栏逻辑（批 8）。
 *
 * 职责：填入选中文本 -> 解析出处（--- 分隔）-> 调用本插件引擎（engine.js，纯本地）
 * -> 渲染逐句四色判定 + 理由 + 总分。界面不做任何判定逻辑（与页面层边界一致）。
 *
 * 无出处时明示「无出处可核」，不做判定（不硬判）。
 * 不发起任何网络请求；不使用 fetch/XHR/WebSocket。
 */

"use strict";

const $ = (id) => document.getElementById(id);

// 标签键即引擎输出的中文标签（与 Python VerifyReport.to_dict() 一致）
const LABEL_TEXT = {
  "有支撑": "有支撑",
  "不确定": "不确定",
  "无支撑": "无支撑",
  "矛盾": "矛盾",
};
const LABEL_CLASS = {
  "有支撑": "supported",
  "不确定": "uncertain",
  "无支撑": "unsupported",
  "矛盾": "contradicted",
};
const COUNT_ORDER = ["有支撑", "不确定", "无支撑", "矛盾"];

/** 示例：与 samples/real_world_cases.json 的后母戊鼎样本一致（供快速试用）。 */
const SAMPLE = {
  answer:
    "后母戊鼎是商代晚期青铜方鼎，重832.84千克。对于研究商代历史和宗族制度具有重要意义。",
  sources: [
    "后母戊鼎是商代晚期青铜方鼎，高133厘米，重832.84千克，是目前已知中国古代最重的青铜器。鼎腹内壁铸有铭文“后母戊”，为商王母亲的庙号。",
  ].join("\n---\n"),
};

function showMessage(text, warn) {
  const box = $("msg-box");
  box.textContent = text;
  box.classList.toggle("warn", Boolean(warn));
  box.hidden = false;
}

function hideMessage() {
  $("msg-box").hidden = true;
}

/** 出处解析：按「单独一行 ---」分隔，去空段；与 CLI/页面的多段口径一致。 */
function parseSources(raw) {
  if (!raw) return [];
  const parts = raw
    .split(/^\s*-{3,}\s*$/m)
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
  return parts;
}

function renderCounts(counts) {
  $("counts").innerHTML = COUNT_ORDER.map(
    (k) =>
      `<span class="chip c-${LABEL_CLASS[k]}">${k} ${counts[k] ?? 0}</span>`
  ).join("");
}

function renderSentence(index, r) {
  const cls = LABEL_CLASS[r.label] || "unsupported";
  const label = LABEL_TEXT[r.label] || r.label;
  const conf =
    typeof r.confidence === "number" ? r.confidence.toFixed(2) : r.confidence;
  const best = r.snippets && r.snippets[0];
  // 命中片段（一级，带底色块）与判定理由（二级，纯文本）层级分明
  const evidence = best
    ? `<div class="evidence"><span class="evidence-tag">命中片段</span>${escapeHtml(
        best.text
      )} <span class="evidence-sim">（相似度 ${Number(best.score).toFixed(4)}）</span></div>`
    : "";
  const reason = `<div class="reason">${escapeHtml(r.reason)}</div>`;
  return `<div class="sentence s-${cls}">
    <div class="sentence-head">
      <span class="sentence-no">第 ${index} 句</span>
      <span class="badge b-${cls}">${label}</span>
      <span class="confidence">置信 ${conf}</span>
    </div>
    <div class="sentence-text">${escapeHtml(r.claim.text)}</div>
    ${evidence}${reason}
  </div>`;
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* ---- 分数环（纯呈现层）：环形进度 + 分数段配色 ----
 * 分数段：≥80 good(绿) / 50–79 mid(琥珀) / 20–49 low(灰) / <20 bad(红)。
 * 只影响颜色与进度弧，不参与任何判定。 */
const RING_CIRCUMFERENCE = 2 * Math.PI * 31; // r=31，与 sidepanel.html 中 circle 一致

function scoreBand(score) {
  if (score >= 80) return "good";
  if (score >= 50) return "mid";
  if (score >= 20) return "low";
  return "bad";
}

function updateScoreRing(score) {
  const ring = $("score-ring");
  const fill = $("ring-fill");
  if (!ring || !fill) return;
  const clamped = Math.max(0, Math.min(100, score));
  const band = scoreBand(clamped);
  ring.dataset.band = band;
  // 渐变描边：颜色随分数段走（SVG linearGradient，见 sidepanel.html defs）
  fill.setAttribute("stroke", `url(#ring-grad-${band})`);
  fill.setAttribute(
    "stroke-dashoffset",
    (RING_CIRCUMFERENCE * (1 - clamped / 100)).toFixed(2)
  );
}

function resetScoreRing() {
  const ring = $("score-ring");
  const fill = $("ring-fill");
  if (!ring || !fill) return;
  ring.dataset.band = "";
  fill.setAttribute("stroke", "url(#ring-grad-low)");
  fill.setAttribute("stroke-dashoffset", RING_CIRCUMFERENCE.toFixed(2));
}

function renderReport(report) {
  hideMessage();
  const res = $("results");
  res.hidden = false;
  const scoreNum = Number(report.score);
  $("score").textContent = scoreNum.toFixed(1);
  updateScoreRing(scoreNum);
  $("mode").textContent = "规则模式（0 次网络请求）";
  renderCounts(report.label_counts);
  $("sentences").innerHTML = report.results
    .map((r, i) => renderSentence(i + 1, r))
    .join("");
}

function clearResults() {
  $("results").hidden = true;
  $("sentences").innerHTML = "";
  $("counts").innerHTML = "";
  $("score").textContent = "–";
  resetScoreRing();
}

function doVerify() {
  hideMessage();
  const answer = $("answer").value.trim();
  if (!answer) {
    clearResults();
    showMessage("没有可核查的文本：请先填入待核查内容。");
    return;
  }
  const sources = parseSources($("sources").value);
  $("source-hint").textContent = sources.length
    ? `识别到 ${sources.length} 段出处`
    : "";

  if (sources.length === 0) {
    // 无出处：明示，不硬判（不做任何判定调用）
    clearResults();
    showMessage(
      "无出处可核：没有给出任何出处资料，本次不做判定。请粘贴出处（多段用单独一行 --- 分隔）后再点「核查」。",
      true
    );
    return;
  }

  try {
    const report = window.AIVerifier.verify(answer, sources);
    renderReport(report);
  } catch (err) {
    clearResults();
    showMessage("核查失败：" + String(err && err.message ? err.message : err), true);
  }
}

async function readSelection() {
  try {
    const res = await chrome.runtime.sendMessage({ type: "aiv-read-selection" });
    if (res && res.ok && res.text) {
      $("answer").value = res.text;
      showMessage("已读取当前页面选中文本（可编辑）。");
    } else {
      showMessage(res && res.error ? res.error : "未读到选中文本", true);
    }
  } catch (err) {
    showMessage("读取失败：" + String(err), true);
  }
}

/* ---- 抓取本页引用 ---- */

/** 暂存最近一次抓取到的引用列表（供「填入出处」用）。 */
let lastCitations = [];

async function fetchCitations() {
  hideMessage();
  try {
    const res = await chrome.runtime.sendMessage({ type: "aiv-read-citations" });
    if (!res || !res.ok) {
      showMessage(res && res.error ? res.error : "未抓到引用，请手动粘贴", true);
      return;
    }
    const items = Array.isArray(res.items) ? res.items : [];
    if (items.length === 0) {
      // 抓不到：明示，不硬造出处
      showMessage("未抓到引用，请手动粘贴", true);
      $("citation-box").hidden = true;
      return;
    }
    lastCitations = items;
    renderCitations(items);
    showMessage(
      `已抓到 ${items.length} 条本页引用链接（只取标题，正文请手动粘贴）。勾选后点「把勾选标题填入出处」。`
    );
  } catch (err) {
    showMessage("抓取失败：" + String(err), true);
  }
}

function renderCitations(items) {
  const host = (u) => {
    try {
      return new URL(u).hostname;
    } catch (e) {
      return "";
    }
  };
  $("cite-count").textContent = `共 ${items.length} 条，已去重`;
  $("citation-list").innerHTML = items
    .map(
      (it, i) => `<li>
        <input type="checkbox" class="cite-check" id="cite-${i}">
        <span><span class="cite-title">${escapeHtml(it.title)}</span>
        <span class="cite-host"> — ${escapeHtml(host(it.url))}</span></span>
      </li>`
    )
    .join("");
  $("citation-box").hidden = false;
}

function applyCitations() {
  const picked = [];
  document.querySelectorAll(".cite-check").forEach((cb, i) => {
    if (cb.checked && lastCitations[i]) picked.push(lastCitations[i].title);
  });
  if (picked.length === 0) {
    showMessage("还没有勾选任何引用，或先手动粘贴出处。", true);
    return;
  }
  // 标题清单作为出处段落（多段用单独一行 --- 分隔，与多段出处口径一致）
  const existing = $("sources").value.trim();
  const block = picked.join("\n---\n");
  $("sources").value = existing ? existing + "\n---\n" + block : block;
  $("source-hint").textContent = `识别到 ${parseSources($("sources").value).length} 段出处`;
  hideMessage();
  showMessage(`已把 ${picked.length} 条勾选标题填入出处（标题清单，正文请自行粘贴补充）。`);
}

function fillSample() {
  $("answer").value = SAMPLE.answer;
  $("sources").value = SAMPLE.sources;
  hideMessage();
  $("source-hint").textContent = "识别到 1 段出处";
}

$("btn-verify").addEventListener("click", doVerify);
$("btn-clear").addEventListener("click", () => {
  $("answer").value = "";
  $("sources").value = "";
  $("source-hint").textContent = "";
  lastCitations = [];
  $("citation-box").hidden = true;
  clearResults();
  hideMessage();
});
$("btn-sample").addEventListener("click", fillSample);
$("btn-read-selection").addEventListener("click", readSelection);
$("btn-citations").addEventListener("click", fetchCitations);
$("btn-cite-apply").addEventListener("click", applyCitations);
$("btn-cite-close").addEventListener("click", () => {
  $("citation-box").hidden = true;
});

// 加载时：取走后台暂存的选中文本（右键菜单流程自动填入；取不到就留空，正常手贴）
(async () => {
  try {
    const res = await chrome.runtime.sendMessage({
      type: "aiv-get-pending-selection",
    });
    if (res && res.ok && res.text) {
      $("answer").value = res.text;
      $("answer").focus();
    }
  } catch (err) {
    // 后台不可达（如直接以普通标签页打开时）不影响手动使用
  }
})();
