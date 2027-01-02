/**
 * AI 回答核查器 · 后台 service worker（批 8）。
 *
 * 职责（只做两件事，不做任何判定）：
 * 1. 右键菜单「用核查器检查选中文本」：把选中文本暂存，并请求打开侧边栏；
 * 2. 响应侧边栏的三类消息：取走暂存的选中文本 / 到当前标签页重新读取选中文本 /
 *    只读提取当前页引用链接（去重限量，不抓正文）。
 *
 * 判定逻辑全部在 sidepanel（经 engine.js），本文件不含任何核查逻辑。
 * 无网络请求：本文件不使用 fetch/XHR/WebSocket。
 *
 * 权限用途（与 manifest.json 对应，见 docs/BATCH8_REPORT.md）：
 * - sidePanel：打开侧边栏；
 * - contextMenus：注册右键菜单项；
 * - activeTab：用户通过右键菜单/工具栏图标调用扩展时，临时获得当前标签页的
 *   读取许可（读取选中文本用），不申请任何常驻站点权限；
 * - scripting：配合 activeTab 在当前标签页执行「读取选中文本」这一小段代码。
 */

"use strict";

/** 暂存待核查的选中文本（service worker 内存变量；侧边栏打开后立即取走并清空）。 */
let pendingSelection = "";

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: "aiv-verify-selection",
    title: "用核查器检查选中文本",
    // 仅在选中了文本时出现该菜单项
    contexts: ["selection"],
  });
  // 点工具栏图标 = 打开侧边栏（无需 popup）
  chrome.sidePanel
    .setPanelBehavior({ openPanelOnActionClick: true })
    .catch((err) => console.warn("setPanelBehavior 失败:", String(err)));
  // 加载实测用标志（实测脚本读取，无功能作用）
  self.__menuCreated = true;
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  handleMenuClick(info, tab);
});

/**
 * 右键菜单点击处理（也是自动化实测的入口，见 __aivTestHooks）。
 * 流程：暂存选中文本 -> 请求打开侧边栏 -> 侧边栏加载后取走文本填入。
 */
async function handleMenuClick(info, tab) {
  if (!info || info.menuItemId !== "aiv-verify-selection") return;
  pendingSelection = String(info.selectionText || "").trim();
  if (!tab || typeof tab.id !== "number") {
    console.warn("右键菜单缺少标签页信息，无法打开侧边栏");
    return;
  }
  try {
    await chrome.sidePanel.open({ tabId: tab.id });
  } catch (err) {
    // 某些自动化环境无「用户手势」上下文会拒绝打开；真实浏览器中由右键点击触发，正常。
    // 文本已暂存，用户手动点工具栏图标打开侧边栏仍能取到。
    console.warn("sidePanel.open 失败（可手动点工具栏图标打开）:", String(err));
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg.type !== "string") return;

  if (msg.type === "aiv-get-pending-selection") {
    // 侧边栏加载时取走暂存文本（取走即清空，避免旧文本串场）
    sendResponse({ ok: true, text: pendingSelection });
    pendingSelection = "";
    return;
  }

  if (msg.type === "aiv-read-selection") {
    // 侧边栏「读取当前页面选中文本」按钮：到当前活动标签页现场读取
    readActiveSelection()
      .then((res) => sendResponse(res))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true; // 异步 sendResponse
  }

  if (msg.type === "aiv-read-citations") {
    // 侧边栏「抓取本页引用」按钮：只读提取当前活动标签页的引用链接（不点击、不抓正文）
    readPageCitations()
      .then((res) => sendResponse(res))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true; // 异步 sendResponse
  }
});

/**
 * 用 chrome.scripting 在当前活动标签页读取选中文本（只读，不改页面）。
 * 受 activeTab 限制：仅在用户调用扩展（右键菜单/工具栏图标）后的当前标签页可用；
 * 浏览器内置页（chrome:// 等）不可注入，如实返回错误不硬造。
 */
async function readActiveSelection() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || typeof tab.id !== "number") {
    return { ok: false, error: "找不到当前标签页" };
  }
  let results;
  try {
    results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => (window.getSelection ? String(window.getSelection()) : ""),
    });
  } catch (err) {
    return {
      ok: false,
      error: "无法读取该页面（浏览器内置页或受限页面不可读取），请手动复制粘贴",
    };
  }
  const text =
    results && results[0] ? String(results[0].result || "").trim() : "";
  if (!text) {
    return { ok: false, error: "当前页面没有选中文本" };
  }
  pendingSelection = text;
  return { ok: true, text };
}

/** 引用提取上限（防止超长列表；去重按 URL）。 */
const MAX_CITATIONS = 20;

/**
 * 只读提取当前活动标签页的引用链接：仅读取 DOM 里的 <a href="http(s)://…">，
 * 取链接文本作标题；不点击、不加载链接目标页面（正文仍由用户手动粘贴）。
 * 去重按 URL，限量 MAX_CITATIONS 条；受 activeTab 限制，受限页如实报错。
 */
async function readPageCitations() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || typeof tab.id !== "number") {
    return { ok: false, error: "找不到当前标签页" };
  }
  let results;
  try {
    results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (max) => {
        const items = [];
        const seen = new Set();
        for (const a of document.querySelectorAll("a[href]")) {
          const href = a.href || "";
          if (!/^https?:\/\//i.test(href)) continue;
          if (seen.has(href)) continue;
          const text = (a.textContent || "").trim().replace(/\s+/g, " ").slice(0, 80);
          if (!text) continue;
          seen.add(href);
          items.push({ title: text, url: href });
          if (items.length >= max) break;
        }
        return items;
      },
      args: [MAX_CITATIONS],
    });
  } catch (err) {
    return {
      ok: false,
      error: "无法读取该页面（浏览器内置页或受限页面不可读取），请手动粘贴出处",
    };
  }
  const items = results && results[0] && Array.isArray(results[0].result)
    ? results[0].result
    : [];
  return { ok: true, items };
}

// 测试辅助（仅扩展自身上下文可访问；外部页面无法调用，见 docs/BATCH8_REPORT.md）：
// 自动化实测无法触发浏览器原生右键菜单事件，用与真实点击完全相同的参数
// 执行同一个处理函数，验证真实代码路径。
self.__aivTestHooks = { handleMenuClick };
