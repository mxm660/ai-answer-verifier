# -*- coding: utf-8 -*-
"""批 9 三站实测：豆包 / Kimi / ChatGPT 网页版可达性与登录墙如实记录。

这不是核查功能测试：本账号没有这三站账号，**不登录**（如实标注「未登录未测」，
不冒充实测）。本脚本只做：
1. 打开站点（正常浏览器访问），记录最终 URL、页面标题；
2. 检测登录墙线索：密码输入框是否存在、聊天输入框是否存在、「登录」文案是否存在；
3. 截图存档（docs/screenshots/site_*.png）。

结论用法：聊天功能需登录的站点如实写「未登录未测」；插件的保底路径
（选中文本核查）不依赖站点结构，登录后可用性留待有人账号时再测。
运行：
    D:/anaconda/python.exe extension/tests/site_login_wall_check.py
"""

import json
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "docs" / "screenshots"

SITES = [
    {"name": "doubao", "label": "豆包", "url": "https://www.doubao.com/chat/"},
    {"name": "kimi", "label": "Kimi", "url": "https://kimi.moonshot.cn/"},
    {"name": "chatgpt", "label": "ChatGPT", "url": "https://chatgpt.com/"},
]


def probe(p, site) -> dict:
    ctx = p.chromium.launch_persistent_context(
        user_data_dir=tempfile.mkdtemp(prefix=f"aiv_site_{site['name']}_"),
        channel="msedge",
        headless=False,
        viewport={"width": 1280, "height": 900},
    )
    rec = {"site": site["label"], "requested_url": site["url"], "notes": []}
    try:
        page = ctx.new_page()
        page.goto(site["url"], timeout=45000, wait_until="domcontentloaded")
        page.wait_for_timeout(8000)  # 等跳转/渲染稳定（不登录、不输入任何内容）
        rec["final_url"] = page.url
        rec["title"] = page.title()
        rec["has_password_input"] = page.locator("input[type=password]").count() > 0
        rec["has_textarea"] = page.locator("textarea").count() > 0
        rec["login_keyword_seen"] = False
        for kw in ("登录", "登陆", "Sign in", "Log in", "获取验证码", "扫码"):
            if page.locator(f"text={kw}").first.is_visible():
                rec["login_keyword_seen"] = True
                rec["login_keyword"] = kw
                break
        rec["reachable"] = True
        page.screenshot(path=str(SHOTS / f"site_{site['name']}.png"))
    except Exception as err:
        rec["reachable"] = False
        rec["error"] = str(err)[:200]
    finally:
        ctx.close()
    return rec


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    results = []
    with sync_playwright() as p:
        for site in SITES:
            print(f"探测 {site['label']} {site['url']} …")
            rec = probe(p, site)
            results.append(rec)
            print(json.dumps(rec, ensure_ascii=False, indent=1))
    out = ROOT / "docs" / "site_login_wall_check.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n记录已写入: {out}")
    print("如实口径：以上仅可达性/登录墙记录，未登录、未测选中核查与引用抓取。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
