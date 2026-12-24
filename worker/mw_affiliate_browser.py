# -*- coding: utf-8 -*-
"""mw_affiliate_browser.py — 제휴 링크 발급용 브라우저(알리익스프레스 포털 링크 변환기) (2026-12-24 AL-2).

집 서버 소싱 크롬 프로필(LAB_SOURCING_PROFILE_DIR, 기본 D:\\LabStudio\\chrome-sourcing-profile)의
알리 로그인 세션으로 portals.aliexpress.com 링크 변환기를 열어
원본 상품 URL → https://s.click.aliexpress.com/e/… 단축 링크를 만든다.

정책 가드(2026-12-22 모아·마크 합의)
  · 쿠팡(coupang.com)은 2026-12-04 AI·자동화 접근 금지 정책 때문에 이 브라우저로 열지 않는다(FORBIDDEN_HOSTS).
    페이지 이동 전·후 모두 호스트를 검사하고, 라우트 핸들러에서도 쿠팡 호스트는 끊는다.
  · 알리만 연다. 하루 상한·호출 간격은 호출부(mw_affiliate_link)가 강제한다.
  · 로그인 벽·캡차가 뜨면 그 자리에서 멈추고 needs_login/captcha 를 돌려준다(우회 시도 없음).

CLI
  python worker/mw_affiliate_browser.py --job <json 파일>   → 한 줄 JSON 출력
      {"tool": "aliexpress_link", "params": {"url": "https://ko.aliexpress.com/item/….html", "tracking_id": "default"}}
  python worker/mw_affiliate_browser.py --check-profile     → 프로필·포털 로그인 상태 1회 확인

DOM 셀렉터 안내: 포털은 개편이 잦아 특정 id/class 에 기대지 않는다. 보이는 입력칸 중 URL·링크 안내가 붙은 것,
보이는 버튼 중 생성/변환 계열 문구가 붙은 것을 고르고, 클릭 뒤 페이지 전체 텍스트·입력값에서
s.click.aliexpress.com/e/… 정규식으로 찾는다. 첫 실측에서 셀렉터를 조정할 여지를 남긴다.
결과 판별(v1.3 · 뮤즈 TASK-123): 입력칸에 원본 URL이 실제로 들어갔는지 확인한 뒤, 클릭 전에 이미 있던
s.click 링크는 제외하고 **클릭 뒤 새로 나타난 링크가 정확히 1개일 때만** 이번 상품 결과로 인정한다
(0개 → no_result · 2개 이상 → ambiguous_result). 캡차가 있으면 check_profile 도 logged_in=False.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

PROFILE_DIR = os.environ.get("LAB_SOURCING_PROFILE_DIR") or r"D:\LabStudio\chrome-sourcing-profile"
PORTALS_URL = (os.environ.get("ALIEXPRESS_PORTALS_LINK_URL")
               or "https://portals.aliexpress.com/affiportals/web/portals.htm").strip()
FORBIDDEN_HOSTS = ("coupang.com", "paypal.com")
ALLOWED_HOST_SUFFIXES = ("aliexpress.com", "aliexpress.us")
TOTAL_DEADLINE_S = 90
RESULT_WAIT_S = 25
S_CLICK_RE = re.compile(r"https?://s\.click\.aliexpress\.com/e/[A-Za-z0-9_\-]+")

_FILL_JS = """(url) => {
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && !el.disabled && !el.readOnly; };
  const cands = Array.from(document.querySelectorAll('textarea, input[type=text], input[type=url], input:not([type])')).filter(visible);
  const score = (el) => { const t = ((el.placeholder||'') + ' ' + (el.name||'') + ' ' + (el.id||'') + ' ' + (el.getAttribute('aria-label')||'')).toLowerCase();
    let s = 0; if (t.indexOf('url') >= 0 || t.indexOf('link') >= 0 || t.indexOf('링크') >= 0 || t.indexOf('주소') >= 0 || t.indexOf('http') >= 0) s += 2;
    if (el.tagName === 'TEXTAREA') s += 1; return s; };
  cands.sort((a, b) => score(b) - score(a));
  const el = cands[0]; if (!el) return false;
  el.focus(); el.value = url;
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
}"""

_SELECT_JS = """(trackingId) => {
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const low = String(trackingId || '').toLowerCase();
  for (const sel of Array.from(document.querySelectorAll('select')).filter(visible)) {
    const opt = Array.from(sel.options).find(o => (o.value || '').toLowerCase() === low
                  || (o.textContent || '').trim().toLowerCase() === low);
    if (opt) { sel.value = opt.value; sel.dispatchEvent(new Event('change', { bubbles: true })); return true; }
  }
  return false;
}"""

_CLICK_JS = """() => {
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && !el.disabled; };
  const re = /(get\\s*link|convert|generate|create|생성|변환|만들기)/i;
  const els = Array.from(document.querySelectorAll('button, a, [role=button], input[type=submit], input[type=button]')).filter(visible);
  const hit = els.find(e => re.test(((e.innerText || e.value || '') + ' ' + (e.getAttribute('aria-label') || '')).trim()));
  if (!hit) return false;
  hit.click(); return true;
}"""

_READ_JS = """() => {
  const vals = Array.from(document.querySelectorAll('input, textarea')).map(e => e.value || '').join('\\n');
  const text = document.body ? document.body.innerText : '';
  return vals + '\\n' + text;
}"""

_PW_JS = """() => Array.from(document.querySelectorAll('input[type=password]')).some(e => {
  const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
  return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; })"""

_INPUT_VALUES_JS = """() => Array.from(document.querySelectorAll('input, textarea')).map(e => e.value || '').join('\\n')"""


def _read_blob(page):
    """페이지 전체 입력값 + 본문 텍스트 — 결과 링크 추출용."""
    try:
        return page.evaluate(_READ_JS) or ""
    except Exception:  # noqa: BLE001
        return ""


def _host(url):
    try:
        return (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def _forbidden(host):
    return any(host == bad or host.endswith("." + bad) for bad in FORBIDDEN_HOSTS)


def check_source_url(url):
    """변환 대상 가드 — 알리 상품 URL만. 쿠팡 등 금지 도메인은 절대 열지 않는다."""
    try:
        u = urllib.parse.urlsplit(str(url or "").strip())
    except Exception:  # noqa: BLE001
        return "bad_url"
    if u.scheme.lower() not in ("http", "https") or not u.hostname:
        return "bad_url"
    host = u.hostname.lower()
    if _forbidden(host):
        return "forbidden_domain"
    if not any(host == sfx or host.endswith("." + sfx) for sfx in ALLOWED_HOST_SUFFIXES):
        return "unsupported_domain"
    return None


def check_page_url(url):
    """브라우저가 연 페이지 URL 가드 — 알리/포털만 허용."""
    host = _host(url)
    if _forbidden(host):
        return "forbidden_domain"
    if host == "portals.aliexpress.com" or any(host.endswith("." + sfx) for sfx in ALLOWED_HOST_SUFFIXES):
        return None
    return "unexpected_domain"


def _has_login_wall(page):
    try:
        final_url = (page.url or "").lower()
    except Exception:  # noqa: BLE001
        final_url = ""
    if "/login" in final_url or "signin" in final_url or "login.aliexpress" in final_url:
        return True
    try:
        if page.evaluate(_PW_JS):
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        body = (page.inner_text("body") or "")[:3000].lower()
    except Exception:  # noqa: BLE001
        body = ""
    return ("sign in" in body and "password" in body) or "로그인이 필요" in body
