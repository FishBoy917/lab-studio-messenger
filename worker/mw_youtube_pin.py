# -*- coding: utf-8 -*-
"""mw_youtube_pin.py — 홍보팀 고정댓글 게시 직후 YouTube Studio(웹) '고정(Pin)' 자동 1클릭 (2026-12-25 NY-A)

배경: YouTube Data API 에는 댓글 고정(pin) 기능이 없다(commentThreads.insert 만 지원 — mw_youtube_oauth 주석).
  지금까지는 홍보팀이 최상위 댓글을 단 뒤 사람(브라우저)이 영상 댓글의 ⋮ → '고정'을 직접 한 번 눌렀다(쉼표의자리 등).
  2026-12-25 대표님: "홍보마케팅팀이 자동으로 고정댓글로 사용하는거죠 / 매번 그래야 하나요?"
  → 눈깜빡 신규 업로드도 같은 1클릭을 서버가 자동으로 하도록 최소 모듈로 붙인다.

원칙(안전):
  · 자동 고정은 **눈깜빡(nyunkkambbak) 전용**이다 — 다른 5채널은 이 모듈을 부르지 않는다
    (mw_upload.post_due_pinned_comments 가 ch=='nyunkkambbak' 일 때만 호출).
  · 실패해도 댓글 게시는 그대로 유지된다 — 결과를 meta.pin_status='manual_required' 로 남기고
    기존 수동 안내(Studio 1클릭)로 폴백한다.
  · 서버 크롬 프로필(LAB_YT_STUDIO_PROFILE_DIR, 기본 D:\\LabStudio\\chrome-yt-studio-profile)에
    lighthouse.brother@gmail.com(눈깜빡 채널 소유) 로그인이 1회 되어 있어야 한다. 로그인 안 됨 → needs_login.
  · 실제 클릭 대상: https://www.youtube.com/watch?v=<video_id>&lc=<comment_id> 로 열린 우리 댓글 스레드 →
    ⋮(더 보기) → 'Pin' 메뉴 → 확인 'Pin'. 이미 고정('Pinned by')이면 멱등 ok.

CLI 확인: python worker/mw_youtube_pin.py --check   (프로필 존재·로그인 여부만 확인 · 클릭 없음)
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

from mw_core import log

def _default_profile_dir() -> str:
    """서버 크롬 프로필 기본 경로 — env LAB_YT_STUDIO_PROFILE_DIR 우선.
    2026-12-25 NY v1.1(마크 1차 보완): Windows 면 기존 D:/LabStudio 경로, 그 밖(Linux·macOS)이면 홈 아래 .config 경로."""
    env = str(os.environ.get("LAB_YT_STUDIO_PROFILE_DIR") or "").strip()
    if env:
        return env
    if os.name == "nt":
        return r"D:\LabStudio\chrome-yt-studio-profile"
    return str(Path.home() / ".config" / "lab-studio" / "chrome-yt-studio-profile")


PROFILE_DIR = _default_profile_dir()
AUTO_PIN_CHANNELS = ("nyunkkambbak",)     # 자동 고정 대상 — 눈깜빡만(대표님 2026-12-25: 눈깜빡에서 되는지 먼저 확인)
PIN_TIMEOUT_S = int(os.environ.get("LAB_YT_PIN_TIMEOUT_S", "120") or 120)

# 영상 댓글 UI 문구(영어 UI 기준 — locale=en-US 로 연다)
_PINNED_MARKS = ("Pinned by", "고정함")
_PIN_MENU_LABELS = ("Pin", "고정")
_PIN_CONFIRM_LABELS = ("Pin", "고정")
# 2026-12-26 PIN: 이모지·기호를 뺀 댓글 비교용 단어 정규식(영문·한글·숫자만)
_MATCH_WORD_RE = re.compile(r"[0-9A-Za-z\uac00-\ud7a3\u3131-\u318e]+")


def _headless() -> bool:
    return (os.environ.get("LAB_YT_PIN_HEADLESS") or "1").strip().lower() not in ("0", "false", "no")


def _profile_ready() -> bool:
    return os.path.isdir(PROFILE_DIR)


def _can_auto_pin(channel: str) -> bool:
    """자동 고정 대상 채널인가 — 눈깜빡만."""
    return str(channel or "").strip() in AUTO_PIN_CHANNELS


def _launch(p):
    return p.chromium.launch_persistent_context(
        user_data_dir=PROFILE_DIR,
        channel="chrome",
        headless=_headless(),
        locale="en-US",
        viewport={"width": 1280, "height": 900},
    )


def _flat_match_key(text: str) -> str:
    """댓글 비교용 문자열 — 이모지·기호를 빼고 영문·한글·숫자만 남겨 소문자 · 공백 1칸으로 잇는다.
    2026-12-26 PIN: 유튜브는 이모지(👀·📌)를 이미지로 그려 innerText 에서 빠지므로
    고정댓글 원문(text_head)과 페이지 본문을 같은 규칙으로 정리해야 부분문자열이 맞는다."""
    return " ".join(_MATCH_WORD_RE.findall(str(text or ""))).lower()


def _comment_match_key(text_head: str, limit: int = 60) -> str:
    """text_head(고정댓글 원문) → _flat_match_key 와 같은 규칙의 비교 키. 첫 유의미 줄(6자 이상) 우선."""
    text = str(text_head or "")
    for line in text.splitlines():
        key = _flat_match_key(line)[:limit].strip()
        if len(key) >= 6:
            return key
    return _flat_match_key(text)[:limit].strip()


def _thread_locator(page, comment_id: str, text_head: str = ""):
    """우리 최상위 댓글 thread 요소 — comment_id 앵커 우선, 없으면 본문 앞부분(text_head) 포함 요소."""
    loc = page.locator("ytd-comment-thread-renderer")
    if comment_id:
        anchor = loc.locator(f"#comment-{comment_id}")
        try:
            if anchor.count() > 0:
                return anchor.first.locator("xpath=ancestor::ytd-comment-thread-renderer[1]").first
        except Exception:  # noqa: BLE001
            pass
        try:
            by_id = page.locator(f"ytd-comment-thread-renderer:has(#comment-{comment_id})")
            if by_id.count() > 0:
                return by_id.first
        except Exception:  # noqa: BLE001
            pass
    key = _comment_match_key(text_head)     # 2026-12-26 PIN: 이모지 제거·소문자 정규화 키(6자 이상일 때만)
    if len(key) >= 6:
        try:
            hit = loc.filter(has_text=key)
            if hit.count() > 0:
                return hit.first
        except Exception:  # noqa: BLE001
            pass
        try:   # 페이지 innerText 에서도 이모지가 빠져 있으므로 같은 규칙으로 정리한 본문에서 부분문자열 비교
            for i in range(min(loc.count(), 60)):
                thread = loc.nth(i)
                try:
                    if key in _flat_match_key(thread.inner_text(timeout=3000)):
                        return thread
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass
    return None


def _is_pinned(thread) -> bool:
    try:
        body = thread.inner_text(timeout=5000)
    except Exception:  # noqa: BLE001
        return False
    return any(mark in body for mark in _PINNED_MARKS)


def _click_first(page, selectors, timeout_ms: int = 6000) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click(timeout=timeout_ms)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def pin_comment_in_studio(channel: str, video_id: str, comment_id: str = "", text_head: str = "") -> dict:
    """YouTube Studio(웹)에서 우리 최상위 댓글을 상단 고정한다 — 결과 dict.

    반환: {"ok": True, "method": "studio_pin"|"already_pinned", "url": ...}
          {"ok": False, "reason": "not_target_channel"|"profile_missing"|"needs_login"|"comment_not_found"|
                                   "pin_menu_not_found"|"pin_confirm_not_found"|"pin_not_confirmed"|...}
    실패는 예외를 던지지 않는다(댓글 게시는 이미 성공 — 수동 폴백).
    """
    ch = str(channel or "").strip()
    vid = str(video_id or "").strip()
    cid = str(comment_id or "").strip()
    if not _can_auto_pin(ch):
        return {"ok": False, "reason": "not_target_channel"}
    if not vid:
        return {"ok": False, "reason": "no_video_id"}
    if not _profile_ready():
        return {"ok": False, "reason": "profile_missing", "profile_dir": PROFILE_DIR}
    deadline = time.monotonic() + max(30, PIN_TIMEOUT_S)
    try:
        from playwright.sync_api import sync_playwright
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": "playwright_unavailable: " + type(error).__name__}
    url = f"https://www.youtube.com/watch?v={vid}" + (f"&lc={cid}" if cid else "")
    try:
        with sync_playwright() as p:
            ctx = _launch(p)
            try:
                page = ctx.new_page()
                page.goto(url, timeout=60000, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                try:
                    page.locator("h1, ytd-watch-metadata").first.wait_for(timeout=15000)   # 2026-12-26 PIN: Locator.wait 없음 → wait_for
                except Exception:  # noqa: BLE001
                    pass
                if "accounts.google.com" in (page.url or "") or "Sign in" in (page.title() or ""):
                    return {"ok": False, "reason": "needs_login"}
                for _ in range(4):      # 댓글 목록 불러오기 — 아래로 내리며 지연 로딩을 깨운다
                    try:
                        page.mouse.wheel(0, 2200)
                    except Exception:  # noqa: BLE001
                        pass
                    page.wait_for_timeout(1500)
                    if _thread_locator(page, cid, text_head) is not None:
                        break
                    if time.monotonic() > deadline:
                        break
                try:
                    page.evaluate("document.querySelector('#comments')?.scrollIntoView()")
                except Exception:  # noqa: BLE001
                    pass
                page.wait_for_timeout(1500)
                thread = _thread_locator(page, cid, text_head)
                if thread is None:
                    return {"ok": False, "reason": "comment_not_found"}
                try:
                    thread.scroll_into_view_if_needed(timeout=5000)
                except Exception:  # noqa: BLE001
                    pass
                page.wait_for_timeout(800)
                if _is_pinned(thread):
                    return {"ok": True, "method": "already_pinned", "url": url}
                # ⋮ 더 보기(댓글 동작 메뉴) — 스레드 안 버튼들 중 마지막(대개 오른쪽 아래)
                opened = False
                try:
                    btns = thread.locator("button")
                    n = btns.count()
                    for i in range(min(n, 12) - 1, -1, -1):
                        try:
                            btns.nth(i).click(timeout=2500)
                            opened = True
                            break
                        except Exception:  # noqa: BLE001
                            continue
                except Exception:  # noqa: BLE001
                    opened = False
                if not opened:
                    return {"ok": False, "reason": "pin_menu_not_found"}
                page.wait_for_timeout(800)
                clicked = False
                for label in _PIN_MENU_LABELS:
                    try:
                        item = page.locator(f"ytd-menu-service-item-renderer:has-text('{label}'), "
                                            f"tp-yt-paper-item:has-text('{label}')").first
                        if item.count() > 0:
                            item.click(timeout=5000)
                            clicked = True
                            break
                    except Exception:  # noqa: BLE001
                        continue
                if not clicked:
                    return {"ok": False, "reason": "pin_menu_not_found"}
                page.wait_for_timeout(1000)
                # 확인 대화상자 버튼(있으면) — 'Pin'/'고정'
                for label in _PIN_CONFIRM_LABELS:
                    try:
                        btn = page.locator(f"ytd-confirm-dialog-renderer button:has-text('{label}'), "
                                           f"tp-yt-paper-dialog button:has-text('{label}'), "
                                           f"div[role='dialog'] button:has-text('{label}')").first
                        if btn.count() > 0:
                            btn.click(timeout=5000)
                            break
                    except Exception:  # noqa: BLE001
                        continue
                for _ in range(6):          # 'Pinned by' 표시가 뜰 때까지 최대 6초 확인
                    page.wait_for_timeout(1000)
                    thread2 = _thread_locator(page, cid, text_head) or thread
                    if _is_pinned(thread2):
                        return {"ok": True, "method": "studio_pin", "url": url}
                return {"ok": False, "reason": "pin_not_confirmed"}
            finally:
                try:
                    ctx.close()
                except Exception:  # noqa: BLE001
                    pass
    except Exception as error:  # noqa: BLE001
        log("WARN", f"YouTube 고정 자동화 오류 {vid}: {type(error).__name__}: {str(error)[:140]}")
        return {"ok": False, "reason": "error: " + type(error).__name__ + ": " + str(error)[:120]}


def check_login() -> dict:
    """프로필 존재 + youtube.com 로그인 여부만 확인(--check · 클릭 없음)."""
    if not _profile_ready():
        return {"ok": False, "reason": "profile_missing", "profile_dir": PROFILE_DIR}
    try:
        from playwright.sync_api import sync_playwright
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": "playwright_unavailable: " + type(error).__name__}
    try:
        with sync_playwright() as p:
            ctx = _launch(p)
            try:
                page = ctx.new_page()
                page.goto("https://www.youtube.com/", timeout=60000, wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                url = page.url or ""
                signed_in = "accounts.google.com" not in url
                name = ""
                try:
                    name = (page.locator("#avatar-btn, button#avatar-btn").first.get_attribute("aria-label") or "")[:60]
                except Exception:  # noqa: BLE001
                    name = ""
                return {"ok": signed_in, "signed_in": signed_in, "url": url, "account_hint": name,
                        "profile_dir": PROFILE_DIR}
            finally:
                try:
                    ctx.close()
                except Exception:  # noqa: BLE001
                    pass
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": "error: " + type(error).__name__ + ": " + str(error)[:120]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="프로필·로그인 확인만(클릭 없음)")
    ap.add_argument("--channel", default="nyunkkambbak")
    ap.add_argument("--video", default="")
    ap.add_argument("--comment", default="")
    ap.add_argument("--text-head", default="")
    args = ap.parse_args(argv)
    if args.check:
        res = check_login()
    else:
        res = pin_comment_in_studio(args.channel, args.video, comment_id=args.comment, text_head=args.text_head)
    print(res)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
