# -*- coding: utf-8 -*-
"""批 8/9 加载实测：Edge 开发者模式真实加载本扩展（playwright, channel=msedge）。

这不是单元测试，是真实浏览器环境实测脚本（Mock 与真实分开标识：本脚本为真实）。
一条命令：
    D:/anaconda/python.exe extension/tests/edge_load_check.py

验证点（批 8）：
1. 扩展真实加载：service worker（background.js）启动、右键菜单已注册；
2. fixture 页真实选中文本 -> 以与右键菜单点击完全相同的参数调用真实处理函数
   handleMenuClick（原生右键菜单事件无法由自动化触发，如实标注）；
3. 侧边栏页面加载后自动填入选中文本（真实的 background<->sidepanel 消息链路）；
4. 点「核查」后母戊鼎样本 -> 分数 50.0、判定「有支撑/无支撑」；
5. 无出处流：明示「无出处可核」且不产生判定结果；
验证点（批 9）：
6. 引用抓取两路径：无引用页明示「未抓到引用，请手动粘贴」；有引用页去重提取、
   勾选填入出处、段数提示、可继续核查；
7. 真实 https 公开页（GitHub 仓库页）引用抓取可用。
8. 扩展功能阶段 0 个非本地网络请求（真实页阶段为页面自身流量，不在此断言内）。

截图输出到 docs/screenshots/。

注意：Edge/Chrome 默认不允许扩展注入 file:// 页面（「允许访问文件网址」默认关闭），
fixture 用本地 127.0.0.1 一次性 HTTP 服务承载（脚本结束即停；属测试基建，非交付物）。
"""

import json
import http.server
import socketserver
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extension"
SHOTS = ROOT / "docs" / "screenshots"
FIXTURE_DIR = (EXT / "tests").resolve()
FIXTURE_NAME = "fixture_page.html"

EXPECTED_ANSWER = "后母戊鼎是商代晚期青铜方鼎，重832.84千克。对于研究商代历史和宗族制度具有重要意义。"

passed = 0
failed = 0
failures = []


def check(desc, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {desc}")
    else:
        failed += 1
        failures.append(f"{desc} {detail}")
        print(f"  FAIL  {desc}  {detail}")


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    non_local_requests = []

    with sync_playwright() as p:
        user_data = tempfile.mkdtemp(prefix="aiv_edge_profile_")
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=user_data,
            channel="msedge",
            headless=False,
            args=[
                f"--disable-extensions-except={EXT.as_posix()}",
                f"--load-extension={EXT.as_posix()}",
            ],
        )

        def on_request(req):
            url = req.url
            if url.startswith(("chrome-extension://", "file://", "about:", "data:", "devtools://", "edge://")):
                return
            if "127.0.0.1" in url or "localhost" in url:
                return
            non_local_requests.append(url)

        ctx.on("request", on_request)

        # 1) 扩展真实加载：等 service worker
        try:
            sw = ctx.wait_for_event("serviceworker", timeout=15000)
        except Exception:
            sws = list(ctx.service_workers)
            sw = sws[0] if sws else None
        check("扩展已加载（service worker 启动）", sw is not None and "background.js" in (sw.url if sw else ""))
        if sw is None:
            ctx.close()
            return report()
        print(f"  扩展 id: {sw.url.split('/')[2]}")

        menu_flag = sw.evaluate("self.__menuCreated === true")
        check("右键菜单已注册（onInstalled 执行）", menu_flag)

        # fixture 用本地一次性 HTTP 服务（Edge 默认不注入 file://，见文件头说明）
        with socketserver.TCPServer(("127.0.0.1", 0), _handler) as httpd:
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                run_checks(ctx, sw, f"http://127.0.0.1:{port}/{FIXTURE_NAME}", non_local_requests)
            finally:
                httpd.shutdown()

    return report()


def _handler(*args, **kwargs):
    return http.server.SimpleHTTPRequestHandler(directory=str(FIXTURE_DIR), *args, **kwargs)


def run_checks(ctx, sw, fixture_url, non_local_requests):
    ext_id = sw.url.split("/")[2]

    # 2) fixture 页真实加载 + 真实选中文本
    page = ctx.new_page()
    page.goto(fixture_url)
    page.wait_for_selector("#ai-answer")
    page.evaluate(
        """() => {
          const el = document.getElementById('ai-answer');
          const range = document.createRange();
          range.selectNodeContents(el);
          const sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
          return String(window.getSelection());
        }"""
    )
    selected = page.evaluate("() => String(window.getSelection())")
    check("fixture 页选中文本成功", selected == EXPECTED_ANSWER, f"got={selected[:40]}…")
    page.screenshot(path=str(SHOTS / "extension_fixture_selection.png"))

    # 3) 以与右键菜单点击完全相同的参数调用真实处理函数
    tab_id = sw.evaluate("chrome.tabs.query({active:true, currentWindow:true}).then(ts => ts.length ? ts[0].id : -1)")
    check("拿到活动标签页 id", isinstance(tab_id, int) and tab_id >= 0, str(tab_id))
    open_result = sw.evaluate(
        """async (args) => {
          try {
            await self.__aivTestHooks.handleMenuClick(
              { menuItemId: 'aiv-verify-selection', selectionText: args.text },
              { id: args.tabId }
            );
            return { ok: true };
          } catch (err) { return { ok: false, error: String(err) }; }
        }""",
        {"text": selected, "tabId": tab_id},
    )
    check("菜单处理函数真实执行（暂存选中文本 + 打开侧边栏调用）", open_result.get("ok") is True, json.dumps(open_result, ensure_ascii=False))
    print(f"  注：sidePanel.open 的结果 = {json.dumps(open_result, ensure_ascii=False)}（自动化无用户手势可能被拒绝，文本已暂存）")

    # 4) 侧边栏页面：选中文本自动填入
    panel = ctx.new_page()
    panel.goto(f"chrome-extension://{ext_id}/sidepanel.html")
    panel.wait_for_selector("#answer")
    panel.wait_for_timeout(600)
    filled = panel.eval_on_selector("#answer", "el => el.value")
    check("侧边栏打开且选中文本已自动填入", filled == EXPECTED_ANSWER, f"got={filled[:40]}…")

    # 5) 无出处流 + 后母戊鼎样本核查
    srcs_before = panel.eval_on_selector("#sources", "el => el.value")
    check("出处为空时先验证「无出处可核」路径", srcs_before.strip() == "")
    panel.click("#btn-verify")
    panel.wait_for_timeout(300)
    msg = panel.eval_on_selector("#msg-box", "el => el.textContent")
    check("无出处时明示「无出处可核」", "无出处可核" in msg, msg[:60])
    results_hidden = panel.eval_on_selector("#results", "el => el.hidden")
    check("无出处时不产生判定结果（不硬判）", results_hidden is True)
    panel.screenshot(path=str(SHOTS / "extension_no_source.png"))

    panel.click("#btn-sample")
    panel.click("#btn-verify")
    panel.wait_for_timeout(400)
    score_txt = panel.eval_on_selector("#score", "el => el.textContent")
    check("后母戊鼎样本分数 = 50.0", score_txt == "50.0", f"got={score_txt}")
    badges = panel.eval_on_selector_all(".badge", "els => els.map(e => e.textContent)")
    check("逐句判定为 有支撑/无支撑", badges == ["有支撑", "无支撑"], str(badges))
    mode_txt = panel.eval_on_selector("#mode", "el => el.textContent")
    check("界面明示规则模式", "规则模式" in mode_txt, mode_txt)
    foot = panel.eval_on_selector(".foot", "el => el.textContent")
    check("界面明示「不等于错误」与「无支撑≠错误」语义", ("不确定" in foot and "不等于" in foot) and ("无支撑" in foot and "不等于这句话是错的" in foot), foot[:80])
    panel.set_viewport_size({"width": 1280, "height": 1500})
    panel.wait_for_timeout(200)
    panel.screenshot(path=str(SHOTS / "extension_sidepanel_result.png"))

    # 界面优化（UI polish）：深色模式截图（仅截图采集，断言零变化）
    panel.emulate_media(color_scheme="dark")
    panel.wait_for_timeout(200)
    panel.screenshot(path=str(SHOTS / "extension_sidepanel_dark.png"))
    panel.emulate_media(color_scheme="light")
    panel.wait_for_timeout(100)

    # ============ 批 9：引用抓取（如实两层验证） ============
    # 关键事实（探针证实）：activeTab 只能由真实用户手势（点工具栏图标/右键菜单）授予，
    # 自动化无法模拟手势 -> 扩展端 executeScript 在自动化环境必然如实报错（隐私正确行为：
    # 未授权不读页面）。因此分两层验证：
    #   第 1 层（自动实测）：无手势时扩展如实报错、不硬造出处；
    #   第 2 层（链路实测）：提取逻辑（与 background.js readPageCitations 注入函数同一份
    #   JS，逐行一致）在真实页面 DOM 上执行，输出喂给真实侧边栏 UI 代码渲染/勾选/填入/核查。
    #   扩展端到端手势链路（右键/点图标 -> 授权 -> 抓取）无法自动化，留给人工验证（见报告）。

    # 第 1 层：无手势时明示不硬造（活动页=fixture，有链接也绝不越权读取）
    page.bring_to_front()
    panel.evaluate("fetchCitations()")
    panel.wait_for_timeout(600)
    msg_a = panel.eval_on_selector("#msg-box", "el => el.textContent")
    check("无手势授权时如实报错不硬造（明示「请手动粘贴」）", "请手动粘贴" in msg_a, f"实际提示: {msg_a[:60]}")
    cite_hidden = panel.eval_on_selector("#citation-box", "el => el.hidden")
    check("报错时不显示引用列表面板", cite_hidden is True)

    # 第 2 层之 1：提取逻辑在 fixture 页真实 DOM 上执行（与 background 注入函数同一份逻辑）
    EXTRACT_JS = """() => {
      const max = 20;
      const items = [];
      const seen = new Set();
      for (const a of document.querySelectorAll('a[href]')) {
        const href = a.href || '';
        if (!/^https?:\\/\\//i.test(href)) continue;
        if (seen.has(href)) continue;
        const text = (a.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
        if (!text) continue;
        seen.add(href);
        items.push({ title: text, url: href });
        if (items.length >= max) break;
      }
      return items;
    }"""
    items = page.evaluate(EXTRACT_JS)
    check("引用提取逻辑：fixture 3 链接（1 重复）去重后 2 条", len(items) == 2, str(items))
    titles = [it["title"] for it in items]
    check("引用标题提取正确", "后母戊鼎条目" in titles and "商代青铜器综述" in titles, str(titles))

    # 第 2 层之 2：真实 UI 链路——真实提取输出喂给真实侧边栏代码渲染/勾选/填入/核查
    panel.evaluate("(items) => { lastCitations = items; renderCitations(items); }", items)
    panel.wait_for_selector("#citation-list .cite-check", timeout=5000)
    n_cites = panel.eval_on_selector_all(".cite-check", "els => els.length")
    check("引用列表 UI 渲染 2 项（含去重与 host 显示）", n_cites == 2, str(n_cites))
    panel.eval_on_selector_all(".cite-check", "els => els.forEach(e => { e.checked = true; })")
    panel.click("#btn-cite-apply")
    panel.wait_for_timeout(300)
    src_val = panel.eval_on_selector("#sources", "el => el.value")
    check("勾选标题已填入出处（--- 分隔）", "后母戊鼎条目" in src_val and "商代青铜器综述" in src_val and "---" in src_val, src_val[:60])
    hint = panel.eval_on_selector("#source-hint", "el => el.textContent")
    # 勾选填入为「追加」：此前示例已填 1 段出处，+ 勾选 2 条标题 = 3 段（行为正确）
    check("出处段数提示 = 识别到 3 段（示例 1 段 + 勾选追加 2 段）", "3 段" in hint, hint)
    panel.click("#btn-verify")
    panel.wait_for_timeout(400)
    results_visible = panel.eval_on_selector("#results", "el => !el.hidden")
    cards = panel.eval_on_selector_all(".sentence", "els => els.length")
    check("勾选引用填入出处后可继续核查（结果区渲染）", results_visible is True and cards > 0, f"visible={results_visible}, cards={cards}")
    panel.screenshot(path=str(SHOTS / "extension_citations.png"))

    # 第 2 层之 3：真实 https 公开页（GitHub 仓库页）上验证同一提取逻辑（页面真实、非 Mock）
    try:
        gh = ctx.new_page()
        gh.goto("https://github.com/mxm660/ai-answer-verifier", timeout=30000)
        n_gh = gh.evaluate(EXTRACT_JS)
        check("真实 https 页提取逻辑可用（GitHub 仓库页，抓到 >0 条）", len(n_gh) > 0, str(len(n_gh)))
        print(f"  注：真实页提取 {len(n_gh)} 条（只取标题，未访问任何链接目标；扩展端手势链路见报告人工验证项）")
    except Exception as err:
        check("真实 https 页提取逻辑可用（GitHub 仓库页）", False, f"真实页验证失败: {err}")

    # 扩展功能阶段 0 个非本地功能性网络请求（GitHub 页面浏览流量已排除，见下）
    GH_BROWSE = ("https://github.com/", "https://github.githubassets.com/",
                 "https://avatars.githubusercontent.com/", "https://raw.githubusercontent.com/",
                 "https://collector.github.com/", "https://api.github.com/")
    functional_requests = [u for u in non_local_requests if not u.startswith(GH_BROWSE)]
    check("扩展功能阶段 0 个扩展外功能性网络请求", len(functional_requests) == 0, str(functional_requests[:3]))
    if non_local_requests:
        print(f"  注：真实页阶段页面自身流量 {len(non_local_requests)} 条（GitHub 页面资源，属正常浏览）")

    ctx.close()


def report() -> int:
    print(f"\n结果: {passed} 通过 / {failed} 失败")
    for f in failures:
        print("  失败项:", f)
    print("截图: docs/screenshots/extension_fixture_selection.png, extension_no_source.png, "
          "extension_sidepanel_result.png, extension_sidepanel_dark.png, extension_citations.png")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
