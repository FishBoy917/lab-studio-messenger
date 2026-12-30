# -*- coding: utf-8 -*-
"""mw_flyer_tistory.py — 전단지 캐비넷 v1.1 2차: 티스토리 자동 발행 (집 서버 로컬 Chrome · 정상 웹 에디터 · 비공식 API 0)

설계: reports/2026-12-30-전단지-캐비넷-v1.1-2차-설계서-v1.1.md §2 TS-1
연결: mw_routine_handlers.handle_flyer_tistory → run_tistory(db, now=ctx["now"]) · schedule_plan tistory-1300 (13:00)
      · mw_flyer_gate(G.run_gate · disclosure_a) · mw_flyer_store · mw_flyer_publish(ensure_assets · _dup_facts) · mw_flyer_hub(PAGES_BASE)

원칙 (P-14 · P-15 · 2차 v1.1):
  · 모든 조작은 집 서버(한국 IP) 로컬 Chrome 프로필 persistent context 에서만 — 클라우드/해외 IP 0 · 비공식 API 0.
  · 스위치 lab_settings['flyer.tistory_auto'] = {"v":1,"on":true} 일 때만 동작 — 없음/다름 → skipped(기본 OFF · 미검증 셀렉터 자동 무장 방지).
  · 로그인 세션 없음 → fail-closed: 아무것도 게시하지 않고 skipped("로그인 세션 없음").
  · 하루 1건(오늘 deliver_channel='tistory'·assigned_on=오늘 draft 1건) · **비공개 저장만** — 공개 발행 없음.
    · 비공개 저장은 posted 가 아니다 — sns_logs.status='pending' · evidence.visibility='private' · flyer_items.status 는 'ready' 유지(raw.tistory 기록).
    · 공개 전환·허브 카드 커밋·posted 기록은 공개 전환 카드(로그인 뒤)에서 한다.
  · 에디터 셀렉터(SELECTORS)는 2026-12-30 로그인 차단으로 미검증 — 로그인 뒤 첫 비공개 실측 성공 후 스위치를 켠다.
    단계별 실패는 예외 없이 {"ok": False, "reason": "selector:<단계>"} 반환.
  · 재게시 방지: publish 전 ⑴ sns_logs 에 같은 flyer_id 기록 존재 → skipped ⑵ 저널(STATE_DIR/flyer_journal/tistory-<id>.json) 존재 → skipped.
    저널은 publish 전에 만들고(stage publishing) 성공 확정 뒤에만 stage saved+url 로 바꾼다 — 실패(stage publish_failed) 때도 지우지 않는다(수동 확인 뒤 삭제).
  · 추가 비용 0 · LLM 0 · 새 표 0.
"""
from __future__ import annotations

import html
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from mw_core import KST, REPO_ROOT, STATE_DIR, lit, log

import mw_flyer_gate as G
import mw_flyer_hub as HUB
import mw_flyer_store as STORE

PROFILE_DIR = r"D:\LabStudio\chrome-tistory-profile"        # 집 서버 로컬 Chrome 프로필 (env 로 덮어쓰기 가능)
MANAGE_URL = "https://commadealnote.tistory.com/manage/newpost/?type=post"
LOGIN_MARK = "tistory.com/auth/login"
ARM_KEY = "flyer.tistory_auto"                               # 스위치 — {"v":1,"on":true} 일 때만 자동 발행 (기본 OFF)
TITLE_MAX = 100
SLOT_KEY = "tistory-1300"
CHANNEL = "commadealnote"
PLATFORM = "tistory"
# 2026-12-30 로그인 차단으로 미검증 — 로그인 뒤 첫 비공개 실측에서 확정할 셀렉터 (한 곳에만 모은다)
SELECTORS = {
    "title": "#post-title-inp",
    "editor": "#editorContainer [contenteditable='true']",
    "tag": "#tagText",
    "publish_layer": "#publish-layer-btn",
    "visibility_private": "input[name='visibility'][value='private']",
    "publish_submit": "#publish-btn",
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


def armed(db) -> bool:
    """스위치 lab_settings['flyer.tistory_auto'] — {"v":1,"on":true} 일 때만 True (없음/다름 → False · fail-closed)."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select value from public.lab_settings where key = " + lit(ARM_KEY) + " limit 1) t")
    rows = _rows(db, sql)
    v = rows[0].get("value") if rows else None
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = None
    return isinstance(v, dict) and v.get("v") == 1 and v.get("on") is True


def today_items(db, today: str) -> list:
    """오늘(KST) tistory 배정 draft 1건 — assigned_on=오늘 · deliver_channel='tistory' · status='draft'."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select * from public.flyer_items where deliver_channel = 'tistory' "
           "and assigned_on = " + lit(str(today)[:10]) + "::date and status = 'draft' "
           "order by created_at asc limit 1) t")
    return _rows(db, sql)


def already_saved(db, fid) -> bool:
    """같은 flyer_id 의 tistory 기록(sns_logs evidence.flyer_id) 존재 — 재게시 방지."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select id::text as id, status from public.sns_logs where platform = 'tistory' "
           "and evidence->>'flyer_id' = " + lit(str(fid)) + " limit 1) t")
    return bool(_rows(db, sql))


def _dot_date(value) -> str:
    return str(value or "").strip()[:10].replace("-", ".")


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
    card = str(item.get("card_path") or "").strip().lstrip("/") or ("hub-img/affiliate/" + slug + "-info-card.png")
    img_url = str(HUB.PAGES_BASE).rstrip("/") + "/" + card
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


# ---------------------------------------------------------------- 로컬 Chrome 세션 확인 (읽기만)
def check_session(profile_dir=None, *, timeout_ms: int = 30000, headless: bool = True) -> dict:
    """집 서버 로컬 Chrome 프로필로 티스토리 에디터 주소를 1회 열어 로그인 상태만 본다(글 작성 0).
    로그인 페이지로 보내지면 {"ok": False, "reason": "login_required"}. playwright 없음/실패도 예외 없이 ok False.
    컨텍스트는 finally 에서 반드시 닫는다(프로필 잠금 해제)."""
    pdir = _profile_dir(profile_dir)
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001 - 미설치 환경(자체점검 등)에서 예외 던지지 않는다
        return {"ok": False, "url": "", "reason": "playwright_missing"}
    try:
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                pdir, channel="chrome", headless=bool(headless), locale="ko-KR",
                viewport={"width": 1280, "height": 900}, args=["--no-first-run"])
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(MANAGE_URL, timeout=timeout_ms, wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                url = str(page.url or "")
                logged_in = (LOGIN_MARK not in url) and ("tistory.com" in url)
                return {"ok": logged_in, "url": url, "reason": "" if logged_in else "login_required"}
            finally:
                ctx.close()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "url": "", "reason": "launch_failed:" + str(e)[:120]}


# ---------------------------------------------------------------- 에디터 자동 입력 (정상 웹 에디터 · 비공개 저장)
def publish_tistory(draft: dict, item: dict, *, profile_dir=None, headless: bool = True, timeout_ms: int = 30000) -> dict:
    """티스토리 웹 에디터에 제목·본문(HTML)·태그를 넣고 **비공개**로 저장한다. 비공식 API 0 · 클라우드 0.
    셀렉터 미검증(로그인 차단) — 단계별 실패는 예외 없이 {"ok": False, "reason": "selector:<단계>"}."""
    draft = draft if isinstance(draft, dict) else {}
    pdir = _profile_dir(profile_dir)
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        return {"ok": False, "url": "", "reason": "playwright_missing"}
    url = ""
    try:
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                pdir, channel="chrome", headless=bool(headless), locale="ko-KR",
                viewport={"width": 1280, "height": 900}, args=["--no-first-run"])
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(MANAGE_URL, timeout=timeout_ms, wait_until="domcontentloaded")
                if LOGIN_MARK in str(page.url or ""):
                    return {"ok": False, "url": str(page.url), "reason": "login_required"}
                try:                                     # ① 제목
                    page.wait_for_selector(SELECTORS["title"], timeout=timeout_ms)
                    page.fill(SELECTORS["title"], str(draft.get("title") or ""))
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "url": str(page.url), "reason": "selector:title:" + str(e)[:100]}
                try:                                     # ② 본문 — contenteditable 에 HTML 삽입
                    page.click(SELECTORS["editor"], timeout=timeout_ms)
                    page.evaluate(
                        "(html) => { document.execCommand('insertHTML', false, html); }",
                        str(draft.get("body_html") or ""))
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "url": str(page.url), "reason": "selector:editor:" + str(e)[:100]}
                try:                                     # ③ 태그 (있으면)
                    tags = [str(t).strip() for t in (draft.get("tags") or []) if str(t).strip()]
                    if tags:
                        page.click(SELECTORS["tag"], timeout=timeout_ms)
                        for t in tags:
                            page.keyboard.type(t)
                            page.keyboard.press("Enter")
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "url": str(page.url), "reason": "selector:tag:" + str(e)[:100]}
                try:                                     # ④ 완료 → 비공개 선택 → 저장
                    page.click(SELECTORS["publish_layer"], timeout=timeout_ms)
                    page.wait_for_selector(SELECTORS["visibility_private"], timeout=timeout_ms)
                    page.check(SELECTORS["visibility_private"])
                    page.click(SELECTORS["publish_submit"], timeout=timeout_ms)
                    page.wait_for_timeout(2500)
                    url = str(page.url or "")
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "url": str(page.url), "reason": "selector:publish:" + str(e)[:100]}
                return {"ok": True, "url": url, "reason": ""}
            finally:
                ctx.close()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "url": url, "reason": "launch_failed:" + str(e)[:120]}


# ---------------------------------------------------------------- 기록 (sns_logs platform=tistory · pending · visibility=private)
def _insert_sns_log(db, item: dict, draft: dict, url: str):
    fid = str(item.get("id") or "")
    ev = {"flyer_id": fid, "hub_slug": str(item.get("hub_slug") or ""), "channel": CHANNEL,
          "content_type": "flyer", "via": "local_chrome_editor", "visibility": "private"}
    sql = ("insert into public.sns_logs (source, slot_key, channel, platform, kind, topic, body, link_url, status, "
           "posted_url, evidence) values ('flyer', " + lit(SLOT_KEY) + ", " + lit(CHANNEL) + ", " + lit(PLATFORM)
           + ", 'ad', " + lit(str(draft.get("title") or "")[:300]) + ", " + lit(str(draft.get("body_html") or "")[:4000])
           + ", " + lit(str(item.get("tracking_url") or "")[:500]) + ", 'pending', " + lit(str(url or "")[:500])
           + ", " + lit(json.dumps(ev, ensure_ascii=False)) + "::jsonb) returning id::text as id")
    rows = db.q(sql)
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return str(rows[0].get("id") or "")
    return ""


# ---------------------------------------------------------------- 1회 실행 (tistory-1300 · 13:00)
def run_tistory(db, *, now=None, repo_root=None, profile_dir=None, check_func=None, publish_func=None) -> dict:
    """오늘 tistory 배정 draft 1건 → 스위치 → 세션 확인 → (없으면 skipped · 게시 0) → 게이트 → 자산 → 중복/저널 확인
    → 비공개 저장 → sns_logs(pending · visibility=private) → flyer_items.raw.tistory 기록 (posted 아님 · 상태 ready 유지).
    예외 없이 status 반환."""
    now = _as_kst(now)
    today = now.date().isoformat()
    repo_root = Path(str(repo_root or REPO_ROOT))
    ev = {"date": today, "flyer_id": "", "slug": "", "session": {}, "stage": "", "gate": {}, "assets": {},
          "publish": {}, "sns_log_id": "", "armed": None}
    items = today_items(db, today)
    if not items:
        return {"status": "skipped", "note": "티스토리 자동 발행 — 오늘 tistory 배정 0건", "link": "", "evidence": ev}
    item = items[0]
    fid = str(item.get("id") or "")
    ev["flyer_id"] = fid
    ev["slug"] = str(item.get("hub_slug") or "")

    # ⓪ 스위치 (기본 OFF · 미검증 셀렉터 자동 무장 방지) — 첫 비공개 실측 성공 후에만 ON
    ev["armed"] = armed(db)
    if not ev["armed"]:
        note = "티스토리 자동 발행 — 스위치 flyer.tistory_auto 없음(기본 OFF · 첫 비공개 실측 뒤 ON)"
        log("INFO", "[티스토리] " + note[:160])
        return {"status": "skipped", "note": note, "link": "", "evidence": ev}

    sess = check_func(profile_dir) if check_func else check_session(profile_dir)
    ev["session"] = sess if isinstance(sess, dict) else {}
    if not ev["session"].get("ok"):
        note = "티스토리 자동 발행 — 로그인 세션 없음 · 집 서버 크롬 프로필에서 1회 로그인 필요(외부 게시 0)"
        log("INFO", "[티스토리] " + note[:160])
        return {"status": "skipped", "note": note, "link": "", "evidence": ev}

    # ① 게이트(G-01~G-11 · G-12 본문 500자는 Threads 전용이라 draft=None) → save_gate(통과=ready · 실패=blocked)
    from mw_flyer_publish import _dup_facts, ensure_assets
    ev["stage"] = "gate"
    try:
        dup = _dup_facts(db, item, repo_root)
        report = G.run_gate(item, today=now.date(), dup=dup, draft=None)
    except Exception as e:  # noqa: BLE001
        return {"status": "partial", "note": "티스토리 — 게이트 오류: " + str(e)[:120], "link": "", "evidence": ev}
    STORE.save_gate(db, fid, report)
    ev["gate"] = {"ok": bool(report.get("ok")), "reason": str(report.get("blocked_reason") or "")[:120]}
    if not report.get("ok"):
        return {"status": "skipped", "note": "티스토리 — 게이트 차단: " + str(report.get("blocked_reason") or "gate_failed")[:120],
                "link": "", "evidence": ev}

    # ② 카드 PNG·원본 자산 커밋
    ev["stage"] = "assets"
    fresh = STORE.get(db, fid) or item
    a = ensure_assets(db, fresh, repo_root, today=now.date())
    ev["assets"] = {"ok": bool(a.get("ok")), "skipped": bool(a.get("skipped")), "reason": str(a.get("reason") or "")[:120]}
    if not a.get("ok"):
        return {"status": "partial", "note": "티스토리 — 자산 준비 실패: " + str(a.get("reason") or "")[:120],
                "link": "", "evidence": ev}

    # ③ 재게시 방지 — sns_logs 기존 기록 · 저널(파일) 확인
    ev["stage"] = "guard"
    if already_saved(db, fid):
        return {"status": "skipped", "note": "티스토리 — 이미 기록 있음(재게시 안 함)", "link": "", "evidence": ev}
    jp = _journal_path(fid)
    if jp.exists():
        return {"status": "skipped", "note": "티스토리 — 저널 존재(재게시 방지 · 수동 확인)", "link": "", "evidence": ev}

    # ④ 글 초안 → 비공개 저장 (저널 먼저 기록)
    fresh = STORE.get(db, fid) or fresh
    draft = compose_tistory(fresh, today=now.date())
    ev["stage"] = "publish"
    try:
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps({"flyer_id": fid, "stage": "publishing", "at": now.isoformat(timespec="seconds")},
                                 ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    res = publish_func(draft, fresh) if publish_func else publish_tistory(draft, fresh, profile_dir=profile_dir)
    res = res if isinstance(res, dict) else {}
    ev["publish"] = {"ok": bool(res.get("ok")), "url": str(res.get("url") or "")[:300], "reason": str(res.get("reason") or "")[:160]}
    if not res.get("ok"):
        STORE.set_fields(db, fid, {"last_error": ("tistory:" + str(res.get("reason") or "publish_failed"))[:500]},
                         expect_statuses=("ready", "partial"))
        try:
            # 성공이 확정되기 전에는 저널을 지우지 않는다 — 실패 표시만 남김(재게시 방지 · 수동 확인 뒤 삭제)
            jp.write_text(json.dumps({"flyer_id": fid, "stage": "publish_failed",
                                      "reason": str(res.get("reason") or "")[:200],
                                      "at": now.isoformat(timespec="seconds")}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return {"status": "partial", "note": "티스토리 자동 발행 실패 — " + str(res.get("reason") or "publish_failed")[:120],
                "link": "", "evidence": ev}
    url = str(res.get("url") or "")
    try:
        jp.write_text(json.dumps({"flyer_id": fid, "stage": "saved", "url": url,
                                  "at": now.isoformat(timespec="seconds")}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass

    # ⑤ sns_logs 기록 — status 'pending' · evidence.visibility 'private' (posted 아님 · 7:3 posted 집계 제외)
    ev["stage"] = "record"
    sns_id = _insert_sns_log(db, fresh, draft, url)
    ev["sns_log_id"] = sns_id
    if not sns_id:
        STORE.set_fields(db, fid, {"last_error": "tistory:sns_log_failed"}, expect_statuses=("ready", "partial"))
        return {"status": "partial", "note": "티스토리 — 비공개 저장됨 · sns_logs 기록 실패(저널 남음 · 수동 확인)", "link": url, "evidence": ev}

    # ⑥ flyer_items — 상태는 'ready' 유지(posted 아님) · raw.tistory 에 비공개 저장 정보만 기록
    raw = fresh.get("raw") if isinstance(fresh.get("raw"), dict) else {}
    raw2 = dict(raw)
    raw2["tistory"] = {"visibility": "private", "url": url, "saved_at": now.isoformat(timespec="seconds"), "sns_log_id": sns_id}
    STORE.set_fields(db, fid, {"raw": raw2}, expect_statuses=("ready", "partial"))
    ev["stage"] = "saved_private"
    note = "티스토리 자동 발행 — 비공개 저장 1건(공개 전환 전 · posted 아님)" + ((" · " + url[:120]) if url else "")
    log("INFO", note[:200])
    return {"status": "done", "note": note[:1500], "link": url, "evidence": ev}


if __name__ == "__main__":
    if "--check" in sys.argv:
        print(json.dumps(check_session(), ensure_ascii=False))
