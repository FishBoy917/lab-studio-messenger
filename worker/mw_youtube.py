# -*- coding: utf-8 -*-
"""mw_youtube.py — 유튜브 링크 추출·oEmbed 메타·이전 분석 조회·모아 정리 누적.

연결: mw_directive(pick_agent 링크 판별) · mw_prompts(generate_mark) · mw_handle · mw_relay
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime

from mw_core import DB, KST, MOA_BRIEF_PATH, UA, lit, log
from mw_config import TASK_MARKER_RE

# ---------------------------------------------------------------- P2 MP4 업로드 게이트 (2026-12-18)
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


def upload_precheck(db: DB, review_id: str, current_hash: str | None = None) -> dict:
    """P2 업로드 게이트 — approved 확정 + 파일 해시 일치 + 아직 업로드 안 한 건만 통과.

    mp4_reviews.status != 'approved' / 해시 불일치(승인 뒤 파일 바뀜) / upload_video_id 있음 → {"ok": False, "reason"}.
    """
    if not review_id or not UUID_RE.match(str(review_id)):
        return {"ok": False, "reason": "잘못된 review_id"}
    rows = db.q(
        "select id::text, status, coalesce(file_hash,'') as file_hash, coalesce(file_path,'') as file_path, "
        "coalesce(upload_video_id,'') as upload_video_id from public.mp4_reviews "
        f"where id = {lit(str(review_id))}::uuid"
    )
    if not isinstance(rows, list) or not rows:
        return {"ok": False, "reason": "검수 행 없음"}
    row = rows[0]
    if row.get("status") != "approved":
        return {"ok": False, "reason": "승인되지 않음 (status=" + str(row.get("status")) + ")"}
    if str(row.get("upload_video_id") or "").strip():
        return {"ok": False, "reason": "이미 업로드됨 (" + str(row.get("upload_video_id")) + ")"}
    stored = str(row.get("file_hash") or "")
    digest = current_hash
    if not digest:
        path = str(row.get("file_path") or "")
        if path and os.path.exists(path):
            h = hashlib.sha256()
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    h.update(chunk)
            digest = h.hexdigest()
    if stored and digest and digest != stored:
        return {"ok": False, "reason": "승인 뒤 파일이 바뀜"}
    return {"ok": True, "reason": "업로드 가능", "row": row}

# ---------------------------------------------------------------- 유튜브 링크 (마크)
YT_URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:[^\s#]*&)?v=[\w-]{6,}|"
    r"shorts/[\w-]{6,}|live/[\w-]{6,}|embed/[\w-]{6,})|youtu\.be/[\w-]{6,})[^\s]*",
    re.I,
)


def extract_youtube_urls(body: str) -> list[str]:
    """글 안의 유튜브 링크(최대 2건, 중복 제거)."""
    urls: list[str] = []
    for match in YT_URL_RE.findall(body or ""):
        url = match.rstrip(".,)»\"'")
        if url not in urls:
            urls.append(url)
    return urls[:2]


def youtube_meta(url: str) -> dict:
    """영상을 재생하지 못할 때 근거로 쓸 제목·채널(oEmbed, 키 없음)."""
    api = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe="")
    try:
        req = urllib.request.Request(api, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {"title": str(data.get("title") or ""), "author": str(data.get("author_name") or "")}
    except Exception as error:  # 조회 실패는 치명적이지 않다
        log("WARN", f"oEmbed 실패 {url}: {error}")
        return {"title": "", "author": ""}


BRIEF_ENTRY_RE = re.compile(r"^##\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s*·\s*영상\s*(\S+)\s*$", re.M)


def extract_video_id(url: str) -> str:
    """유튜브 링크에서 영상 ID(보통 11자리)만 뽑는다. 못 뽑으면 빈 문자열."""
    match = re.search(r"(?:v=|youtu\.be/|shorts/|live/|embed/)([\w-]{6,})", url or "")
    return match.group(1) if match else ""


def brief_entries() -> list[dict]:
    """`moa-to-ruda-brief.md` 의 `## 날짜 · 영상 ID` 블록을 (날짜·영상ID·요약) 목록으로 읽는다."""
    try:
        text = MOA_BRIEF_PATH.read_text(encoding="utf-8")
    except OSError:
        return []
    heads = list(BRIEF_ENTRY_RE.finditer(text))
    entries = []
    for idx, head in enumerate(heads):
        end = heads[idx + 1].start() if idx + 1 < len(heads) else len(text)
        body_lines = [line.rstrip() for line in text[head.end():end].splitlines()]
        body_lines = [line for line in body_lines if line.strip() and not line.strip().startswith("- 대표님 지시:")]
        entries.append({"at": head.group(1), "video_id": head.group(2), "summary": "\n".join(body_lines)})
    return entries


def find_previous_analysis(db: DB, video_urls: list[str] | None) -> dict | None:
    """이미 분석·정리한 영상인지 본다(① 공유 폴더 정리 파일 ② 최근 메신저 기록).

    같은 영상을 다시 주면 Gemini 영상 입력을 또 쓰지 않고, 그때 정리한 요약만 되돌려 준다.
    """
    video_id = extract_video_id((video_urls or [""])[0])  # 마크가 실제로 보는 영상은 첫 링크 하나뿐이다
    if not video_id:
        return None
    for entry in reversed(brief_entries()):
        if entry["video_id"] == video_id:
            return {**entry, "source": "brief"}
    try:  # 정리 파일 쓰기가 실패했던 경우를 대비해 최근 지시 기록(tasks)도 본다
        cond = "t.title like " + lit("%" + video_id + "%")
        rows = db.q(f"""
        select to_char(t.created_at at time zone 'Asia/Seoul', 'YYYY-MM-DD HH24:MI') as at,
               coalesce((select m.body from public.messages m
                          where m.sender_type = 'agent'
                            and m.created_at >= t.created_at
                            and m.created_at < t.created_at + interval '20 minutes'
                          order by m.created_at limit 1), '') as body
        from public.tasks t
        where t.created_at > now() - interval '60 days' and ({cond})
        order by t.created_at desc limit 1
        """)
    except Exception as error:
        log("WARN", f"이전 분석 조회 실패: {str(error)[:160]}")
        return None
    if isinstance(rows, list) and rows:
        body = (rows[0].get("body") or "").strip()
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        # 답장이 남아 있는 건(실제로 분석이 나간 건)만 '이미 분석'으로 본다 — 한도 실패 등은 다시 분석한다.
        if lines:
            return {"at": rows[0].get("at") or "", "video_id": video_id,
                    "summary": "\n".join(lines[:6]), "source": "tasks"}
    return None


def format_prev_reply(prev: dict) -> str:
    """이미 분석한 영상에 대한 답장 — 새 분석을 돌리지 않았다는 것과 그때 요약을 그대로 준다."""
    raw = TASK_MARKER_RE.sub("", prev.get("summary") or "")
    lines = [line.strip() for line in raw.splitlines() if line.strip()][:5]
    summary = "\n".join(lines) or "(그때 정리한 내용이 남아 있지 않습니다)"
    return (f"이미 {prev.get('at')}에 분석·정리된 영상입니다(영상 {prev.get('video_id')}). "
            f"같은 영상이라 Gemini를 다시 부르지 않고 그때 정리한 내용만 그대로 드립니다.\n{summary}")


def append_moa_brief(video_urls: list[str] | None, message: dict, summary_reply: str) -> bool:
    """영상 분석 2단계(마크→모아)가 끝나면 모아의 정리를 공유 폴더에 날짜·영상ID와 함께 누적한다.

    경로: D:\\LabStudio\\workspace\\moa-to-ruda-brief.md (LAB_WORKSPACE_DIR 로 바꿀 수 있다).
    파일이 없으면 머리글을 붙여 새로 만들고, 있으면 뒤에 이어 붙인다. 쓰기 실패는 답장을 막지 않는다.
    """
    try:
        url = (video_urls or [""])[0]
        video_id = extract_video_id(url) or (url or "(링크 없음)")
        lines = [line.strip() for line in (summary_reply or "").splitlines() if line.strip()]
        summary = "\n".join(lines[:5]) or "(정리 내용 없음)"
        stamp = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
        block = "\n".join([
            f"## {stamp} · 영상 {video_id}",
            f"- 대표님 지시: {(message.get('body') or '').strip()[:200]}",
            summary,
            "",
            "",
        ])
        MOA_BRIEF_PATH.parent.mkdir(parents=True, exist_ok=True)
        header = "" if MOA_BRIEF_PATH.exists() else "# 모아 → 루다 영상 분석 정리\n\n"
        with MOA_BRIEF_PATH.open("a", encoding="utf-8") as handle:
            handle.write(header + block)
        log("INFO", f"모아 영상 정리 누적 — {MOA_BRIEF_PATH} (영상 {video_id})")
        return True
    except OSError as error:  # 공유 폴더가 없는 환경에서도 답장은 그대로 나가야 한다
        log("WARN", f"모아 영상 정리 기록 실패({MOA_BRIEF_PATH}): {error}")
        return False


# ---------------------------------------------------------------- 홍보팀 댓글 자동화 (#057d42d9 · 2026-12-19)
COMMENT_API = "https://www.googleapis.com/youtube/v3/commentThreads"
from mw_channel_config import CHANNEL_CONFIG, ENGLISH_CHANNELS


def _db_rows(db, sql: str) -> list:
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


def build_pinned_comment(channel: str, title: str, link: str = "", product: dict | None = None,
                         facts: list[str] | None = None, question: str = "",
                         platform: str = "coupang") -> str:
    """채널별 고정댓글 초안 텍스트를 만든다.

    · 쇼핑 2채널(comma·commafinds): 상품·가격 + 채널 전문몰(또는 제휴) 링크 + 주의사항 + 대가성 문구
    · 정보성 4채널: 핵심 사실(facts) + 출처/링크(있을 때) + 질문
    반환값은 초안 문자열이며, 실제 게시는 post_comment(OAuth 필요)를 명시 호출할 때만 한다.
    """
    ch = str(channel or "").strip()
    conf = CHANNEL_CONFIG.get(ch) or CHANNEL_CONFIG["vector"]
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    lines: list[str] = []
    if conf.get("shopping"):
        product = product or {}
        name = str(product.get("name") or title).strip()
        price = product.get("price")
        original = product.get("original_price")
        head = conf["comment"]["title_prefix"] + name
        if price:
            head += f" {price:,}원"
            if original and original > price:
                head += f" (정가 {original:,}원)"
        lines.append(head)
        for p in (product.get("selling_points") or [])[:2]:
            lines.append("· " + str(p))
        if link:
            lines.append(conf["comment"]["link_prefix"] + link)
        caution = product.get("caution") or ((product.get("cautions") or [None])[0])
        if caution:
            lines.append("⚠️ " + str(caution))
        if platform == "aliexpress":
            lines.append("※ 알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.")
        else:
            lines.append("※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.")
        if question:
            lines.append(question)
        return "\n".join(lines).strip()
    if title:
        lines.append(conf["comment"]["title_prefix"] + title)
    for f in (facts or [])[:4]:
        lines.append("· " + str(f).strip())
    if link:
        lines.append(conf["comment"]["link_label"] + link)
    lines.append(question or conf["comment"]["default_question"])
    return "\n".join(lines).strip()


def channel_unanswered_counts(db, max_results: int = 100) -> dict:
    """6채널 YouTube 댓글 스레드 수·미답변 일반 댓글 수(내 채널 답글이 없는 최상위 댓글) 집계.

    YouTube Data API 키(Supabase Vault → app_private.yt_api_key())로 읽는다. 실패 시 {ok:false, reason}.
    """
    try:
        rows = db.q("select app_private.yt_api_key() as k")
        key = str(rows[0].get("k") or "") if isinstance(rows, list) and rows else ""
        if not key:
            return {"ok": False, "reason": "yt_api_key 없음", "channels": []}
        channels = _db_rows(db, "select coalesce(json_agg(row_to_json(c) order by c.ord), '[]'::json) as rows "
                                 "from app_private.yt_channels() c")
        out = []
        for c in channels:
            cid = str(c.get("channel_id") or "")
            if not cid:
                continue
            query = urllib.parse.urlencode({
                "part": "snippet,replies", "allThreadsRelatedToChannelId": cid, "order": "time",
                "maxResults": str(max(1, min(int(max_results), 100))), "key": key,
            })
            try:
                req = urllib.request.Request(COMMENT_API + "?" + query, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=25) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except Exception as error:  # noqa: BLE001
                out.append({"channel": c.get("key"), "name": c.get("name"), "error": str(error)[:120]})
                continue
            items = data.get("items") or []
            unanswered = 0
            for item in items:
                top = ((item.get("snippet") or {}).get("topLevelComment") or {}).get("snippet") or {}
                author = str((top.get("authorChannelId") or {}).get("value") or "")
                if author == cid:
                    continue   # 내 채널 댓글(고정댓글 등)은 제외
                replies = ((item.get("replies") or {}).get("comments") or [])
                answered = any(str(((r.get("snippet") or {}).get("authorChannelId") or {}).get("value") or "") == cid
                               for r in replies)
                if not answered:
                    unanswered += 1
            out.append({"channel": c.get("key"), "name": c.get("name"),
                        "threads": len(items), "unanswered": unanswered})
        return {"ok": True, "channels": out}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"미답변 댓글 집계 실패: {str(error)[:160]}")
        return {"ok": False, "reason": str(error)[:200], "channels": []}


def draft_pinned_comment(channel: str, title: str, link: str = "", product: dict | None = None,
                         facts: list[str] | None = None, question: str = "", platform: str = "coupang",
                         summary: str = "") -> tuple[str, str]:
    """고정댓글 초안 — 홍보팀 카피라이터(mw_sns)가 작성, 실패 시 build_pinned_comment 템플릿 폴백. (문구, 라벨)"""
    template = build_pinned_comment(channel, title, link, product, facts, question, platform)
    try:
        from mw_sns import generate_pinned_comment
        res = generate_pinned_comment({"channel": channel, "title": title, "link": link,
                                       "summary": summary or ""}, template)
        return str(res.get("text") or template), str(res.get("model") or "template")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"고정댓글 카피 생성 실패 — 템플릿 폴백: {str(error)[:140]}")
        return template, "template"


def post_comment(channel: str, video_id: str, text: str) -> dict:
    """YouTube 최상위 댓글 등록(OAuth 자격증명이 있을 때만). 자동 호출 없음 — 명시 호출 전용.

    반환: {"ok": True, "comment_id": ...} 또는 {"ok": False, "reason": ...}.
    YouTube API에는 '고정' 기능이 없으므로 게시 후 Studio에서 수동 고정이 필요하다.
    """
    if not video_id or not str(video_id).strip():
        return {"ok": False, "reason": "video_id 없음"}
    try:
        from mw_youtube_oauth import (YouTubeOAuthError, account_for_channel, get_access_token,
                                      insert_comment, verify_channel)
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": f"oauth 모듈 로드 실패: {str(error)[:100]}"}
    acc = account_for_channel(channel)
    if not acc:
        return {"ok": False, "reason": f"채널 계정 매핑 없음: {channel}"}
    try:
        token = get_access_token(acc, channel=channel)
    except YouTubeOAuthError as error:
        return {"ok": False, "reason": "oauth_missing: " + str(error)[:180]}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": "oauth_error: " + str(error)[:180]}
    try:
        check = verify_channel(channel, token)
        if not check.get("ok"):
            return {"ok": False, "reason": "channel_mismatch: " + str(check.get("reason") or "")[:180]}
        comment_id = insert_comment(token, str(video_id).strip(), str(text or "")[:9000])
        return {"ok": True, "comment_id": comment_id, "channel": channel, "account": acc}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": f"게시 실패: {str(error)[:200]}"}
