# -*- coding: utf-8 -*-
"""mw_flyer_publish.py — 전단지 제휴 3차: Threads 게시 · 7:3 큐 · 재시도/재개(flyer_tick) (2026-12-29 FP-3)

설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md §5-3 · §5-4 · §5-5
연결: mw_routine_handlers.handle_flyer_daily / handle_flyer_expire / handle_flyer_tick
      · mw_meta_api.publish_threads_image / publish_threads_video / threads_first_comment /
        threads_find_own_reply / threads_recent_posts
      · mw_flyer_gate(regate G-13) · mw_flyer_store(상태·RPC) · mw_flyer_hub(자산·카드 커밋·제거) ·
        mw_sns.log_flyer_post(중복 0) · mw_messages.insert_reply(알림)

원칙
  · 게시는 항상 claim_token fencing: flyer_ad_claim RPC 로만 posting 이 되고, 모든 후속 UPDATE 는 claim_token 조건.
  · 게시 직전 G-13 재게이트(오늘 날짜 · row_hash · dup) → 실패하면 게시하지 않는다(blocked/draft).
    저장 row_hash 가 비어 있으면 fail-closed(row_hash_missing · draft 로 돌려 재게이트).
  · 게시 성공 → 저널 파일 → flyer_ad_record RPC(partial · pending_card · sns_logs) → 허브 카드 커밋 → posted.
  · 본문만 성공하고 첫 댓글·기록·카드가 남으면 partial — "게시 완료"로 부르지 않는다. 본문 재게시 절대 금지.
  · 2026-12-30 FL — 대표님 결정(11:46 KST) 전단지 Threads 본문 규칙 전환: 첫 댓글 링크 분리 → **첫 줄 대가성 고지 유지 +
    본문 맨 끝 줄 제휴 링크 1개 직접 표시**(글당 링크 최대 1개 · 같은 링크 도포 0 · 첫 댓글 없음).
    compose_post() 의 first_comment 는 빈 값이고, 게시 시 mw_meta_api.publish_threads_image/video 에 allow_body_link=True 를 넘긴다.
    기존 방식으로 이미 게시된 글(first_comment_ok=false 부분 실패 행)의 복구 경로(_retry_first_comments)만 그대로 남는다.
  · 2026-12-30 v1.1 — Threads A @alzzajikgu(commafinds) · B @comma.seat(comma) 두 계정 — 행의 account 를 그대로 쓴다(flyer_items.account CHECK in (commafinds,comma)).
    run_daily 는 배정(deliver_channel in threads_a·threads_b)된 draft 만 게이트하고 계정당 하루 2건까지 게시한다(flyer_ad_claim RPC 가 계정별로 재확인).
    hub 외 다른 플랫폼 게시 호출 0(이 파일에 그 문자열 없음).
  · manual_confirm 스위치(lab_settings 'flyer.publish_auto' {"v":1,"auto":true}) — 기본 ON(확인 필요).
    사람이 눈으로 확인한 뒤 스위치를 켜기 전에는 게시하지 않는다(준비까지만: 게이트·카드·자산 커밋 · ready 유지).
  · 추가 비용 0 · LLM 0.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mw_core import KST, REPO_ROOT, STATE_DIR, UA, lit, log
from mw_messages import insert_reply

import mw_flyer_card as CARD
import mw_flyer_gate as G
import mw_flyer_hub as HUB
import mw_flyer_store as STORE
import mw_meta_api as MA
import mw_sns as SNS

ACCOUNT = "commafinds"                 # 기본 계정 @alzzajikgu — flyer_items.account CHECK ('commafinds','comma')
ACCOUNTS = ("commafinds", "comma")     # 2026-12-30 v1.1 — Threads A @alzzajikgu · B @comma.seat
PUBLISH_PER_ACCOUNT = 2                # 2026-12-30 v1.1 — 계정당 하루 2건(claim RPC 가 계정별 상한 2 재확인)
# 2027-01-02 C-2 — flyer_daily 시간 예산: 슬롯 07:45~08:25 안에서 시작한 실행은 08:22(마감 08:25 − 3분)을 넘기면
#   남은 ready 건을 건드리지 않고 partial + "미처리 N건 → flyer_tick 인계" 로 끝낸다(건별 account·stage·elapsed_s 기록).
DAILY_SLOT_START_MIN = 7 * 60 + 45     # 07:45
DAILY_SLOT_END_MIN = 8 * 60 + 25       # 08:25
DAILY_DEADLINE_HOUR_MIN = 8 * 60 + 22  # 08:22
MAX_BODY = 500                         # Threads 본문 상한
MAX_HASHTAGS = 3                       # #광고 포함
PUBLISH_SWITCH_KEY = "flyer.publish_auto"   # lab_settings — {"v":1,"auto":true} 일 때만 자동 게시(없으면 확인 대기)
PUBLISH_SWITCH_V = 1
BODY_RETRY_MINUTES = (5, 15)           # 본문 게시 실패 1회 → 5분 · 2회 → 15분 · 3회 → blocked(중단)
MAX_BODY_ATTEMPTS = 3
FIRST_COMMENT_MAX_ATTEMPTS = 2         # 첫 댓글 초기 1 + 재시도 1 — 2회 실패 뒤 수동 복구 절차(§5-3)
STALE_CLAIM_MINUTES = 15
JOURNAL_MIN_AGE_SECONDS = 60

PERMANENT_MEDIA_REASONS = ("media_host_not_allowed", "media_sha256_mismatch", "official_poster_missing",
                           "partner_unknown", "no_official_media")


# ---------------------------------------------------------------- 작은 도우미
def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _acct(row) -> str:
    """행의 Threads 계정 — account in ('commafinds','comma') · 모르면 기본 commafinds(fail-safe).
    2026-12-30 v1.1 — Threads A @alzzajikgu(commafinds) · B @comma.seat(comma)."""
    value = str((row or {}).get("account") or "").strip()
    return value if value in ACCOUNTS else ACCOUNT


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _parse_dt(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _eligible_now(row: dict, now) -> bool:
    """next_attempt_at 이 없는 행 또는 지난 행만 — 본문 실패 백오프(5분→15분) 동안은 건너뛴다."""
    nxt = _parse_dt((row or {}).get("next_attempt_at"))
    return nxt is None or nxt <= now


def _pages_url(rel_path) -> str:
    return str(HUB.PAGES_BASE).rstrip("/") + "/" + str(rel_path or "").lstrip("/")


def media_dir() -> Path:
    env = os.environ.get("FLYER_MEDIA_DIR", "").strip()
    return Path(env) if env else (STATE_DIR / "flyer_media")


def journal_dir() -> Path:
    env = os.environ.get("FLYER_JOURNAL_DIR", "").strip()
    return Path(env) if env else (STATE_DIR / "flyer_journal")


# ---------------------------------------------------------------- 게시 스위치 (manual_confirm 기본 ON)
def auto_publish(db) -> bool:
    """lab_settings 'flyer.publish_auto' — {"v":1,"auto":true} 일 때만 True.
    없음 · 다른 모양 · db 오류 → False (manual_confirm 대기 · fail-closed) — 사람이 눈으로 확인한 뒤 켠다."""
    try:
        rows = db.q("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                    "select value from public.lab_settings where key = " + lit(PUBLISH_SWITCH_KEY) + " limit 1) t")
        data = rows[0].get("rows") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
        if isinstance(data, str):
            data = json.loads(data)
        if not isinstance(data, list) or not data:
            return False
        value = data[0].get("value")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return False
        return isinstance(value, dict) and value.get("v") == PUBLISH_SWITCH_V and value.get("auto") is True
    except Exception:  # noqa: BLE001 - 못 읽으면 확인 대기(fail-closed)
        return False


def set_auto_publish(db, auto: bool) -> bool:
    """스위치 켜기/끄기 — 사람 눈 확인 뒤 전환용. {'v':1,'auto':bool} 로 저장한다."""
    value = json.dumps({"v": PUBLISH_SWITCH_V, "auto": bool(auto)}, ensure_ascii=False)
    sql = ("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
           + lit(PUBLISH_SWITCH_KEY) + ", " + lit(value) + "::jsonb, now(), 'worker:flyer') "
           "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by "
           "returning key")
    try:
        rows = db.q(sql)
        return bool(isinstance(rows, list) and rows)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[전단지] 게시 스위치 저장 실패: {str(error)[:120]}")
        return False


# ---------------------------------------------------------------- 본문 · 첫 댓글 조립 (정본 A/B)
def _dot_date(value) -> str:
    return str(value or "").strip()[:10].replace("-", ".")


def _hashtags(item: dict, today=None) -> str:
    """해시태그 ≤ 3(#광고 포함) — 계절 + 제휴사 라벨. 전부 item 값에서 나온다."""
    tags = ["#광고"]
    season_tags = item.get("season_tags") or []
    if isinstance(season_tags, str):
        season_tags = [season_tags]
    cur = G.season_of(today)
    chosen = cur if cur in season_tags else (season_tags[0] if season_tags else "")
    kr = G.SEASON_KR.get(str(chosen or ""))
    if kr:
        tags.append("#" + kr)
    label = re.sub(r"[^0-9A-Za-z가-힣]", "", str(item.get("platform_label") or ""))
    if label and len(tags) < MAX_HASHTAGS:
        tags.append("#" + label[:20])
    return " ".join(tags[:MAX_HASHTAGS])


# ---------------------------------------------------------------- 2027-01-02 ZC — 전단지 제목 공식 (대표님 확정 · 마크·뮤즈 합의)
#   `[시설] [N%할인] [가격대] + 본문 링크 확인📌` — 예: `[대구 아쿠아리움 입장권] 27%할인 1만원대 본문 링크 확인📌 (~2027.01.31)`
#   · 할인율은 item.discount_pct(실측)만, 가격대는 item.price 에서 계산한다 — 없는 숫자를 지어내지 않는다.
#   · 벤치마크(민동·강동리조트)의 `고정댓글 확인📌` 는 유튜브 고정댓글이 있는 채널 기준이다. 우리 전단지는
#     2026-12-30 FL 확정(첫 댓글 폐지 · 본문 맨 끝 제휴 링크 직접 표시)으로 고정댓글이 없으므로
#     같은 자리 안내 문구를 `본문 링크 확인📌` 로 쓴다(없는 고정댓글을 안내하지 않는다).
#   · 할인 종료·기간 만료 시 제목을 수정한다(제목 끝 괄호 `(~마감일)` 유지). 제휴 고지는 본문 첫 줄 정본 A ·
#     고정댓글(첫 댓글)을 다시 쓰는 채널은 고정댓글에도 제휴 고지 문구를 반드시 함께 넣는다.
FLYER_TITLE_TAIL = "본문 링크 확인📌"
FLYER_TITLE_FORMULA_RULE = "[시설] [N%할인] [가격대] + " + FLYER_TITLE_TAIL
_TITLE_TAIL_PAREN_RE = re.compile(r"\s*[(（][^()（）]*(?:~|까지|1박|\d[\d,]*원)[^()（）]*[)）]\s*$")


def flyer_price_band(price) -> str:
    """가격대 문구 — 내림 구간(예: 19600→'1만원대' · 347900→'34만원대' · 9500→'9천원대' · 0→'무료')."""
    try:
        value = int(float(price))
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return "무료"
    if value < 10000:
        return str(max(1, value // 1000)) + "천원대"
    return str(value // 10000) + "만원대"


def flyer_title_formula(item: dict) -> str:
    """전단지 제목 공식 문자열(순수 함수 · 항목 필드만) — `[시설] N%할인 가격대 본문 링크 확인📌 (~마감)`.
    제목 끝 괄호(마감일·1박 가격)는 괄호째 뒤로 옮기고, 할인율·가격이 없으면 그 조각을 뺀다."""
    item = item if isinstance(item, dict) else {}
    raw = " ".join(str(item.get("title") or "").split())
    m = _TITLE_TAIL_PAREN_RE.search(raw)
    tail = (" " + m.group(0).strip()) if m else ""
    name = (raw[:m.start()] if m else raw).strip()
    try:
        pct = int(item.get("discount_pct") or 0)
    except (TypeError, ValueError):
        pct = 0
    parts = (["[" + name + "]"] if name else [])
    if pct > 0:
        parts.append(str(pct) + "%할인")
    band = flyer_price_band(item.get("price"))
    if band:
        parts.append(band)
    parts.append(FLYER_TITLE_TAIL)
    return (" ".join(parts) + tail).strip()


def compose_body(item: dict, today=None) -> str:
    """본문 템플릿(설계서 §5-3 · 2026-12-30 FL) — 첫 줄 정본 A · 한 줄 소개 · ✔ body_facts · 기준일 · #광고 해시태그 ·
    맨 끝 줄 제휴 링크 1개(tracking_url) 직접 표시.
    500자 이내(초과하면 뒤 사실부터 뺀다 · 1줄도 넘으면 그대로 돌려 G-12 가 막는다). 본문 링크는 이 한 개뿐이다."""
    item = item if isinstance(item, dict) else {}
    canon_a = G.disclosure_a(item.get("partner"))
    facts = [str(x).strip() for x in (item.get("body_facts") or []) if str(x).strip()]
    title = str(item.get("title") or "").strip()
    reason = str(item.get("season_reason") or "").strip()
    intro = (title + (" — " + reason if reason else "")) if title else reason
    tail = f"가격·재고는 {_dot_date(item.get('as_of'))} 기준이니 결제 전에 확인하세요."
    tags = _hashtags(item, today)
    link = str(item.get("tracking_url") or "").strip()

    def build(fl):
        lines = [canon_a, "", intro]
        if fl:
            lines.append("")
            lines.extend(["✔ " + x for x in fl])
        lines.extend(["", tail, "", tags])
        if link:
            lines.extend(["", link])          # 2026-12-30 FL — 본문 맨 끝 줄 제휴 링크 1개 직접 표시
        return "\n".join(lines).strip()

    used = []
    for x in facts:
        if len(build(used + [x])) <= MAX_BODY:
            used.append(x)
        else:
            break
    if not used and facts:
        used = [facts[0]]
    return build(used)


def compose_post(item: dict, today=None) -> dict:
    """{"body": 본문(첫 줄 대가성 고지 + 맨 끝 제휴 링크 1개), "first_comment": ""} — 2026-12-30 FL.
    본문 링크 1개 직접 표시 전환으로 첫 댓글 링크 분리 폐지(첫 댓글 없음 · 같은 링크 도배 0).
    first_comment 키는 빈 값으로 남겨 기존 호출·기록 경로 모양을 그대로 유지한다."""
    item = item if isinstance(item, dict) else {}
    return {"body": compose_body(item, today=today), "first_comment": ""}


# ---------------------------------------------------------------- 공식 원본 다운로드 → 카드·자산 커밋
def _http_get_bytes(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _download(url: str, dest: Path, *, opener=None, timeout: int = 60) -> dict:
    fn = opener or _http_get_bytes
    try:
        data = fn(url, timeout) if opener is None else fn(url)
    except Exception as error:  # noqa: BLE001 - 네트워크 오류는 실패로
        return {"ok": False, "error": f"{type(error).__name__}: {str(error)[:160]}"}
    if not data:
        return {"ok": False, "error": "empty_body"}
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return {"ok": True, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def fetch_official_media(item: dict, *, opener=None) -> dict:
    """official_media_url 공식 원본을 media_dir 로 내려받는다 — 호스트 허용목록(G-03) + media_sha256 대조.
    영상(video)이면 official_media_url = 영상(.mp4) · 카드용 공식 대표 이미지(postar)는 raw.poster_url 에서(없으면 official_poster_missing)."""
    item = item if isinstance(item, dict) else {}
    partner = str(item.get("partner") or "").strip()
    spec = G.PARTNERS.get(partner)
    if not spec:
        return {"ok": False, "reason": "partner_unknown"}
    mtype = str(item.get("official_media_type") or "").strip()
    slug = str(item.get("hub_slug") or "").strip()
    url = str(item.get("official_media_url") or "").strip()
    if not url:
        return {"ok": False, "reason": "no_official_media"}
    if not G.host_allowed(url, spec["hosts"]):
        return {"ok": False, "reason": "media_host_not_allowed"}
    out_dir = media_dir()
    want_sha = str(item.get("media_sha256") or "").lower()
    if mtype == "video":
        video_path = out_dir / (slug + "-official-1.mp4")
        got = _download(url, video_path, opener=opener)
        if not got.get("ok"):
            return {"ok": False, "reason": "media_download_failed", "detail": got.get("error")}
        if want_sha != got["sha256"]:
            return {"ok": False, "reason": "media_sha256_mismatch"}
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        poster_url = str(raw.get("poster_url") or raw.get("official_poster_url") or "").strip()
        if not poster_url:
            return {"ok": False, "reason": "official_poster_missing"}
        if not G.host_allowed(poster_url, spec["hosts"]):
            return {"ok": False, "reason": "media_host_not_allowed"}
        poster_path = out_dir / (slug + "-official-poster.jpg")
        pg = _download(poster_url, poster_path, opener=opener)
        if not pg.get("ok"):
            return {"ok": False, "reason": "official_poster_missing", "detail": pg.get("error")}
        return {"ok": True, "image_path": str(poster_path), "media_path": str(video_path), "sha256": got["sha256"]}
    image_path = out_dir / (slug + "-official-1.jpg")
    got = _download(url, image_path, opener=opener)
    if not got.get("ok"):
        return {"ok": False, "reason": "media_download_failed", "detail": got.get("error")}
    if want_sha and want_sha != got["sha256"]:
        return {"ok": False, "reason": "media_sha256_mismatch"}
    if not want_sha:
        return {"ok": False, "reason": "media_sha256_mismatch"}
    return {"ok": True, "image_path": str(image_path), "media_path": str(image_path), "sha256": got["sha256"]}


def ensure_assets(db, item: dict, repo_root, *, today=None, opener=None, font_dir=None) -> dict:
    """hub_state 가 none 이면 공식 원본 다운로드 → 카드 PNG·원본 사본 커밋(hub.commit_assets) → assets_committed.
    이미 assets_committed 이상이면 그대로 통과(멱등). 정책 사유(호스트·해시·포스터 없음)는 blocked · 일시 실패는 ready 유지."""
    item = item if isinstance(item, dict) else {}
    hs = str(item.get("hub_state") or "none")
    if hs in ("assets_committed", "pending_card", "committed", "pending_remove", "removed"):
        return {"ok": True, "skipped": True, "hub_state": hs}
    fetched = fetch_official_media(item, opener=opener)
    if not fetched.get("ok"):
        reason = str(fetched.get("reason") or "media_download_failed")
        if reason in PERMANENT_MEDIA_REASONS:
            STORE.mark_blocked(db, item.get("id"), reason)
            return {"ok": False, "reason": reason, "blocked": True}
        STORE.set_fields(db, item.get("id"), {"last_error": ("media:" + reason)[:500]},
                         expect_statuses=("ready", "draft"))
        return {"ok": False, "reason": reason, "blocked": False}
    res = HUB.commit_assets(db, repo_root, item, fetched["image_path"],
                            official_media_path=fetched["media_path"], font_dir=font_dir)
    if not res.get("ok"):
        STORE.set_fields(db, item.get("id"), {"last_error": ("assets:" + str(res.get("reason") or "failed"))[:500]},
                         expect_statuses=("ready",))
        return {"ok": False, "reason": str(res.get("reason") or "assets_failed"), "blocked": False}
    return {"ok": True, "commit": str(res.get("commit") or ""), "card_rel": res.get("card_rel") or "",
            "media_rel": res.get("media_rel") or ""}


# ---------------------------------------------------------------- 중복 사실 (G-08 dup — DB + hub-partners.json)
def _dup_facts(db, item: dict, repo_root) -> dict:
    base = STORE.find_dup_facts(db, dedupe_key=str(item.get("dedupe_key") or ""),
                                tracking_url=str(item.get("tracking_url") or ""),
                                hub_slug=str(item.get("hub_slug") or ""),
                                title=str(item.get("title") or ""),
                                exclude_id=str(item.get("id") or ""))
    try:
        return HUB.merge_dup_facts(base, item, repo_root)
    except Exception:  # noqa: BLE001 - hub 파일을 못 읽으면 DB 사실만으로(빠지면 G-08 fail-closed)
        return base


# ---------------------------------------------------------------- 저널 (게시 성공 뒤 DB 기록 실패 대비)
def _journal_path(flyer_id) -> Path:
    return journal_dir() / (str(flyer_id) + ".json")


def _write_journal(flyer_id, payload: dict) -> str:
    d = journal_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = _journal_path(flyer_id)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, p)
    return str(p)


def _journal_done(p: Path) -> None:
    try:
        os.replace(str(p), str(p) + ".done")
    except OSError:
        pass


# ---------------------------------------------------------------- 알림 (항목당 1회)
def _alert_once(db, flyer_id, key: str, text: str) -> bool:
    row = STORE.get(db, flyer_id) or {}
    marker = "alerted:" + key
    if marker in str(row.get("last_error") or ""):
        return False
    try:
        insert_reply(db, "ruda", text, None)
    except Exception as error:  # noqa: BLE001 - 알림 실패가 본 흐름을 막지 않는다
        log("WARN", f"[전단지] 알림 실패: {str(error)[:120]}")
        return False
    STORE.set_fields(db, flyer_id, {"last_error": (str(row.get("last_error") or "") + " " + marker).strip()[:500]})
    return True


# ---------------------------------------------------------------- 게시 1건 (regate → 자산 → claim → 게시 → 기록 → 카드)
def publish_ready(db, row: dict, *, now=None, repo_root=None, claimed_by: str = "flyer_tick") -> dict:
    """ready/queued 1건 게시 시도.
    반환 {ok, stage: posted|partial|queued|blocked|draft|body_failed|record_failed|assets_failed|claim_failed|invalid, reason, flyer_id, posted_url, first_comment_ok}."""
    now = _as_kst(now)
    today = now.date()
    repo_root = Path(str(repo_root or REPO_ROOT))
    fid = str((row or {}).get("id") or "")
    if not fid:
        return {"ok": False, "stage": "invalid", "reason": "missing_id"}
    item = STORE.get(db, fid) or dict(row or {})
    acct = _acct(item)                    # 2026-12-30 v1.1 — 행의 계정(Threads A/B)
    post = compose_post(item, today=today)
    dup = _dup_facts(db, item, repo_root)
    rg = G.regate(item, stored_row_hash=str(item.get("row_hash") or ""), today=today, dup=dup, draft=post)
    if not rg.get("ok"):
        code = str(rg.get("code") or "blocked")
        action = str(rg.get("action") or "blocked")
        if action == "draft":
            STORE.transition(db, fid, "draft", from_statuses=("ready", "queued"),
                             fields={"last_error": ("regate:" + code)[:500]})
        else:
            STORE.mark_blocked(db, fid, code, report=rg.get("report"))
        return {"ok": False, "stage": action, "reason": code, "flyer_id": fid}
    # 이전 본문 실패 뒤 재시도 — "게시됐는지 모르는" 실패(네트워크 타임아웃 등)면 최근 글을 먼저 확인해 중복 게시 0
    if int(item.get("publish_attempts") or 0) > 0:
        recent = MA.threads_recent_posts(acct, limit=20)
        if not isinstance(recent, dict) or not recent.get("ok"):
            return {"ok": False, "stage": "claim_failed", "reason": "recent_posts_unavailable", "flyer_id": fid}
        found = _match_recent(recent.get("posts") or [], post["body"])
        if found:
            STORE.set_fields(db, fid, {"status": "partial",
                                       "posted_url": str(found.get("permalink") or ""),
                                       "posted_media_id": str(found.get("id") or ""),
                                       "claimed_at": None, "claimed_by": "",
                                       "publish_attempts": 0, "next_attempt_at": None,
                                       "last_error": "recovered_recent_post"})
            _fill_after_duplicate_recovery(db, now, repo_root, today, fid, {})
            fresh = STORE.get(db, fid) or item
            return {"ok": True, "stage": "posted" if str(fresh.get("status")) == "posted" else "partial",
                    "reason": "recovered_recent_post", "flyer_id": fid, "recovered": True,
                    "posted_url": str(found.get("permalink") or ""),
                    "first_comment_ok": bool(fresh.get("first_comment_ok"))}
    # 2026-12-31 DF — 자산(카드·영상) 제작 전에 flyer_ad_claim dry 확인 — 막히면(7_3_wait·daily_cap) 자산 0건으로 즉시 보류
    pv = STORE.claim_preview(db, acct)
    if not pv.get("ok"):
        reason = str(pv.get("reason") or pv.get("queue_reason") or "claim_blocked")
        if reason in STORE.QUEUE_REASONS:
            STORE.mark_queued(db, fid, reason)
            return {"ok": False, "stage": "queued", "reason": reason, "flyer_id": fid, "queued": True}
        return {"ok": False, "stage": "claim_failed", "reason": reason, "flyer_id": fid}
    a = ensure_assets(db, item, repo_root, today=today)
    if not a.get("ok"):
        return {"ok": False, "stage": "assets_failed", "reason": str(a.get("reason") or ""), "flyer_id": fid}
    item = STORE.get(db, fid) or item
    c = STORE.claim(db, fid, claimed_by=claimed_by)
    if not c.get("ok"):
        return {"ok": False, "stage": "queued" if c.get("queued") else "claim_failed",
                "reason": str(c.get("queue_reason") or c.get("reason") or ""), "flyer_id": fid,
                "queued": bool(c.get("queued"))}
    token = str(c.get("claim_token") or "")
    if not token:
        return {"ok": False, "stage": "claim_failed", "reason": "no_claim_token", "flyer_id": fid}
    pre = STORE.pre_post_check(db, fid, token)
    if not pre.get("ok"):
        STORE.release(db, token)
        if pre.get("token_ok") and pre.get("status") == "posting" and not str(pre.get("posted_url") or "").strip():
            STORE.transition(db, fid, "ready", from_statuses=("posting",), claim_token=token,
                             fields={"claim_token": None, "claimed_at": None, "claimed_by": "",
                                     "last_error": "pre_post_check_failed"})
        return {"ok": False, "stage": "claim_failed", "reason": "pre_post_check_failed", "flyer_id": fid}
    released = False
    try:
        slug = str(item.get("hub_slug") or "")
        if str(item.get("official_media_type") or "") == "video":
            url = _pages_url(str(item.get("media_path") or CARD.official_rel(slug, item)))
            res = MA.publish_threads_video(acct, post["body"], url, post["first_comment"], allow_body_link=True)
        else:
            url = _pages_url(str(item.get("card_path") or CARD.card_rel(slug)))
            res = MA.publish_threads_image(acct, post["body"], url, post["first_comment"], allow_body_link=True)
        if not isinstance(res, dict):
            res = {"ok": False, "error": "invalid_publish_result"}
        media_id = str(res.get("media_id") or "")
        posted_url = str(res.get("url") or "")
        if res.get("ok") and media_id and posted_url:
            fc = res.get("first_comment") if isinstance(res.get("first_comment"), dict) else {}
            # 2026-12-30 FL — 본문 맨 끝 링크 1개 직접 표시(first_comment 없음)면 링크 계산은 본문에서 끝났다 → fc_ok=True.
            #   예전 방식(first_comment 있음) 복구 경로는 첫 댓글 결과를 그대로 본다.
            body_link_rule = not str(post.get("first_comment") or "").strip()
            fc_ok = True if body_link_rule else bool(fc.get("ok"))
            fc_mid = str(fc.get("media_id") or "")
            fc_err = str(fc.get("error") or "")[:200]
            err_note = "" if fc_ok else ("first_comment_failed:" + fc_err)
            evidence = {"flyer_id": fid, "hub_slug": slug, "card_url": url, "media_id": media_id,
                        "account": acct, "first_comment_media_id": fc_mid, "gate_version": G.GATE_VERSION,
                        "policy_version": str(item.get("policy_version") or ""), "content_type": "flyer",
                        "link_placement": "body" if body_link_rule else "first_comment",
                        "body_link": str(item.get("tracking_url") or "") if body_link_rule else ""}
            journal = {"flyer_id": fid, "claim_token": token, "hub_slug": slug, "posted_url": posted_url,
                       "posted_media_id": media_id, "body": post["body"], "first_comment": post["first_comment"],
                       "first_comment_ok": fc_ok, "first_comment_media_id": fc_mid,
                       "first_comment_result": {k: fc.get(k) for k in ("ok", "error", "attempts") if fc.get(k) is not None},
                       "evidence": evidence, "published_at": now.isoformat(timespec="seconds"), "last_error": err_note}
            _write_journal(fid, journal)
            rec = STORE.record_post(db, flyer_id=fid, claim_token=token, topic=str(item.get("title") or ""),
                                    body=post["body"], first_comment=post["first_comment"],
                                    link_url=str(item.get("tracking_url") or ""), posted_url=posted_url,
                                    posted_media_id=media_id, first_comment_ok=fc_ok,
                                    first_comment_media_id=fc_mid, evidence=evidence,
                                    posted_at=now.isoformat(timespec="seconds"), last_error=err_note,
                                    channel=acct)
            if not rec.get("ok"):
                return {"ok": False, "stage": "record_failed", "reason": str(rec.get("reason") or ""),
                        "flyer_id": fid, "posted_url": posted_url, "media_id": media_id, "first_comment_ok": fc_ok}
            released = True          # flyer_ad_record RPC 가 lease 를 지웠다
            _journal_done(_journal_path(fid))
            STORE.set_fields(db, fid, {"publish_attempts": 0, "next_attempt_at": None}, claim_token=token)
            if not fc_ok:
                _alert_once(db, fid, "first_comment_failed",
                            f"[전단지] 첫 댓글 게시 실패 — {str(item.get('title') or '')[:60]} · 본문은 게시됨(재게시 금지) · "
                            f"flyer_tick 이 /replies 확인 뒤 1회 재시도합니다. {fc_err[:100]}")
            fresh = STORE.get(db, fid) or item
            card_res = HUB.commit_card(db, repo_root, fresh, today=today.isoformat())
            out = {"ok": bool(card_res.get("ok")), "flyer_id": fid, "posted_url": posted_url,
                   "media_id": media_id, "first_comment_ok": fc_ok,
                   "card_ok": bool(card_res.get("ok")), "posted": bool(card_res.get("posted")),
                   "card_reason": str(card_res.get("reason") or ""),
                   "stage": "posted" if card_res.get("posted") else "partial"}
            if not card_res.get("ok"):
                out["reason"] = out["card_reason"]
            return out
        # ── 본문 게시 실패 ────────────────────────────────────────────────
        blk = str(res.get("blocked") or "")
        if blk in ("body_has_link", "text_too_long", "too_many_links", "body_link_not_last",
                   "body_link_missing", "body_link_mismatch"):
            STORE.mark_blocked(db, fid, blk)
            return {"ok": False, "stage": "blocked", "reason": blk, "flyer_id": fid}
        err = str(res.get("error") or blk or "publish_failed")[:300]
        attempts = int(item.get("publish_attempts") or 0) + 1
        if attempts >= MAX_BODY_ATTEMPTS:
            STORE.transition(db, fid, "blocked", from_statuses=("posting",), claim_token=token,
                             fields={"publish_attempts": attempts, "blocked_reason": "publish_failed",
                                     "last_error": ("body_failed:" + err)[:500]})
            _alert_once(db, fid, "publish_failed",
                        f"[전단지] 본문 게시 {MAX_BODY_ATTEMPTS}회 실패 — {str(item.get('title') or '')[:60]} · {err[:120]}")
            return {"ok": False, "stage": "blocked", "reason": "publish_failed", "flyer_id": fid, "detail": err}
        wait_min = BODY_RETRY_MINUTES[min(attempts - 1, len(BODY_RETRY_MINUTES) - 1)]
        nxt = now + timedelta(minutes=wait_min)
        STORE.transition(db, fid, "ready", from_statuses=("posting",), claim_token=token,
                         fields={"claim_token": None, "claimed_at": None, "claimed_by": "",
                                 "publish_attempts": attempts, "next_attempt_at": nxt.isoformat(),
                                 "last_error": ("body_failed:" + err)[:500]})
        return {"ok": False, "stage": "body_failed", "reason": err[:120], "flyer_id": fid,
                "next_attempt_at": nxt.isoformat()}
    finally:
        if not released:
            STORE.release(db, token)


# ---------------------------------------------------------------- ready 후보 (기한 임박 → 먼저 들어온 순)
def _ready_rows(db, now, limit: int = 10, account: str | None = None) -> list:
    """2026-12-30 v1.1 — Threads 게시 대상은 배정(deliver_channel in threads_a·threads_b)된 ready 만 · account 를 주면 그 계정만."""
    rows = STORE.list_by_status(db, "ready", limit=limit)
    out = [r for r in rows if _eligible_now(r, now)
           and str(r.get("deliver_channel") or "") in STORE.DELIVER_THREADS
           and (not account or str(r.get("account") or "") == account)]
    out.sort(key=lambda r: (str(r.get("valid_until") or "9999-12-31"),
                            str(r.get("queue_entered_at") or ""), str(r.get("created_at") or "")))
    return out


# ================================================================ flyer_daily (10:30)
def run_daily(db, *, now=None, repo_root=None, clock_func=None) -> dict:
    """flyer-daily-1030 — 배정(deliver_channel in threads_a·threads_b)된 draft 만 게이트(G-01~G-12 · dup=DB+hub-partners.json) → ready →
    카드·자산 커밋 → (manual_confirm 스위치 ON 일 때만) G-13 재게이트 → claim(계정별 7:3·계정당 2건) → 게시 → 기록 → 허브 카드 커밋.
    2026-12-30 v1.1 — Threads A @alzzajikgu · B @comma.seat 각각 계정당 최대 2건 · queued(7:3/daily_cap) 나면 그 계정 중단.
    2027-01-02 C-2 — 슬롯(07:45~08:25) 안에서 시작한 실행은 08:22 시간 예산 가드: 넘으면 남은 건은 건드리지 않고 partial +
      note "미처리 N건 → flyer_tick 인계"(건별 account·stage·elapsed_s 를 evidence 에 기록). 슬롯 밖 수동 실행은 가드 없음.
    스위치 OFF(기본)면 자산까지 준비하고 게시하지 않는다(ready 유지 · 사람 눈 확인 대기)."""
    now = _as_kst(now)
    today = now.date()
    repo_root = Path(str(repo_root or REPO_ROOT))
    ev = {"date": today.isoformat(), "gate": [], "assets": [], "confirm_mode": None, "publish": []}
    # 1) draft → 게이트 (2026-12-30 v1.1 — Threads 배정 건만 · pinterest/tistory/naver·미배정은 건드리지 않는다)
    for row in STORE.list_by_status(db, "draft", limit=10):
        if str(row.get("deliver_channel") or "") not in STORE.DELIVER_THREADS:
            continue
        item = STORE.get(db, row.get("id")) or row
        try:
            post = compose_post(item, today=today)
            dup = _dup_facts(db, item, repo_root)
            report = G.run_gate(item, today=today, dup=dup, draft=post)
            STORE.save_gate(db, item.get("id"), report)
            ev["gate"].append({"flyer_id": item.get("id"), "slug": item.get("hub_slug"),
                               "ok": bool(report.get("ok")), "reason": str(report.get("blocked_reason") or "")[:120]})
        except Exception as error:  # noqa: BLE001 - 한 행 실패가 다음 행을 막지 않는다
            ev["gate"].append({"flyer_id": item.get("id"), "ok": False, "reason": "exception:" + str(error)[:100]})
    # 2) ready → 자산 준비 → (스위치 ON) 계정 A/B 각각 최대 2건 게시
    auto = auto_publish(db)
    ev["confirm_mode"] = not auto
    clock = clock_func or (lambda: datetime.now(KST))
    slot_start_min = now.hour * 60 + now.minute
    deadline_on = DAILY_SLOT_START_MIN <= slot_start_min <= DAILY_SLOT_END_MIN   # 슬롯 안에서 시작한 실행만 시간 예산 적용
    deadline = now.replace(hour=8, minute=22, second=0, microsecond=0)
    ev["deadline"] = deadline.isoformat(timespec="seconds") if deadline_on else ""
    ev["budget_over"] = False
    ev["remaining"] = 0
    ready_map = {acct: _ready_rows(db, now, account=acct) for acct in ACCOUNTS}
    total_ready = sum(len(v) for v in ready_map.values())
    attempted = 0

    def _over_budget() -> bool:
        return bool(deadline_on and clock() >= deadline)

    if _over_budget():
        ev["budget_over"] = True
    else:
        for acct in ACCOUNTS:
            published = 0
            for row in ready_map.get(acct) or []:
                if published >= PUBLISH_PER_ACCOUNT:
                    break
                if _over_budget():
                    ev["budget_over"] = True
                    break
                attempted += 1
                item = STORE.get(db, row.get("id")) or row
                t0 = time.monotonic()
                # 2026-12-31 DF — 자산 제작 전에 flyer_ad_claim dry 확인(계정 7:3·하루 상한·lease) — 막히면 자산 0건으로 그 계정 중단
                pv = STORE.claim_preview(db, acct)
                if not pv.get("ok"):
                    reason = str(pv.get("reason") or pv.get("queue_reason") or "claim_blocked")
                    if reason in STORE.QUEUE_REASONS:
                        STORE.mark_queued(db, item.get("id"), reason)
                    ev["publish"].append({"ok": False, "stage": "queued" if reason in STORE.QUEUE_REASONS else "claim_failed",
                                          "reason": reason, "flyer_id": item.get("id"), "assets_skipped": True,
                                          "account": acct, "elapsed_s": round(time.monotonic() - t0, 1)})
                    break
                a = ensure_assets(db, item, repo_root, today=today)
                ev["assets"].append({"flyer_id": item.get("id"), "account": acct, "ok": bool(a.get("ok")),
                                     "skipped": bool(a.get("skipped")), "reason": str(a.get("reason") or "")[:120]})
                if not a.get("ok"):
                    if a.get("blocked"):
                        continue
                    break
                if not auto:
                    continue                  # manual_confirm 대기 — 게시하지 않는다
                fresh = STORE.get(db, row.get("id")) or item
                res = publish_ready(db, fresh, now=now, repo_root=repo_root, claimed_by="flyer_daily")
                entry = {k: res.get(k) for k in ("ok", "stage", "reason", "flyer_id", "posted_url", "first_comment_ok")}
                entry["account"] = acct
                entry["elapsed_s"] = round(time.monotonic() - t0, 1)
                ev["publish"].append(entry)
                if res.get("ok") and res.get("stage") in ("posted", "partial"):
                    published += 1            # 계정당 2건까지 계속(claim RPC 가 7:3·상한 2 재확인)
                    if _over_budget():
                        ev["budget_over"] = True   # publish_ready 호출 뒤에도 확인 — 넘었으면 다음 건은 건드리지 않는다
                        break
                    continue
                break                         # queued(7:3_wait·daily_cap)·실패 → 그 계정 중단
            if ev["budget_over"]:
                break
    if ev["budget_over"]:
        ev["remaining"] = max(0, total_ready - attempted)
    note = _note_daily(ev)
    if ev["budget_over"]:
        note = (note + f" · 미처리 {ev['remaining']}건 → flyer_tick 인계")[:1500]
    link = next((str(x.get("posted_url") or "") for x in ev["publish"] if x.get("posted_url")), "")
    return {"status": "partial" if ev["budget_over"] else "done", "note": note[:1500], "link": link, "evidence": ev}


def _note_daily(ev: dict) -> str:
    parts = []
    g = ev.get("gate") or []
    if g:
        parts.append(f"게이트 {sum(1 for x in g if x.get('ok'))}/{len(g)} 통과")
    a = ev.get("assets") or []
    if a:
        parts.append(f"자산 {sum(1 for x in a if x.get('ok'))}/{len(a)}")
    if ev.get("confirm_mode"):
        parts.append("manual_confirm 대기(게시 스위치 OFF)")
    p = ev.get("publish") or []
    if p:
        parts.append("게시 " + ", ".join(
            ((str(x.get("account") or "") + ":") if x.get("account") else "") + str(x.get("stage") or "")
            + (("(" + str(x.get("reason") or "") + ")") if x.get("reason") else "") for x in p))
    if not parts:
        parts.append("처리 0건")
    return "전단지 daily — " + " · ".join(parts)


# ================================================================ flyer_expire (00:10)
def run_expire(db, *, now=None, repo_root=None) -> dict:
    """flyer-expire-0010 — 만료(valid_until < 오늘) → expired · 허브 카드 제거(hub_state pending_remove → removed) ·
    상시 상품 revalidate_at 경과 → blocked(revalidate_due · 허브 카드 유지)."""
    now = _as_kst(now)
    today = now.date()
    repo_root = Path(str(repo_root or REPO_ROOT))
    out = STORE.expire_due(db, today.isoformat()) or {}
    ev = {"date": today.isoformat(), "expired": out.get("expired") or [],
          "revalidate_due": out.get("revalidate_due") or [], "removed": []}
    _remove_pending(db, repo_root, today, ev)
    note = (f"전단지 만료 점검 — expired {len(ev['expired'])} · 재검증기한 {len(ev['revalidate_due'])} · "
            f"허브 제거 {sum(1 for x in ev['removed'] if x.get('ok'))}/{len(ev['removed'])}")
    return {"status": "done", "note": note, "link": "", "evidence": ev}


# ================================================================ flyer_tick (하루 5회 — 재시도·재개)
def run_tick(db, *, now=None, repo_root=None) -> dict:
    """flyer-tick — 재시도·재개 전담(§5-5 R-1~R-9 · status 무관 hub_state 기준 스캔):
    R-7 저널 복구 → R-1/R-9 pending_remove → R-2 pending_card → R-4 첫 댓글 재시도 →
    R-5 기록 복구 → R-6 stale posting 회수(Threads 중복 확인) → (스위치 ON) R-3 ready 잔류 → R-8 queued 소진."""
    now = _as_kst(now)
    today = now.date()
    repo_root = Path(str(repo_root or REPO_ROOT))
    ev = {"date": today.isoformat(), "journal": [], "removed": [], "card": [], "first_comment": [],
          "record": [], "stale": [], "queue": [], "confirm_mode": None, "publish": []}
    _recover_journals(db, now, repo_root, today, ev)          # R-7
    _remove_pending(db, repo_root, today, ev)                 # R-1 · R-9
    _retry_first_comments(db, now, repo_root, today, ev)      # R-4
    _recover_partial_records(db, repo_root, today, ev)        # R-5 (기록 복구 → 카드)
    _commit_pending_cards(db, repo_root, today, ev)           # R-2
    _recover_stale_postings(db, now, repo_root, today, ev)    # R-6
    auto = auto_publish(db)
    ev["confirm_mode"] = not auto
    if auto:
        _retry_ready_assets(db, now, repo_root, today, ev)    # R-3
        if not ev["publish"]:
            _consume_queue(db, now, repo_root, today, ev)     # R-8
    note = _note_tick(ev)
    link = next((str(x.get("posted_url") or "") for x in ev["publish"] if x.get("posted_url")), "")
    return {"status": "done", "note": note[:1500], "link": link, "evidence": ev}


def _note_tick(ev: dict) -> str:
    parts = []
    for key, label in (("journal", "저널"), ("removed", "허브제거"), ("card", "카드"), ("first_comment", "첫댓글"),
                       ("record", "기록"), ("stale", "stale"), ("queue", "큐"), ("publish", "게시")):
        v = ev.get(key) or []
        if v:
            parts.append(f"{label} {sum(1 for x in v if x.get('ok'))}/{len(v)}")
    if ev.get("confirm_mode"):
        parts.append("manual_confirm 대기")
    if not parts:
        parts.append("처리 0건")
    return "전단지 tick — " + " · ".join(parts)


# ---------------------------------------------------------------- R-1 · R-9 pending_remove
def _remove_pending(db, repo_root, today, ev, limit: int = 10) -> None:
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select * from public.flyer_items where hub_state = 'pending_remove' "
                     "order by updated_at limit " + str(int(limit)) + ") t")
    for row in rows:
        res = HUB.remove_card(db, repo_root, row, today=today.isoformat())
        ev.setdefault("removed", []).append({"flyer_id": row.get("id"), "ok": bool(res.get("ok")),
                                             "reason": str(res.get("reason") or "")[:120]})


# ---------------------------------------------------------------- R-2 pending_card
def _commit_pending_cards(db, repo_root, today, ev, limit: int = 5) -> None:
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select * from public.flyer_items where hub_state = 'pending_card' "
                     "and coalesce(posted_media_id, '') <> '' order by updated_at limit " + str(int(limit)) + ") t")
    for row in rows:
        res = HUB.commit_card(db, repo_root, row, today=today.isoformat())
        ev.setdefault("card", []).append({"flyer_id": row.get("id"), "ok": bool(res.get("ok")),
                                          "posted": bool(res.get("posted")), "reason": str(res.get("reason") or "")[:120]})


# ---------------------------------------------------------------- R-4 첫 댓글 재시도 (본문 재게시 금지)
def _retry_first_comments(db, now, repo_root, today, ev, limit: int = 5) -> None:
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select * from public.flyer_items where status = 'partial' and first_comment_ok = false "
                     "and coalesce(posted_media_id, '') <> '' and first_comment_next_retry_at is not null "
                     "and first_comment_next_retry_at <= now() order by updated_at limit " + str(int(limit)) + ") t")
    for row in rows:
        fid = row.get("id")
        attempts = int(row.get("first_comment_attempts") or 0)
        if attempts >= FIRST_COMMENT_MAX_ATTEMPTS:
            _alert_once(db, fid, "first_comment_max",
                        f"[전단지] 첫 댓글 자동 재시도 중단 — {str(row.get('title') or '')[:60]} · 수동 복구 필요"
                        "(/replies 확인 → 없으면 1회 게시)")
            STORE.set_fields(db, fid, {"first_comment_next_retry_at": None})
            ev.setdefault("first_comment", []).append({"flyer_id": fid, "ok": False, "reason": "manual_required"})
            continue
        fc_text = G.first_comment_text(row.get("tracking_url"), row.get("partner"))
        res = MA.threads_first_comment(_acct(row), str(row.get("posted_media_id") or ""), fc_text)
        if res.get("ok"):
            STORE.set_fields(db, fid, {"first_comment_ok": True,
                                       "first_comment_media_id": str(res.get("media_id") or ""),
                                       "first_comment_attempts": attempts + 1,
                                       "first_comment_next_retry_at": None, "last_error": ""})
            ev.setdefault("first_comment", []).append({"flyer_id": fid, "ok": True, "already": bool(res.get("already"))})
            fresh = STORE.get(db, fid) or row
            hub_state = str(fresh.get("hub_state") or "")
            if hub_state == "pending_card":
                cres = HUB.commit_card(db, repo_root, fresh, today=today.isoformat())
                ev.setdefault("card", []).append({"flyer_id": fid, "ok": bool(cres.get("ok")),
                                                  "posted": bool(cres.get("posted")), "reason": str(cres.get("reason") or "")[:120]})
            elif hub_state == "committed":
                posted = bool(STORE.mark_posted(db, fid))
                ev.setdefault("card", []).append({"flyer_id": fid, "ok": posted, "posted": posted})
        else:
            new_attempts = attempts + 1
            err = str(res.get("error") or "")[:200]
            if new_attempts >= FIRST_COMMENT_MAX_ATTEMPTS:
                STORE.set_fields(db, fid, {"first_comment_attempts": new_attempts,
                                           "first_comment_next_retry_at": None,
                                           "last_error": ("first_comment_failed:" + err)[:400]})
                _alert_once(db, fid, "first_comment_max",
                            f"[전단지] 첫 댓글 자동 재시도 중단 — {str(row.get('title') or '')[:60]} · 수동 복구 필요"
                            "(/replies 확인 → 없으면 1회 게시)")
            else:
                STORE.set_fields(db, fid, {"first_comment_attempts": new_attempts,
                                           "first_comment_next_retry_at": (now + timedelta(minutes=15)).isoformat(),
                                           "last_error": ("first_comment_failed:" + err)[:400]})
            ev.setdefault("first_comment", []).append({"flyer_id": fid, "ok": False, "reason": err[:120]})


# ---------------------------------------------------------------- R-5 기록 복구 (sns_log_id 없음)
def _recover_partial_records(db, repo_root, today, ev, limit: int = 5) -> None:
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select * from public.flyer_items where status = 'partial' and first_comment_ok = true "
                     "and sns_log_id is null and coalesce(posted_url, '') <> '' order by updated_at limit "
                     + str(int(limit)) + ") t")
    for row in rows:
        fid = row.get("id")
        post = compose_post(row, today=today)
        log_id = SNS.log_flyer_post(db, channel=_acct(row), topic=str(row.get("title") or ""), body=post["body"],
                                    first_comment=post["first_comment"], link_url=str(row.get("tracking_url") or ""),
                                    posted_url=str(row.get("posted_url") or ""),
                                    evidence={"flyer_id": fid, "hub_slug": row.get("hub_slug") or "",
                                              "recovered": "partial_record", "gate_version": G.GATE_VERSION,
                                              "policy_version": row.get("policy_version") or ""})
        if log_id:
            STORE.set_fields(db, fid, {"sns_log_id": log_id})
            ev.setdefault("record", []).append({"flyer_id": fid, "sns_log_id": log_id, "ok": True})
            fresh = STORE.get(db, fid) or row
            hub_state = str(fresh.get("hub_state") or "")
            if hub_state == "pending_card":
                cres = HUB.commit_card(db, repo_root, fresh, today=today.isoformat())
                ev.setdefault("card", []).append({"flyer_id": fid, "ok": bool(cres.get("ok")),
                                                  "posted": bool(cres.get("posted")), "reason": str(cres.get("reason") or "")[:120]})
            elif hub_state == "committed":
                posted = bool(STORE.mark_posted(db, fid))
                ev.setdefault("card", []).append({"flyer_id": fid, "ok": posted, "posted": posted})
    _commit_pending_cards(db, repo_root, today, ev)


# ---------------------------------------------------------------- R-6 stale posting 회수 (Threads 중복 확인 먼저)
def _norm_text(text) -> str:
    return re.sub(r"[\s#]+", "", str(text or ""))


def _match_recent(posts, body) -> dict | None:
    want = _norm_text(body)
    if not want:
        return None
    head = want[:80]
    for p in (posts or []):
        if not isinstance(p, dict):
            continue
        t = _norm_text(p.get("text"))
        if t and (t == want or t.startswith(head)):
            return p
    return None


def _recover_stale_postings(db, now, repo_root, today, ev) -> None:
    for row in STORE.stale_claims(db, minutes=STALE_CLAIM_MINUTES):
        fid = row.get("id")
        post = compose_post(row, today=today)
        recent = MA.threads_recent_posts(_acct(row), limit=20)
        if not isinstance(recent, dict) or not recent.get("ok"):
            ev.setdefault("stale", []).append({"flyer_id": fid, "ok": False, "reason": "recent_posts_unavailable"})
            continue
        found = _match_recent(recent.get("posts") or [], post["body"])
        dup = None
        if found:
            dup = {"posted_url": str(found.get("permalink") or ""), "posted_media_id": str(found.get("id") or "")}
        ok = STORE.recover_stale(db, row, dup)
        if not ok:
            ev.setdefault("stale", []).append({"flyer_id": fid, "ok": False, "reason": "recover_stale_failed"})
            continue
        if dup and dup.get("posted_url"):
            ev.setdefault("stale", []).append({"flyer_id": fid, "ok": True, "found": True,
                                               "posted_url": dup.get("posted_url")})
            _fill_after_duplicate_recovery(db, now, repo_root, today, fid, ev)
        else:
            ev.setdefault("stale", []).append({"flyer_id": fid, "ok": True, "found": False})


def _fill_after_duplicate_recovery(db, now, repo_root, today, fid, ev) -> None:
    """stale 회수(이미 Threads 에 올라간 글) 뒤 전용 경로 — sns_log_id · first_comment_ok 를 채운다(재게시 0)."""
    row = STORE.get(db, fid) or {}
    if not row:
        return
    post = compose_post(row, today=today)
    acct = _acct(row)
    if not row.get("sns_log_id"):
        log_id = SNS.log_flyer_post(db, channel=acct, topic=str(row.get("title") or ""), body=post["body"],
                                    first_comment=post["first_comment"], link_url=str(row.get("tracking_url") or ""),
                                    posted_url=str(row.get("posted_url") or ""),
                                    evidence={"flyer_id": fid, "hub_slug": row.get("hub_slug") or "",
                                              "recovered": "stale_dup", "gate_version": G.GATE_VERSION,
                                              "policy_version": row.get("policy_version") or ""})
        if log_id:
            STORE.set_fields(db, fid, {"sns_log_id": log_id})
            ev.setdefault("record", []).append({"flyer_id": fid, "sns_log_id": log_id, "ok": True,
                                                "recovered": "stale_dup"})
    mid = str(row.get("posted_media_id") or "")
    # 2026-12-30 FL — 본문 맨 끝 링크 1개 직접 표시(첫 댓글 없음)면 /replies 로 찾을 댓글이 없다 → first_comment_ok=True.
    #   예전 방식(first_comment 있음)으로 올라간 글만 종전대로 /replies 로 내 첫 댓글을 찾는다.
    fc_text = str(post.get("first_comment") or "")
    fields = {}
    if fc_text:
        found = MA.threads_find_own_reply(acct, mid, fc_text) if mid else {"ok": False, "found": False}
        if found.get("found"):
            fields.update({"first_comment_ok": True, "first_comment_media_id": str(found.get("media_id") or ""),
                           "first_comment_next_retry_at": None})
        else:
            fields.update({"first_comment_next_retry_at": (now + timedelta(minutes=5)).isoformat()})
    else:
        fields.update({"first_comment_ok": True, "first_comment_next_retry_at": None})
    fresh = STORE.get(db, fid) or row
    if fields.get("first_comment_ok") and str(fresh.get("hub_state") or "") in ("none", "assets_committed"):
        fields["hub_state"] = "pending_card"
    if fields:
        STORE.set_fields(db, fid, fields)
    fresh = STORE.get(db, fid) or row
    if str(fresh.get("hub_state") or "") == "pending_card":
        cres = HUB.commit_card(db, repo_root, fresh, today=today.isoformat())
        ev.setdefault("card", []).append({"flyer_id": fid, "ok": bool(cres.get("ok")),
                                          "posted": bool(cres.get("posted")), "reason": str(cres.get("reason") or "")[:120]})


# ---------------------------------------------------------------- R-7 저널 복구 (게시 재호출 금지)
def _recover_journals(db, now, repo_root, today, ev) -> None:
    d = journal_dir()
    if not d.is_dir():
        return
    for p in sorted(d.glob("*.json")):
        try:
            if time.time() - p.stat().st_mtime < JOURNAL_MIN_AGE_SECONDS:
                continue
            j = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        fid = str(j.get("flyer_id") or "")
        if not fid:
            continue
        row = STORE.get(db, fid)
        if not row:
            _journal_done(p)
            continue
        if str(row.get("posted_url") or "").strip():
            _journal_done(p)
            continue
        rec = STORE.record_post(db, flyer_id=fid, claim_token=j.get("claim_token"),
                                topic=str(row.get("title") or ""), body=str(j.get("body") or ""),
                                first_comment=str(j.get("first_comment") or ""),
                                link_url=str(row.get("tracking_url") or ""),
                                posted_url=str(j.get("posted_url") or ""),
                                posted_media_id=str(j.get("posted_media_id") or ""),
                                first_comment_ok=bool(j.get("first_comment_ok")),
                                first_comment_media_id=str(j.get("first_comment_media_id") or ""),
                                evidence=j.get("evidence") or {}, posted_at=j.get("published_at") or None,
                                last_error=str(j.get("last_error") or ""), channel=_acct(row))
        if rec.get("ok"):
            _journal_done(p)
            ev.setdefault("journal", []).append({"flyer_id": fid, "ok": True})
            fresh = STORE.get(db, fid) or row
            if not fresh.get("first_comment_ok"):
                _alert_once(db, fid, "first_comment_failed",
                            f"[전단지] 첫 댓글 게시 실패 — {str(fresh.get('title') or '')[:60]} · 본문은 게시됨(재게시 금지)")
            if str(fresh.get("hub_state") or "") == "pending_card":
                cres = HUB.commit_card(db, repo_root, fresh, today=today.isoformat())
                ev.setdefault("card", []).append({"flyer_id": fid, "ok": bool(cres.get("ok")),
                                                  "posted": bool(cres.get("posted")),
                                                  "reason": str(cres.get("reason") or "")[:120]})
        else:
            ev.setdefault("journal", []).append({"flyer_id": fid, "ok": False, "reason": str(rec.get("reason") or "")})


# ---------------------------------------------------------------- R-3 assets_committed + ready 잔류
def _retry_ready_assets(db, now, repo_root, today, ev) -> None:
    # 2026-12-30 FL 버그② — 자산 검증 실패로 ready + hub_state='none' 에 남은 건도 tick 이 집는다
    #   (종전에는 assets_committed 만 봐서 다음 날 10:30 daily 전까지 아무 tick 도 집지 않았다).
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select * from public.flyer_items where status = 'ready' and hub_state in ('assets_committed', 'none') "
                     "and deliver_channel in ('threads_a','threads_b') "
                     "order by valid_until nulls last, queue_entered_at nulls last, created_at limit 5) t")
    for row in rows:
        if not _eligible_now(row, now):
            continue
        res = publish_ready(db, row, now=now, repo_root=repo_root, claimed_by="flyer_tick")
        ev.setdefault("publish", []).append({k: res.get(k) for k in ("ok", "stage", "reason", "flyer_id",
                                                                     "posted_url", "first_comment_ok")})
        if res.get("stage") not in ("queued", "claim_failed"):
            break


# ---------------------------------------------------------------- R-8 queued 소진 (유효기한 임박 → 먼저 들어온 순)
def _consume_queue(db, now, repo_root, today, ev) -> None:
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select * from public.flyer_items where status = 'queued' "
                     "and deliver_channel in ('threads_a','threads_b') "
                     "order by valid_until nulls last, queue_entered_at nulls last, created_at limit 1) t")
    if not rows:
        return
    row = rows[0]
    fid = row.get("id")
    vu = str(row.get("valid_until") or "")[:10]
    if vu and vu < today.isoformat():
        STORE.mark_expired(db, fid)
        ev.setdefault("queue", []).append({"flyer_id": fid, "ok": True, "expired": True})
        return
    ra = str(row.get("revalidate_at") or "")[:10]
    if row.get("ongoing") is True and ra and ra < today.isoformat():
        STORE.mark_revalidate_due(db, fid, today.isoformat())
        ev.setdefault("queue", []).append({"flyer_id": fid, "ok": True, "revalidate_due": True})
        return
    res = publish_ready(db, row, now=now, repo_root=repo_root, claimed_by="flyer_tick")
    ev.setdefault("publish", []).append({k: res.get(k) for k in ("ok", "stage", "reason", "flyer_id",
                                                                 "posted_url", "first_comment_ok")})
    ev.setdefault("queue", []).append({"flyer_id": fid, "ok": bool(res.get("ok")),
                                       "stage": str(res.get("stage") or ""), "reason": str(res.get("reason") or "")[:120]})
