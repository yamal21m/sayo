#!/usr/bin/env python3
"""터치 타깃 44px 감사 — 로컬 서버의 index.html 을 390x844 / 1280x800 으로 열어
모든 인터랙티브 요소의 실측 크기를 모으고 44px 미만을 추린다."""
import json
import os
import subprocess
import time
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8771

JS = """() => {
  const sel = 'button, a[href], input:not([type=hidden]), select, textarea, [role=button], [tabindex="0"]';
  const out = [];
  document.querySelectorAll(sel).forEach(el => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    const visible = r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && Number(cs.opacity) > 0.05;
    if (!visible) return;
    out.push({
      tag: el.tagName.toLowerCase(),
      id: el.id || '',
      cls: (el.className || '').toString().slice(0, 58),
      text: (el.innerText || el.getAttribute('aria-label') || el.value || '').trim().slice(0, 34),
      w: Math.round(r.width), h: Math.round(r.height)
    });
  });
  return out;
}"""

srv = subprocess.Popen(["python3", "-m", "http.server", str(PORT)], cwd=ROOT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1.5)
report = {}
try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        for label, vp in (("mobile390", {"width": 390, "height": 844}), ("desktop1280", {"width": 1280, "height": 800})):
            ctx = b.new_context(viewport=vp)
            pg = ctx.new_page()
            # 방문자 카운터 호출은 감사 중 +1 되지 않도록 막는다(RPC 자체는 curl 로 검증)
            pg.route("**/rpc/record_visit", lambda route: route.abort())
            pg.goto(f"http://localhost:{PORT}/", wait_until="load", timeout=30000)
            pg.wait_for_timeout(2500)
            # 탭 전환하며 숨은 패널도 재기 위해 커뮤니티 탭까지 연다
            try:
                pg.click("#btab-community", timeout=2000)
                pg.wait_for_timeout(1200)
            except Exception:
                pass
            items = pg.evaluate(JS)
            small = [i for i in items if i["h"] < 44 or i["w"] < 44]
            report[label] = {"total": len(items), "small": small}
            ctx.close()
        b.close()
finally:
    srv.terminate()

print(json.dumps(report, ensure_ascii=False, indent=1))
