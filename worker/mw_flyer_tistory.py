# -*- coding: utf-8 -*-
"""mw_flyer_tistory.py — 전단지 캐비넷 v1.1 2차: 티스토리 자동 발행 (집 서버 로컬 Chrome · 정상 웹 에디터 · 비공식 API 0)

2026-12-30 TS-2 소패치 — ⑴ CDP 9228 우선 연결(전용 Chrome chrome-tistory-profile 에 붙어 새 탭만 열고 닫는다 ·
프로필 잠금 충돌 0 · 기존 탭·쿠키 무변경, CDP 없을 때만 launch fallback) ⑵ 실물 DOM 셀렉터 교정(발행 레이어
input[name=basicSet] · 공개 #open20 / 비공개 #open0 · 본문 TinyMCE setContent) ⑶ 공개 발행(기본) → 실제 URL 확보 +
HTTP 200 확인 → posted 기록(sns_logs status='posted' · flyer_items posted·posted_url·sns_log_id·raw.tistory · 허브 카드 커밋).
비공개(mode='private')·실패 시 posted 절대 금지(fail-closed).
2026-12-30 TS-3 소패치 — _wait_post_url: 「공개 발행」 뒤 티스토리가 글 URL(/2)이 아니라 글 관리(/manage/posts/)로 이동한다
(21:31 실측) → 목록(ul.list_post > li · 최신순) 최상단 글의 제목이 방금 입력한 제목과 정확히 일치할 때만 그 글 링크
(strong.tit_post a.link_cont → commadealnote.tistory.com/N)를 고른다. 불일치·중복·빈 제목 → 빈 문자열(fail-closed).

설계: reports/2026-12-30-전단지-캐비넷-v1.1-2차-설계서-v1.1.md §2 TS-1 · 실측 notes/2026-12-30-tistory-first-flyer-publish.md
연결: mw_routine_handlers.handle_flyer_tistory → run_tistory(db, now=ctx["now"]) · schedule_plan tistory-1300 (07:55 · 수·일)
      · mw_flyer_gate(G.run_gate · disclosure_a) · mw_flyer_store · mw_flyer_publish(ensure_assets · _dup_facts) · mw_flyer_hub(commit_card)

원칙 (P-14 · P-15 · 2차 v1.1):
  · 모든 조작은 집 서버(한국 IP) 로컬 Chrome 프로필에서만 — 클라우드/해외 IP 0 · 비공식 API 0.
  · 스위치 lab_settings['flyer.tistory_auto'] = {"v":1,"on":true,"mode":"public"|"private"} 일 때만 동작 —
    없음/다름 → skipped(기본 OFF · fail-closed). mode 없음/그 외 → 기본 'public'(공개 발행).
  · 로그인 세션 없음 → fail-closed: 아무것도 게시하지 않고 skipped("로그인 세션 없음").
  · 2027-01-02 C-3 — 하루 배정 전건 순차(최대 4건 · 건 사이 2분 · 08:18 타임아웃 · 계정 단위 실패 즉시 중단).
    · 공개(mode='public'): 「공개 발행」 → 실제 URL 확보 + HTTP 200 → sns_logs(posted) → ready→posting→partial →
      허브 카드 커밋(HUB.commit_card → mark_posted) → flyer_items.status='posted' · raw.tistory(public) 기록.
    · 비공개(mode='private'): 비공개 저장 → sns_logs(pending · visibility=private) · flyer_items.status 'ready' 유지 · posted 아님.
  · 공개 발행이 확인(ok + public + URL + HTTP 200)되지 않으면 posted 기록 금지 — 실패는 partial(저널 publish_failed 유지).
  · 재게시 방지: publish 전 ⑴ sns_logs 에 같은 flyer_id 기록 존재 → skipped ⑵ 저널(STATE_DIR/flyer_journal/tistory-<id>.json) 존재 → skipped.
    저널은 publish 전에 만들고(stage publishing) 성공 확정 뒤에만 stage saved+url 로 바꾼다 — 실패(stage publish_failed) 때도 지우지 않는다(수동 확인 뒤 삭제).
  · 추가 비용 0 · LLM 0 · 새 표 0.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from mw_core import KST, REPO_ROOT, STATE_DIR, lit, log

import mw_flyer_gate as G
import mw_flyer_hub as HUB
import mw_flyer_store as STORE

PROFILE_DIR = r"D:\LabStudio\chrome-tistory-profile"        # 집 서버 로컬 Chrome 프로필 (env 로 덮어쓰기 가능)
CDP_URL = "http://127.0.0.1:9228"                            # 집 서버 전용 Chrome 원격 디버그 — 살아 있으면 여기 붙어 새 탭만 열고 닫는다
MANAGE_URL = "https://commadealnote.tistory.com/manage/newpost/?type=post"
LOGIN_MARK = "tistory.com/auth/login"
ARM_KEY = "flyer.tistory_auto"                               # 스위치 — {"v":1,"on":true,"mode":"public"} 일 때만 자동 발행 (기본 OFF)
MODE_DEFAULT = "public"                                      # 스위치에 mode 없음/그 외 → 공개 발행
MANAGE_POSTS_MARK = "/manage/posts"                         # 공개 발행 뒤 티스토리가 이동하는 글 관리 목록 (2026-12-30 21:31 실측)
MANAGE_ROWS_JS = (                                          # 글 관리 목록 행(최신순) — 링크·제목만 읽는다(읽기 전용)
    "() => Array.from(document.querySelectorAll('ul.list_post > li')).map((li) => {"
    " const a = li.querySelector('strong.tit_post a.link_cont') || li.querySelector('a.link_cont');"
    " if (!a) return null;"
    " return {href: String(a.href || ''), title: String(a.getAttribute('title') || a.textContent || '').trim()};"
    "}).filter(Boolean)")
VIS_PUBLIC = "public"
VIS_PRIVATE = "private"
TITLE_MAX = 100
SLOT_KEY = "tistory-1300"
CHANNEL = "commadealnote"
# 2027-01-02 C-3 — tistory 배정 전건 순차 발행: 최대 4건 · 건 사이 2분(직전 건 시작 기준 부족분만 sleep) ·
#   슬롯(07:55~08:15 · grace 20분) 안에서 시작한 실행만 08:18 타임아웃(마감 08:25 전) 적용.
TISTORY_MAX_ITEMS = 4
TISTORY_GAP_SECONDS = 120
TISTORY_SLOT_START_MIN = 7 * 60 + 55        # 07:55
TISTORY_SLOT_GRACE_END_MIN = 8 * 60 + 35    # 07:55~08:15 + grace 20분
TISTORY_DEADLINE_HOUR_MIN = 8 * 60 + 18     # 08:18
# 2027-01-02 C-3 v1.1(뮤즈 3) — 계정 단위 실패(세션 만료·레이트리밋·계정 제한 #368·spam·429)는 루프 즉시 중단
TISTORY_ACCOUNT_FAILURE_RE = re.compile(
    r"login_required|로그인|세션|session|429|rate[\s_-]?limit|레이트|spam|스팸|#?368|계정\s*제한|temporarily|too\s*many",
    re.I)
HOST = "commadealnote.tistory.com"                   # 공개 글 URL 이어야 하는 블로그 호스트 (홈·타 호스트 거부)
PLATFORM = "tistory"
PUBLISH_WAIT_S = 30                                          # 공개 발행 클릭 뒤 실제 글 URL 로 넘어갈 때까지 최대 대기(초)
HTTP_ATTEMPTS = 3                                            # 공개 URL HTTP 200 확인 재시도 횟수
HTTP_DELAY_S = 3.0
# 2026-12-30 20:21 실측 확정 셀렉터 (notes/2026-12-30-tistory-first-flyer-publish.md) — 한 곳에만 모은다
SELECTORS = {
    "title": "#post-title-inp",
    "editor": "#editor-tistory_ifr",                         # TinyMCE iframe (본문은 window.tinymce.activeEditor.setContent)
    "tag": "#tagText",
    "publish_layer": "#publish-layer-btn",
    "visibility_public": "#open20",                          # input[name=basicSet] — 공개
    "visibility_private": "#open0",                          # input[name=basicSet] — 비공개(에디터 기본값)
    "publish_submit": "#publish-btn",                        # 공개 선택 시 버튼 텍스트 「공개 발행」
}


def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _profile_dir(profile_dir=None) -> str:
    return str(profile_dir or os.environ.get("LAB_TISTORY_PROFILE_DIR") or PROFILE_DIR)


def _journal_dir() -> Path:
    env = os.environ.get("FLYER_JOURNAL_DIR", "").strip()
    return Path(env) if env else (STATE_DIR / "flyer_journal")


def _journal_path(fid) -> Path:
    return _journal_dir() / ("tistory-" + str(fid) + ".json")


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _switch_value(db):
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select value from public.lab_settings where key = " + lit(ARM_KEY) + " limit 1) t")
    rows = _rows(db, sql)
    v = rows[0].get("value") if rows else None
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = None
    return v if isinstance(v, dict) else None


def switch(db) -> dict:
    """스위치 lab_settings['flyer.tistory_auto'] → {"armed": bool, "mode": "public"|"private"|""}.
    v==1 이고 on is True 일 때만 armed(없음/다름 → False · fail-closed).
    mode 키가 없음/빈 값 → 기본 'public'(현 DB 호환) · 'public'/'private' 명시값만 존중 · 그 외(오타 등) → "" (run_tistory 가 skipped · fail-closed)."""
    v = _switch_value(db)
    ok = isinstance(v, dict) and v.get("v") == 1 and v.get("on") is True
    raw = (v or {}).get("mode") if isinstance(v, dict) else None
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        mode = MODE_DEFAULT                                  # 키 없음 → 기본 public (현 DB 값 {"v":1,"on":true,"auto":true} 호환)
    else:
        m = str(raw).strip().lower()
        mode = m if m in (VIS_PUBLIC, VIS_PRIVATE) else ""   # 오타·예상 밖 값 → "" (공개로 가지 않는다 · fail-closed)
    return {"armed": bool(ok), "mode": (mode if ok else "")}


def armed(db) -> bool:
    """스위치 lab_settings['flyer.tistory_auto'] — {"v":1,"on":true} 일 때만 True (없음/다름 → False · fail-closed)."""
    return bool(switch(db).get("armed"))


def today_items(db, today: str) -> list:
    """오늘(KST) tistory 배정 draft 전건 — assigned_on=오늘 · deliver_channel='tistory' · status='draft' ·
    2027-01-02 C-3: 최대 TISTORY_MAX_ITEMS(4)건을 오래된 순으로 (예전에는 1건만)."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select * from public.flyer_items where deliver_channel = 'tistory' "
           "and assigned_on = " + lit(str(today)[:10]) + "::date and status = 'draft' "
           "order by created_at asc limit " + str(int(TISTORY_MAX_ITEMS)) + ") t")
    return _rows(db, sql)


def already_saved(db, fid) -> bool:
    """같은 flyer_id 의 tistory 기록(sns_logs evidence.flyer_id) 존재 — 재게시 방지."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select id::text as id, status from public.sns_logs where platform = 'tistory' "
           "and evidence->>'flyer_id' = " + lit(str(fid)) + " limit 1) t")
    return bool(_rows(db, sql))


def _dot_date(value) -> str:
    return str(value or "").strip()[:10].replace("-", ".")


def card_url_for(item: dict) -> str:
    """허브 정보 카드 PNG 절대 URL (card_path 우선 · 없으면 hub_slug 기본 경로)."""
    item = item if isinstance(item, dict) else {}
    slug = str(item.get("hub_slug") or "").strip()
    card = str(item.get("card_path") or "").strip().lstrip("/") or ("hub-img/affiliate/" + slug + "-info-card.png")
    return str(HUB.PAGES_BASE).rstrip("/") + "/" + card


def compose_tistory(item: dict, *, today=None) -> dict:
    """티스토리 글 초안(순수 함수 · 네트워크 0) — {"title", "body_html", "tags"}.
    첫 줄 = 대가성 고지 정본 A(굵게) → 소개 → ✔ body_facts → 카드 PNG → 기준일 안내 → 제휴 링크 1개 → #ad. 전부 html.escape."""
    item = item if isinstance(item, dict) else {}
    title = str(item.get("title") or "").strip()[:TITLE_MAX]
    canon = str(G.disclosure_a(item.get("partner")) or "").strip()
    facts = [str(x).strip() for x in (item.get("body_facts") or []) if str(x).strip()]
    reason = str(item.get("season_reason") or "").strip()
    tail = f"가격·재고는 {_dot_date(item.get('as_of'))} 기준이니 결제 전에 확인하세요."
    link = str(item.get("tracking_url") or "").strip()
    slug = str(item.get("hub_slug") or "").strip()
    img_url = card_url_for(item)
    parts = []
    if canon:
        parts.append("<p><strong>" + html.escape(canon) + "</strong></p>")
    intro = title + (" — " + reason if reason else "")
    if intro:
        parts.append("<p>" + html.escape(intro) + "</p>")
    if facts:
        parts.append("<ul>" + "".join("<li>✔ " + html.escape(x) + "</li>" for x in facts) + "</ul>")
    if slug:
        parts.append('<p><img src="' + html.escape(img_url) + '" alt="' + html.escape(title) + '"></p>')
    parts.append("<p>" + html.escape(tail) + "</p>")
    if link:
        parts.append('<p><a href="' + html.escape(link) + '">자세한 정보·구매 링크</a></p>')
    parts.append("<p>#ad</p>")
    tags = []
    label = str(item.get("platform_label") or "").strip()
    if label:
        tags.append(label[:20])
    for t in ("특가", "제휴"):
        if t not in tags:
            tags.append(t)
    return {"title": title, "body_html": "\n".join(parts), "tags": tags[:5]}


# ---------------------------------------------------------------- 로컬 Chrome — CDP 9228 우선 연결 (새 탭만 열고 닫는다)
@contextmanager
def _browser_page(pw, profile_dir: str, *, headless: bool = True, cdp_url: str = ""):
    """CDP 9228 살아 있으면 connect_over_cdp 로 기존 전용 Chrome(chrome-tistory-profile)에 붙어 **새 탭**만 열고 finally 에서
    그 탭만 닫는다 — 기존 네이버·Pinterest·관제실 탭·쿠키·브라우저는 절대 건드리지 않는다.
    CDP 없음/실패 → 기존 launch_persistent_context fallback(그 컨텍스트만 닫는다 · 프로필 잠금 해제)."""
    ctx = None
    page = None
    via = ""
    try:
        try:
            browser = pw.chromium.connect_over_cdp(str(cdp_url or os.environ.get("LAB_TISTORY_CDP_URL") or CDP_URL), timeout=4000)
        except Exception:  # noqa: BLE001 - CDP 없음 → launch fallback
            browser = None
        if browser is not None:
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.new_page()
            via = "cdp"
        else:
            ctx = pw.chromium.launch_persistent_context(
                profile_dir, channel="chrome", headless=bool(headless), locale="ko-KR",
                viewport={"width": 1280, "height": 900}, args=["--no-first-run"])
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            via = "launch"
        yield page, via
    finally:
        try:
            if via == "cdp":
                if page is not None:
                    page.close()          # 새 탭만 닫는다 — 기존 탭·쿠키·브라우저 무변경
            elif ctx is not None:
                ctx.close()               # launch 로 띄운 자체 컨텍스트만 닫는다(프로필 잠금 해제)
        except Exception:  # noqa: BLE001
            pass


def _http_status(url: str, *, http_get=None, timeout: int = 20) -> int:
    """공개 글 URL 의 HTTP 상태 — 200 이면 성공. 실패/예외는 0."""
    if http_get is not None:
        try:
            return int(http_get(url))
        except Exception:  # noqa: BLE001
            return 0
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return int(getattr(r, "status", 0) or 0)
    except Exception as e:  # noqa: BLE001 - HTTPError 는 code 를 가진다
        return int(getattr(e, "code", 0) or 0)


def _verify_http(url: str, *, http_get=None, attempts: int = HTTP_ATTEMPTS, delay_s: float = HTTP_DELAY_S) -> dict:
    """발행 직후 공개 URL 이 HTTP 200 을 주는지 확인(최대 attempts 회)."""
    status = 0
    for i in range(max(1, int(attempts))):
        status = _http_status(url, http_get=http_get)
        if status == 200:
            return {"ok": True, "status": 200}
        if i + 1 < max(1, int(attempts)):
            time.sleep(delay_s)
    return {"ok": False, "status": status}


def _valid_post_url(url: str) -> bool:
    """공개 글 URL 검증 — 기대 블로그 호스트(commadealnote.tistory.com) + 글 경로(/<숫자> 또는 /entry/…)인지.
    블로그 홈(경로 없음)·관리 페이지·다른 호스트는 거부한다."""
    try:
        from urllib.parse import urlparse
        u = urlparse(str(url or "").strip())
    except Exception:  # noqa: BLE001
        return False
    if u.scheme not in ("http", "https") or (u.hostname or "").lower() != HOST:
        return False
    path = (u.path or "").strip("/")
    if not path:
        return False
    return path.isdigit() or (path.startswith("entry/") and len(path) > len("entry/"))


def _is_manage_posts_url(url: str) -> bool:
    """글 관리 목록 URL 인지 — 우리 블로그 호스트(HOST) + 경로 /manage/posts(끝 슬래시·쿼리 허용) 뿐."""
    try:
        from urllib.parse import urlparse
        u = urlparse(str(url or "").strip())
    except Exception:  # noqa: BLE001
        return False
    return (u.scheme in ("http", "https") and (u.hostname or "").lower() == HOST
            and (u.path or "").rstrip("/").lower() == MANAGE_POSTS_MARK)


def _norm_title(value) -> str:
    return " ".join(str(value or "").split())


def _pick_manage_post_url(rows, title: str) -> str:
    """글 관리(/manage/posts/) 목록 행에서 방금 발행한 글 URL 을 고른다 — fail-closed.
    ① 목록은 최신순 → **걸러내기 전 전체 행의 첫 행(최상단 · 최근 등록)** 의 제목이 기대 제목과 정확히 같아야 한다(공백 정규화).
       (URL 유효성 필터를 먼저 하면 최상단이 비정상 URL 일 때 두 번째 옛 글이 최상단으로 올라오므로 — 최상단 확정이 먼저다)
    ② 같은 제목의 행이 전체 목록에 둘 이상이면 오매칭 방지로 거부.
    ③ 그 다음 최상단 행의 URL 이 공개 글 URL(_valid_post_url — /N · /entry/…)인지 검사. 빈 제목 거부."""
    want = _norm_title(title)
    if not want or not isinstance(rows, list):
        return ""
    allrows = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        allrows.append((str(r.get("href") or "").strip(), _norm_title(r.get("title"))))
    if not allrows or allrows[0][1] != want:
        return ""
    if sum(1 for _href, t in allrows if t == want) > 1:
        return ""
    href = allrows[0][0]
    if not _valid_post_url(href):
        return ""
    return href.split("?")[0].split("#")[0]


def _wait_post_url(page, timeout_s: int = PUBLISH_WAIT_S, title: str = "") -> str:
    """발행 클릭 뒤 실제 글 URL(commadealnote.tistory.com/N)이 될 때까지 기다린다.
    ⑴ 페이지가 글 URL(/N · /entry/…)로 바로 넘어가면 그 URL(종전 동작).
    ⑵ 티스토리는 「공개 발행」 뒤 글 관리(/manage/posts/)로 이동한다(2026-12-30 21:31 실측) —
       목록 최상단 글의 제목이 방금 입력한 제목(title)과 정확히 일치할 때만 그 글 링크를 돌려준다.
       불일치·중복·빈 제목·비정상 URL → 빈 문자열(fail-closed · posted 기록 금지)."""
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            page.wait_for_timeout(1000)
        except Exception:  # noqa: BLE001
            pass
        try:
            cur = str(page.url or "")
        except Exception:  # noqa: BLE001
            cur = ""
        if not cur or "tistory.com" not in cur or "auth/login" in cur:
            continue
        if _is_manage_posts_url(cur):
            try:
                rows = page.evaluate(MANAGE_ROWS_JS)
            except Exception:  # noqa: BLE001
                rows = None
            picked = _pick_manage_post_url(rows, title)
            if picked:
                return picked
            continue
        if "manage/" not in cur:
            return cur.split("?")[0].split("#")[0]
    return ""


# ---------------------------------------------------------------- 로컬 Chrome 세션 확인 (읽기만)
def check_session(profile_dir=None, *, timeout_ms: int = 30000, headless: bool = True, cdp_url: str = "") -> dict:
    """집 서버 로컬 Chrome(CDP 9228 우선 · 없으면 launch)으로 티스토리 에디터 주소를 1회 열어 로그인 상태만 본다(글 작성 0).
    로그인 페이지로 보내지면 {"ok": False, "reason": "login_required"}. playwright 없음/실패도 예외 없이 ok False.
    CDP 로 붙었으면 새 탭만 닫는다 — 기존 탭·브라우저는 그대로."""
    pdir = _profile_dir(profile_dir)
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001 - 미설치 환경(자체점검 등)에서 예외 던지지 않는다
        return {"ok": False, "url": "", "reason": "playwright_missing"}
    try:
        with sync_playwright() as pw:
            with _browser_page(pw, pdir, headless=headless, cdp_url=cdp_url) as (page, via):
                page.goto(MANAGE_URL, timeout=timeout_ms, wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                url = str(page.url or "")
                logged_in = (LOGIN_MARK not in url) and ("tistory.com" in url)
                return {"ok": logged_in, "url": url, "via": via, "reason": "" if logged_in else "login_required"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "url": "", "reason": "launch_failed:" + str(e)[:120]}


# ---------------------------------------------------------------- 에디터 자동 입력 (정상 웹 에디터 · 공개 발행 / 비공개 저장)
def publish_tistory(draft: dict, item: dict, *, profile_dir=None, headless: bool = True, timeout_ms: int = 30000,
                    mode: str = VIS_PUBLIC, http_get=None, cdp_url: str = "") -> dict:
    """티스토리 웹 에디터에 제목·본문(HTML)·태그를 넣고 mode 에 따라 **공개 발행**(기본) 또는 **비공개 저장**한다.
    레이어: #publish-layer-btn → input[name=basicSet] · 공개 #open20(버튼 「공개 발행」) / 비공개 #open0.
    공개 발행은 실제 글 URL 확보 + HTTP 200 확인까지 ok. 실패는 예외 없이 {"ok": False, "reason": "...:단계"}.
    비공식 API 0 · 클라우드 0."""
    draft = draft if isinstance(draft, dict) else {}
    item = item if isinstance(item, dict) else {}
    pdir = _profile_dir(profile_dir)
    mode = VIS_PRIVATE if str(mode or "").strip().lower() == VIS_PRIVATE else VIS_PUBLIC
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        return {"ok": False, "url": "", "reason": "playwright_missing"}
    url = ""
    try:
        with sync_playwright() as pw:
            with _browser_page(pw, pdir, headless=headless, cdp_url=cdp_url) as (page, via):
                page.goto(MANAGE_URL, timeout=timeout_ms, wait_until="domcontentloaded")
                if LOGIN_MARK in str(page.url or ""):
                    return {"ok": False, "url": str(page.url), "via": via, "reason": "login_required"}
                try:                                     # ① 제목
                    page.wait_for_selector(SELECTORS["title"], timeout=timeout_ms)
                    page.fill(SELECTORS["title"], str(draft.get("title") or ""))
                    tv = str(page.evaluate("() => (document.querySelector('#post-title-inp') || {}).value || ''") or "")
                    if tv.strip() != str(draft.get("title") or "").strip():
                        return {"ok": False, "url": str(page.url), "via": via, "reason": "selector:title:mismatch"}
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "url": str(page.url), "via": via, "reason": "selector:title:" + str(e)[:100]}
                try:                                     # ② 본문 — TinyMCE(정상 웹 에디터) setContent + 삽입 확인
                    page.wait_for_selector(SELECTORS["editor"], timeout=timeout_ms)
                    page.wait_for_function("() => !!(window.tinymce && window.tinymce.activeEditor)", timeout=timeout_ms)
                    page.evaluate(
                        "(html) => { const ed = window.tinymce && window.tinymce.activeEditor;"
                        " if (!ed) throw new Error('no tinymce'); ed.setContent(html); ed.fire('change'); ed.fire('keyup'); }",
                        str(draft.get("body_html") or ""))
                    page.wait_for_timeout(500)
                    got = str(page.evaluate(
                        "() => { const ed = window.tinymce && window.tinymce.activeEditor; return ed ? ed.getContent() : ''; }") or "")
                    link = str(item.get("tracking_url") or "").strip()
                    if ("#ad" not in got) or (link and link not in got) or len(got) < 40:
                        return {"ok": False, "url": str(page.url), "via": via, "reason": "body_check_failed"}
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "url": str(page.url), "via": via, "reason": "selector:editor:" + str(e)[:100]}
                try:                                     # ③ 태그 (있으면)
                    tags = [str(t).strip() for t in (draft.get("tags") or []) if str(t).strip()]
                    if tags:
                        page.click(SELECTORS["tag"], timeout=timeout_ms)
                        for t in tags:
                            page.keyboard.type(t)
                            page.keyboard.press("Enter")
                            page.wait_for_timeout(300)
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "url": str(page.url), "via": via, "reason": "selector:tag:" + str(e)[:100]}
                try:                                     # ④ 완료 → 공개(#open20) / 비공개(#open0) 선택 확인 → 발행 버튼
                    page.click(SELECTORS["publish_layer"], timeout=timeout_ms)
                    vis_sel = SELECTORS["visibility_public"] if mode == VIS_PUBLIC else SELECTORS["visibility_private"]
                    page.wait_for_selector(vis_sel, timeout=timeout_ms)
                    page.locator(vis_sel).check(force=True)
                    page.wait_for_timeout(400)
                    state = page.evaluate(
                        "() => ({open20: !!(document.querySelector('#open20') && document.querySelector('#open20').checked),"
                        " open0: !!(document.querySelector('#open0') && document.querySelector('#open0').checked),"
                        " btn: String((document.querySelector('#publish-btn') || {}).innerText || '').trim()})")
                    if mode == VIS_PUBLIC:
                        if not state.get("open20") or "공개 발행" not in str(state.get("btn") or ""):
                            return {"ok": False, "url": str(page.url), "via": via,
                                    "reason": "selector:visibility:" + str(state.get("btn") or "")[:60]}
                    elif not state.get("open0"):
                        return {"ok": False, "url": str(page.url), "via": via, "reason": "selector:visibility:private"}
                    page.click(SELECTORS["publish_submit"], timeout=timeout_ms)
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "url": str(page.url), "via": via, "reason": "selector:publish:" + str(e)[:100]}
                if mode == VIS_PRIVATE:                  # 비공개 저장 — 기존 동작 그대로 (posted 아님)
                    page.wait_for_timeout(2500)
                    url = str(page.url or "")
                    return {"ok": True, "url": url, "public": False, "via": via, "reason": ""}
                # ⑤ 공개 발행 — 실제 글 URL 확보 → HTTP 200 확인
                url = _wait_post_url(page, title=str(draft.get("title") or ""))
                if not url:
                    return {"ok": False, "url": "", "via": via, "reason": "publish:url_not_found"}
                if not _valid_post_url(url):
                    return {"ok": False, "url": url, "via": via, "reason": "publish:url_invalid"}
                hv = _verify_http(url, http_get=http_get)
                if not hv.get("ok"):
                    return {"ok": False, "url": url, "via": via, "http_status": hv.get("status"),
                            "reason": "http:" + str(hv.get("status"))}
                return {"ok": True, "url": url, "public": True, "http_status": 200, "via": via, "reason": ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "url": url, "reason": "launch_failed:" + str(e)[:120]}


# ---------------------------------------------------------------- 기록 (sns_logs platform=tistory · posted/public 또는 pending/private)
def _insert_sns_log(db, item: dict, draft: dict, url: str, *, visibility: str = VIS_PRIVATE,
                    card_url: str = "", policy_version: str = "", posted_at: str = "",
                    via: str = "local_chrome_editor"):
    fid = str(item.get("id") or "")
    public = visibility == VIS_PUBLIC
    ev = {"flyer_id": fid, "hub_slug": str(item.get("hub_slug") or ""), "channel": CHANNEL,
          "content_type": "flyer", "via": via, "visibility": visibility}
    if public:
        ev.update({"card_url": card_url, "gate_version": str(getattr(G, "GATE_VERSION", "") or ""),
                   "policy_version": policy_version, "link_placement": "body",
                   "body_link": str(item.get("tracking_url") or ""), "posted_at": posted_at, "post_public": True})
    status = "posted" if public else "pending"
    sql = ("insert into public.sns_logs (source, slot_key, channel, platform, kind, topic, body, link_url, status, "
           "posted_url, evidence) values ('flyer', " + lit(SLOT_KEY) + ", " + lit(CHANNEL) + ", " + lit(PLATFORM)
           + ", 'ad', " + lit(str(draft.get("title") or "")[:300]) + ", " + lit(str(draft.get("body_html") or "")[:4000])
           + ", " + lit(str(item.get("tracking_url") or "")[:500]) + ", " + lit(status) + ", " + lit(str(url or "")[:500])
           + ", " + lit(json.dumps(ev, ensure_ascii=False)) + "::jsonb) returning id::text as id")
    rows = db.q(sql)
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return str(rows[0].get("id") or "")
    return ""


def _record_posted(db, fid: str, item: dict, url: str, sns_id: str, now: datetime) -> dict:
    """공개 발행 성공 기록 — sns_logs(posted) 는 이미 들어간 뒤 호출.
    ready → posting → partial(sns_log_id·posted_url·first_comment_ok) → 허브 카드 커밋(HUB.commit_card → mark_posted)
    → flyer_items.status 'posted' · raw.tistory(public). 허브 커밋 실패 → partial 유지(posted 아님 · 재게시 금지)."""
    iso = now.isoformat(timespec="seconds")
    ok1 = bool(STORE.transition(db, fid, "posting", from_statuses=("ready",),
                                fields={"claimed_by": "tistory_local_chrome", "claimed_at": iso}))
    ok2 = bool(STORE.transition(db, fid, "partial", from_statuses=("posting",),
                                fields={"sns_log_id": sns_id, "posted_url": url, "posted_at": iso,
                                        "posted_media_id": "", "first_comment_ok": True, "last_error": ""}))
    fresh = STORE.get(db, fid) or item
    card_res = HUB.commit_card(db, REPO_ROOT, fresh, today=now.date().isoformat())
    card_res = card_res if isinstance(card_res, dict) else {}
    after = STORE.get(db, fid) or fresh
    raw = after.get("raw") if isinstance(after.get("raw"), dict) else {}
    raw2 = dict(raw)
    raw2["tistory"] = {"visibility": VIS_PUBLIC, "url": url, "posted_at": iso, "sns_log_id": sns_id,
                       "via": "local_chrome_editor", "card_url": card_url_for(after)}
    okr = bool(STORE.set_fields(db, fid, {"raw": raw2}, expect_statuses=("posted", "partial")))
    posted = (str(after.get("status") or "") == "posted") or bool(card_res.get("posted"))
    return {"posted": posted, "trans_posting": ok1, "trans_partial": ok2,
            "card_ok": bool(card_res.get("ok")), "card_posted": bool(card_res.get("posted")),
            "commit": str(card_res.get("commit") or ""), "reason": str(card_res.get("reason") or "")[:160],
            "raw_ok": okr}


# ---------------------------------------------------------------- 2027-01-02 C-3 — 건별 실패 분류 · 1건 처리
def _account_failure(reason) -> bool:
    """계정 단위 실패(로그인 세션 만료·레이트리밋·계정 제한 #368·spam·429)인지 — 이 경우 다음 건을 시도하지 않고 루프를 멈춘다."""
    return bool(TISTORY_ACCOUNT_FAILURE_RE.search(str(reason or "")))


def _run_one(db, item: dict, *, now: datetime, repo_root: Path, mode: str, publish_func=None) -> dict:
    """2027-01-02 C-3 — tistory 배정 1건 처리(게이트 → 자산 → 재게시 방지 → 발행 → 기록).
    반환 {status: posted|partial|skipped, note, link, account_failure, evidence} — 건 단위 실패는 그 건만 표시하고 다음 건으로 간다."""
    today = now.date()
    fid = str(item.get("id") or "")
    ev = {"date": today.isoformat(), "flyer_id": fid, "slug": str(item.get("hub_slug") or ""), "stage": "",
          "gate": {}, "assets": {}, "publish": {}, "sns_log_id": "", "mode": mode, "card": {}}

    def _out(status, note, link="", account_failure=False):
        return {"status": status, "note": note, "link": link, "account_failure": bool(account_failure), "evidence": ev}

    # ① 게이트(G-01~G-12 · draft=None) → save_gate(통과=ready · 실패=blocked)
    from mw_flyer_publish import _dup_facts, ensure_assets
    ev["stage"] = "gate"
    try:
        dup = _dup_facts(db, item, repo_root)
        report = G.run_gate(item, today=today, dup=dup, draft=None)
    except Exception as e:  # noqa: BLE001
        return _out("partial", "티스토리 — 게이트 오류: " + str(e)[:120])
    STORE.save_gate(db, fid, report)
    ev["gate"] = {"ok": bool(report.get("ok")), "reason": str(report.get("blocked_reason") or "")[:120]}
    if not report.get("ok"):
        return _out("skipped", "티스토리 — 게이트 차단: " + str(report.get("blocked_reason") or "gate_failed")[:120])

    # ② 카드 PNG·원본 자산 커밋
    ev["stage"] = "assets"
    fresh = STORE.get(db, fid) or item
    a = ensure_assets(db, fresh, repo_root, today=today)
    ev["assets"] = {"ok": bool(a.get("ok")), "skipped": bool(a.get("skipped")), "reason": str(a.get("reason") or "")[:120]}
    if not a.get("ok"):
        return _out("partial", "티스토리 — 자산 준비 실패: " + str(a.get("reason") or "")[:120])

    # ③ 재게시 방지 — sns_logs 기존 기록 · 저널(파일) 확인
    ev["stage"] = "guard"
    if already_saved(db, fid):
        return _out("skipped", "티스토리 — 이미 기록 있음(재게시 안 함)")
    jp = _journal_path(fid)
    if jp.exists():
        return _out("skipped", "티스토리 — 저널 존재(재게시 방지 · 수동 확인)")

    # ④ 글 초안 → 발행 (저널 먼저 기록)
    fresh = STORE.get(db, fid) or fresh
    draft = compose_tistory(fresh, today=today)
    ev["stage"] = "publish"
    try:
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps({"flyer_id": fid, "stage": "publishing", "mode": mode,
                                  "at": now.isoformat(timespec="seconds")}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    try:
        res = publish_func(draft, fresh, mode=mode) if publish_func else publish_tistory(draft, fresh, mode=mode)
    except Exception as e:  # noqa: BLE001 — 한 건 발행 예외가 다음 건을 막지 않는다
        res = {"ok": False, "url": "", "reason": "exception:" + str(e)[:120]}
    res = res if isinstance(res, dict) else {}
    ev["publish"] = {"ok": bool(res.get("ok")), "url": str(res.get("url") or "")[:300],
                     "reason": str(res.get("reason") or "")[:160], "public": bool(res.get("public")),
                     "http_status": res.get("http_status")}
    url = str(res.get("url") or "")
    if mode == VIS_PUBLIC:
        # 공개 발행 확인 = ok + public True + URL (publish_tistory 는 실제 URL + HTTP 200 확인 뒤에만 ok/public) — 아니면 posted 금지
        confirmed = bool(res.get("ok")) and res.get("public") is True and bool(url.strip())
    else:
        confirmed = bool(res.get("ok"))
    if not confirmed:
        reason = str(res.get("reason") or ("publish_failed" if mode == VIS_PUBLIC else ""))[:160]
        seen_url = url.strip()[:300]                          # HTTP 실패·URL 검증 실패 때 캡처된 URL — 수동 대조용으로 보존
        err = "tistory:" + (reason or "publish_failed") + ((" url=" + seen_url) if seen_url else "")
        STORE.set_fields(db, fid, {"last_error": err[:500]}, expect_statuses=("ready", "partial"))
        try:
            # 성공이 확정되기 전에는 저널을 지우지 않는다 — 실패 표시만 남김(재게시 방지 · 수동 확인 뒤 삭제)
            jp.write_text(json.dumps({"flyer_id": fid, "stage": "publish_failed", "mode": mode,
                                      "reason": reason[:200], "url": seen_url,
                                      "at": now.isoformat(timespec="seconds")},
                                     ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return _out("partial", "티스토리 자동 발행 실패 — " + (reason or "publish_failed")[:120]
                    + ((" · " + seen_url) if seen_url else ""), "", _account_failure(reason))
    try:
        jp.write_text(json.dumps({"flyer_id": fid, "stage": "saved", "mode": mode, "url": url,
                                  "at": now.isoformat(timespec="seconds")}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass

    # ⑤-1 공개 발행 성공 → sns_logs(posted) → 허브 카드 커밋 → flyer_items posted · raw.tistory
    if mode == VIS_PUBLIC:
        ev["stage"] = "record"
        sns_id = _insert_sns_log(db, fresh, draft, url, visibility=VIS_PUBLIC, card_url=card_url_for(fresh),
                                 policy_version=str(fresh.get("policy_version") or ""),
                                 posted_at=now.isoformat(timespec="seconds"))
        ev["sns_log_id"] = sns_id
        if not sns_id:
            STORE.set_fields(db, fid, {"last_error": "tistory:sns_log_failed"}, expect_statuses=("ready", "partial"))
            return _out("partial", "티스토리 — 공개 발행됨 · sns_logs 기록 실패(저널 남음 · 수동 확인)", url)
        rec = _record_posted(db, fid, fresh, url, sns_id, now)
        ev["card"] = {k: rec.get(k) for k in ("card_ok", "card_posted", "posted", "commit", "reason", "raw_ok")}
        if rec.get("posted"):
            ev["stage"] = "posted"
            note = "티스토리 공개 발행 1건 — posted" + ((" · " + url[:120]) if url else "")
            log("INFO", note[:200])
            return _out("posted", note[:1500], url)
        ev["stage"] = "partial"
        note = "티스토리 공개 발행됨 — 허브 카드 커밋 대기: " + (rec.get("reason") or "card_failed")[:80]
        log("WARN", note[:200])
        return _out("partial", note[:1500], url)

    # ⑤-2 비공개 저장(mode='private') — sns_logs pending · visibility private · posted 아님 · 상태 ready 유지
    ev["stage"] = "record"
    sns_id = _insert_sns_log(db, fresh, draft, url, visibility=VIS_PRIVATE)
    ev["sns_log_id"] = sns_id
    if not sns_id:
        STORE.set_fields(db, fid, {"last_error": "tistory:sns_log_failed"}, expect_statuses=("ready", "partial"))
        return _out("partial", "티스토리 — 비공개 저장됨 · sns_logs 기록 실패(저널 남음 · 수동 확인)", url)

    # ⑥ flyer_items — 상태는 'ready' 유지(posted 아님) · raw.tistory 에 비공개 저장 정보만 기록
    raw = fresh.get("raw") if isinstance(fresh.get("raw"), dict) else {}
    raw2 = dict(raw)
    raw2["tistory"] = {"visibility": VIS_PRIVATE, "url": url, "saved_at": now.isoformat(timespec="seconds"), "sns_log_id": sns_id}
    STORE.set_fields(db, fid, {"raw": raw2}, expect_statuses=("ready", "partial"))
    ev["stage"] = "saved_private"
    note = "티스토리 자동 발행 — 비공개 저장 1건(공개 전환 전 · posted 아님)" + ((" · " + url[:120]) if url else "")
    log("INFO", note[:200])
    return _out("posted", note[:1500], url)


# ---------------------------------------------------------------- 1회 실행 (tistory-1300 · 07:55 · 수·일)
def run_tistory(db, *, now=None, repo_root=None, profile_dir=None, check_func=None, publish_func=None,
                clock_func=None, sleep_func=None) -> dict:
    """오늘 tistory 배정 전건 순차 발행(2027-01-02 C-3 · 최대 4건) — 스위치(공개 기본) → 세션 확인(없으면 skipped · 게시 0)
    → 건마다 게이트 → 자산 → 중복/저널 확인 → 발행(공개: 「공개 발행」·URL·HTTP 200 → sns_logs posted → ready→posting→partial →
      허브 카드 커밋 → posted · raw.tistory / 비공개(mode='private'): 비공개 저장 → sns_logs pending · ready 유지 · posted 아님).
    · 건 단위 실패(게이트 차단·발행 오류·예외)는 그 건만 표시하고 다음 건 계속.
    · 계정 단위 실패(세션 만료·레이트리밋·계정 제한 #368·spam·429)는 루프 즉시 중단 + 경고(partial).
    · 건 사이 2분 간격 — 직전 건 시작 뒤 2분이 안 됐을 때만 부족분만 sleep(건당 실측 2분10초~2분25초 → 보통 0).
    · 슬롯(07:55~08:35) 안에서 시작한 실행만 08:18 타임아웃 — 넘으면 남은 건을 건드리지 않고 note 에 '잔여 N건'.
    공개 발행이 확인되지 않으면 posted 기록 금지(fail-closed). 예외 없이 status 반환."""
    now = _as_kst(now)
    today = now.date()
    today_s = today.isoformat()
    repo_root = Path(str(repo_root or REPO_ROOT))
    ev = {"date": today_s, "flyer_id": "", "slug": "", "session": {}, "stage": "", "gate": {}, "assets": {},
          "publish": {}, "sns_log_id": "", "armed": None, "mode": "", "card": {},
          "items": [], "posted": 0, "failed": 0, "skipped": 0, "remaining": 0, "aborted": "", "deadline": ""}
    items = list(today_items(db, today_s) or [])[:int(TISTORY_MAX_ITEMS)]
    if not items:
        return {"status": "skipped", "note": "티스토리 자동 발행 — 오늘 tistory 배정 0건", "link": "", "evidence": ev}
    ev["flyer_id"] = str(items[0].get("id") or "")
    ev["slug"] = str(items[0].get("hub_slug") or "")

    # ⓪ 스위치 (기본 OFF · 없음/다름 → skipped) — mode 없음 → 공개 발행 기본
    sw = switch(db)
    ev["armed"] = bool(sw.get("armed"))
    ev["mode"] = str(sw.get("mode") or "")
    if not ev["armed"]:
        note = "티스토리 자동 발행 — 스위치 flyer.tistory_auto 없음(기본 OFF · 첫 실측 뒤 ON)"
        log("INFO", "[티스토리] " + note[:160])
        return {"status": "skipped", "note": note, "link": "", "evidence": ev}
    mode = ev["mode"]
    if mode not in (VIS_PUBLIC, VIS_PRIVATE):
        note = "티스토리 자동 발행 — 스위치 mode 값이 'public'/'private' 가 아님 → 건너뜀(공개·비공개 저장 0 · fail-closed)"
        log("INFO", "[티스토리] " + note[:160])
        return {"status": "skipped", "note": note, "link": "", "evidence": ev}

    sess = check_func(profile_dir) if check_func else check_session(profile_dir)
    ev["session"] = sess if isinstance(sess, dict) else {}
    if not ev["session"].get("ok"):
        note = "티스토리 자동 발행 — 로그인 세션 없음 · 집 서버 크롬 프로필에서 1회 로그인 필요(외부 게시 0)"
        log("INFO", "[티스토리] " + note[:160])
        return {"status": "skipped", "note": note, "link": "", "evidence": ev}

    # 2027-01-02 C-3 v1.1(뮤즈 1) — 시간 예산: 슬롯 안에서 시작한 실행만 08:18 타임아웃(슬롯 밖 수동 실행은 가드 없음)
    clock = clock_func or (lambda: datetime.now(KST))
    sleep = sleep_func or time.sleep
    start_min = now.hour * 60 + now.minute
    budget_on = TISTORY_SLOT_START_MIN <= start_min <= TISTORY_SLOT_GRACE_END_MIN
    deadline = now.replace(hour=8, minute=18, second=0, microsecond=0)
    ev["deadline"] = deadline.isoformat(timespec="seconds") if budget_on else ""

    results: list[dict] = []
    remaining, aborted, prev_start = 0, "", None
    for idx, item in enumerate(items):
        if budget_on and clock() >= deadline:
            remaining, aborted = len(items) - idx, "timeout"       # 남은 건은 건드리지 않는다(잔여 N건)
            break
        if prev_start is not None:
            need = TISTORY_GAP_SECONDS - (clock() - prev_start).total_seconds()
            if need > 0:                                           # 직전 건 시작 뒤 2분 미만 → 부족분만 sleep(보통 0)
                if budget_on and (clock() + timedelta(seconds=need)) >= deadline:
                    remaining, aborted = len(items) - idx, "timeout"
                    break
                sleep(need)
        prev_start = clock()
        try:
            out = _run_one(db, item, now=now, repo_root=repo_root, mode=mode, publish_func=publish_func)
        except Exception as e:  # noqa: BLE001 — 건 단위 예외 격리: 이 건만 표시하고 다음 건 계속
            out = {"status": "partial", "note": "티스토리 — 처리 오류: " + str(e)[:120], "link": "",
                   "account_failure": _account_failure(e),
                   "evidence": {"date": today_s, "flyer_id": str(item.get("id") or ""),
                                "slug": str(item.get("hub_slug") or ""), "stage": "error",
                                "gate": {}, "assets": {}, "publish": {}, "sns_log_id": "", "mode": mode, "card": {}}}
        results.append(out)
        if out.get("account_failure") and idx + 1 < len(items):
            remaining, aborted = len(items) - idx - 1, "account"      # 계정 단위 실패 → 루프 즉시 중단
            log("WARN", "티스토리 계정 단위 실패로 루프 중단 — " + str(out.get("note") or "")[:160])
            try:
                from mw_messages import insert_reply
                insert_reply(db, "ruda",
                             ("⚠️ [티스토리] 계정 단위 실패로 연속 발행 중단 — " + str(out.get("note") or "")[:140]
                              + f" · 남은 {remaining}건 보류"), None)
            except Exception:  # noqa: BLE001 — 경고 저장 실패가 결과를 막지 않는다
                pass
            break

    for out in results:
        iev = out.get("evidence") or {}
        ev["items"].append({"flyer_id": str(iev.get("flyer_id") or ""), "slug": str(iev.get("slug") or ""),
                            "status": out.get("status"), "stage": str(iev.get("stage") or ""),
                            "note": str(out.get("note") or "")[:300], "link": str(out.get("link") or ""),
                            "account_failure": bool(out.get("account_failure"))})
    ev["posted"] = sum(1 for r_ in results if r_.get("status") == "posted")
    ev["failed"] = sum(1 for r_ in results if r_.get("status") == "partial")
    ev["skipped"] = sum(1 for r_ in results if r_.get("status") == "skipped")
    ev["remaining"] = int(remaining)
    ev["aborted"] = aborted
    if len(items) == 1 and len(results) == 1:
        ev.update(results[0].get("evidence") or {})          # 단건이면 기존 evidence 모양 그대로(회귀)
    if ev["posted"] == len(results) and results and not remaining:
        status = "done"
    elif ev["posted"] > 0 or ev["failed"] > 0 or remaining or aborted:
        status = "partial"
    else:
        status = "skipped"
    if len(items) == 1 and len(results) == 1 and not remaining:
        note = str(results[0].get("note") or "")
    else:
        parts = [f"티스토리 자동 발행 {len(items)}건 — posted {ev['posted']} · failed {ev['failed']} · skipped {ev['skipped']}"]
        if remaining:
            parts.append(f"잔여 {remaining}건" + (" (계정 단위 실패로 중단)" if aborted == "account" else " (08:18 타임아웃)"))
        for it_ in ev["items"]:
            parts.append(f"[{it_['status']}] {str(it_['flyer_id'])[:8]} {str(it_['note'])[:120]}")
        note = " · ".join(parts)
    link = next((str(r_.get("link") or "") for r_ in results if r_.get("link")), "")
    return {"status": status, "note": note[:1500], "link": link, "evidence": ev}


if __name__ == "__main__":
    if "--check" in sys.argv:
        print(json.dumps(check_session(), ensure_ascii=False))
