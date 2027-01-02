# -*- coding: utf-8 -*-
"""mw_osmu.py — 일상 글 1주제 → 4출력 OSMU (2027-01-02 · OSMU_MODE=0 기본 OFF)

대표님 승인 스펙(2027-01-02 합의 결과 배치 D · ④→②→①→③ 순서 중 마지막):
  하루 1주제 JSON {date,title,key_points[3],target,conclusion,hashtag,image_hint,source} 을 무료 LLM 1회로 뽑아
  ① 네이버 장문 — 노션 원자료함 행에 같은 주제 JSON 을 넘김(뮤즈가 장문화 · 일상:광고 7:3·글당 링크 1개·첫 줄 고지)
  ② Threads A  @comma.seat  (channel comma)
  ③ Threads B  @alzzajikgu  (channel commafinds)
  ④ Instagram 카드 — 0원 PIL · 오늘의 한 장 템플릿과 분리
  로 변형한다. **티스토리 제외**(전단지 특가노트 전용).

규칙
  · 스위치 OSMU_MODE=0(기본) → 아무것도 하지 않는다. run_daily_fill 이 이 모듈로 위임한다.
  · TOPIC_POOL 은 후보 원천으로 유지 · 최근 14일 쓴 주제 제외 · 소재 없으면 강제 발행 금지(생성 0).
  · OSMU 1건은 계정별 일일 목표 중 1건으로 계수(sns_logs kind='daily' platform='threads' 로 기록 → 2시간 간격·목표에 그대로 반영).
  · 사람 게이트 2개: 법적 팩트 체크(세무·부동산·지원금…) · 이미지 할루시네이션 검수(마크) — status='pending_review' 로 표시.
  · 반응 배정 기준: 채널별 최소 10건 · 14일 중앙값(조회·허브 클릭) 미만이면 재배정하지 않는다(1건 히트로 재배정 금지).
  · 원자료함: 48시간 넘게 '원자료 대기' 인 행은 서버가 1줄 플래그(check_blog_raw_status · 하루 1회).
  · 롤백: OSMU_MODE=0 (코드 원복 불필요).
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from mw_core import KST, lit, log

OSMU_ENABLED_ENV = "OSMU_MODE"
OSMU_SLOT_KEY = "osmu-daily"
OSMU_RAW_FLAG_KEY = "osmu.raw_flag"
OSMU_RAW_STALE_HOURS = 48
OSMU_TOPIC_TTL_DAYS = 14
OSMU_KEY_POINTS = 3
OSMU_MIN_SAMPLES = 10            # 반응 배정 최소 표본(채널별 10건)
OSMU_WINDOW_DAYS = 14            # 반응 배정 14일 중앙값
OSMU_THREADS_A, OSMU_THREADS_B = "comma", "commafinds"      # @comma.seat · @alzzajikgu
OSMU_PLATFORMS = ("naver", "threads_a", "threads_b", "instagram")     # 티스토리 제외
OSMU_GATES = ("legal_fact_check", "image_hallucination_check")
OSMU_LEGAL_KEYWORDS = ("세무", "소득세", "부가세", "부동산", "취득세", "재산세", "지원금", "보조금", "연금",
                       "기초생활", "건강보험", "4대보험", "상속", "증여", "급여", "수당")
OSMU_TOPIC_FIELDS = ("date", "title", "key_points", "target", "conclusion", "hashtag", "image_hint", "source")
OSMU_PERSONA = ("너는 한국 생활·살림 미디어의 주제 기획자다. 지어낸 숫자·출처 없이, 오늘 하나 다룰 만한 "
                "일상 주제 1개를 정해 JSON 하나만 답한다.")
OSMU_TOPIC_PROMPT = (
    "오늘({date}) 일상 글 주제 1개를 아래 JSON 객체 하나만 출력하라(설명·코드펜스 금지).\n"
    "후보 주제: {topic}\n"
    "형식: {{\"date\":\"{date}\",\"title\":\"...\",\"key_points\":[\"...\",\"...\",\"...\"],\"target\":\"...\","
    "\"conclusion\":\"...\",\"hashtag\":\"#...\",\"image_hint\":\"...\",\"source\":\"...\"}}\n"
    "규칙: title 24자 이내 · key_points 정확히 3줄(각 26자 이내) · target 누구에게 쓸모인지 한 줄 · "
    "conclusion 30자 이내 · hashtag 1개(#으로 시작) · image_hint 짧은 영문 장면 설명 · "
    "source 는 근거(일반 상식·내 경험) 한 줄 — 없는 기관명·통계를 지어내지 말 것. "
    "금액·날짜·통계 숫자는 지어내지 말 것."
)


def osmu_enabled() -> bool:
    """OSMU 스위치 — env OSMU_MODE=1/true/on 일 때만 True(기본 0 = OFF)."""
    return str(os.environ.get(OSMU_ENABLED_ENV, "0") or "0").strip().lower() in ("1", "true", "on", "yes")


def osmu_card_dir() -> Path:
    """인스타 카드 저장 폴더 — env OSMU_CARD_DIR 우선 · 기본 worker/state/osmu."""
    return Path(os.environ.get("OSMU_CARD_DIR") or (Path(__file__).resolve().parent / "state" / "osmu"))


def osmu_font_path() -> str:
    """카드 글꼴 — 저장소 동봉 Pretendard → Windows malgunbd → 리눅스 한글 폰트 순서."""
    cands = (str(Path(__file__).resolve().parent.parent / "assets" / "fonts" / "Pretendard-Bold.otf"),
             r"C:\Windows\Fonts\Pretendard-Bold.otf", r"C:\Windows\Fonts\malgunbd.ttf",
             "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf")
    return next((p for p in cands if Path(p).is_file()), "")


def has_legal_risk(text: str) -> bool:
    """사람 게이트(법적 팩트 체크) 대상인가 — 세무·부동산·지원금 같은 법적 민감 키워드."""
    s = str(text or "")
    return any(k in s for k in OSMU_LEGAL_KEYWORDS)


def validate_topic(obj) -> tuple[bool, str]:
    """하루 1주제 JSON 검증 — 8필드·key_points 정확히 3줄·해시태그 1개."""
    if not isinstance(obj, dict):
        return False, "topic not dict"
    for k in OSMU_TOPIC_FIELDS:
        if k not in obj:
            return False, f"missing {k}"
    if not str(obj.get("title") or "").strip():
        return False, "title 없음"
    kp = obj.get("key_points")
    if not isinstance(kp, list) or len(kp) != OSMU_KEY_POINTS or any(not str(x or "").strip() for x in kp):
        return False, "key_points 3줄 아님"
    hs = str(obj.get("hashtag") or "").strip()
    if not hs.startswith("#") or " " in hs:
        return False, "hashtag 형식"
    for k in ("target", "conclusion", "image_hint", "source", "date"):
        if not str(obj.get(k) or "").strip():
            return False, f"{k} 비어 있음"
    return True, ""


def parse_topic_json(text: str, date: str = "") -> dict | None:
    """LLM 응답에서 첫 JSON 객체를 꺼내 검증·정규화한다. 실패면 None."""
    raw = str(text or "")
    raw = re.sub(r"^```[a-z]*\s*|\s*```$", "", raw.strip())
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    if isinstance(obj, dict):
        obj = dict(obj)
        obj["key_points"] = [str(x).strip()[:60] for x in (obj.get("key_points") or [])][:OSMU_KEY_POINTS]
        for k in ("title", "target", "conclusion", "hashtag", "image_hint", "source"):
            obj[k] = str(obj.get(k) or "").strip()[:120]
        if date:
            obj["date"] = date
    ok, why = validate_topic(obj)
    if not ok:
        log("WARN", f"[OSMU] 주제 JSON 검증 실패 — {why}")
        return None
    return obj


def _candidates(db, limit: int = 6) -> list[str]:
    """후보 주제 — mw_sns.TOPIC_POOL 에서 최근 14일 쓴 주제를 뺀 것(날짜 회전)."""
    try:
        import mw_sns
        used = set(mw_sns._recent_topics(db, None) or [])
        pool = [t for t in mw_sns.TOPIC_POOL if t not in used]
        if not pool:
            return []
        off = (datetime.now(KST).date().toordinal() * 3) % len(pool)
        pool = pool[off:] + pool[:off]
        return pool[:limit]
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[OSMU] 후보 주제 조회 실패: {str(error)[:120]}")
        return []


def generate_daily_topic(db, now=None) -> dict | None:
    """하루 1주제 JSON — 무료 LLM 1회(mw_sns._generate). 소재 없으면 None(강제 발행 금지)."""
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    today = now.date().isoformat()
    cands = _candidates(db)
    if not cands:
        return None
    prompt = OSMU_TOPIC_PROMPT.format(date=today, topic=cands[0])
    try:
        import mw_sns
        text, model = mw_sns._generate(OSMU_PERSONA, prompt)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[OSMU] 주제 생성 실패: {str(error)[:140]}")
        return None
    topic = parse_topic_json(text, date=today)
    if topic:
        topic["_model"] = model
        topic["_candidate"] = cands[0]
    return topic


def variants(topic: dict) -> dict:
    """채널별 변형 — 같은 문장 복붙 0 · Threads 본문 링크 0 · Instagram 댓글 0(프로필 안내)."""
    t = str(topic.get("title") or "").strip()
    kp = [str(x).strip() for x in (topic.get("key_points") or [])]
    target = str(topic.get("target") or "").strip()
    concl = str(topic.get("conclusion") or "").strip()
    tag = str(topic.get("hashtag") or "").strip()
    kp = (kp + ["", "", ""])[:3]
    threads_a = (f"{t}\n\n· {kp[0]}\n· {kp[1]}\n\n{concl}\n{tag}").strip()
    threads_b = (f"{target}라면 한번 챙겨 보세요.\n{kp[2]}\n\n여러분은 어떻게 하고 계세요? 댓글로 알려 주세요.\n{tag}").strip()
    instagram = (f"{t}\n\n{kp[0]} / {kp[1]} / {kp[2]}\n{concl}\n\n자세한 내용은 프로필에서 확인해 주세요.\n{tag}").strip()
    naver = {
        "title": t, "key_points": kp, "target": target, "conclusion": concl, "hashtag": tag,
        "source": str(topic.get("source") or "").strip(), "date": str(topic.get("date") or "").strip(),
        "rules": ["일상:광고 7:3 체크", "글당 링크 1개", "첫 줄 고지"],
        "writer": "뮤즈(네이버 장문)", "note": "같은 주제 JSON 으로 뮤즈가 장문화 — 서버는 네이버에 직접 쓰지 않는다",
    }
    return {"threads_a": threads_a, "threads_b": threads_b, "instagram": instagram, "naver": naver}


def render_instagram_card(topic: dict, out_path, font_path: str | None = None) -> str:
    """④ Instagram 카드(0원 PIL · 1080×1350) — 오늘의 한 장(7장 카드) 템플릿과 분리된 단일 카드."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:  # noqa: BLE001
        return ""
    fp = font_path or osmu_font_path()
    if not fp:
        return ""
    w, h = 1080, 1350
    try:
        im = Image.new("RGB", (w, h), (250, 247, 240))
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, w, 24], fill=(150, 72, 50))
        f_title = ImageFont.truetype(fp, 72)
        f_kp = ImageFont.truetype(fp, 46)
        f_small = ImageFont.truetype(fp, 34)
        f_tag = ImageFont.truetype(fp, 38)
        y = 90
        title = str(topic.get("title") or "").strip()
        while title and d.textlength(title, font=f_title) > w - 140:
            f_title = ImageFont.truetype(fp, max(48, f_title.size - 4))
        d.text((70, y), title, font=f_title, fill=(35, 30, 28))
        y += f_title.size + 60
        for k in [str(x).strip() for x in (topic.get("key_points") or [])][:OSMU_KEY_POINTS]:
            d.ellipse([78, y + 14, 100, y + 36], fill=(150, 72, 50))
            d.text((120, y), k, font=f_kp, fill=(45, 40, 36))
            y += 78
        y += 30
        concl = str(topic.get("conclusion") or "").strip()
        d.rounded_rectangle([70, y, w - 70, y + 120], radius=22, fill=(150, 72, 50))
        d.text((100, y + 34), concl, font=f_kp, fill=(255, 255, 255))
        d.text((70, h - 130), str(topic.get("hashtag") or "").strip(), font=f_tag, fill=(120, 60, 45))
        d.text((w - 300, h - 130), "쉼표 OSMU", font=f_small, fill=(160, 150, 140))
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        im.save(out, "JPEG", quality=92, optimize=True)
        return str(out)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[OSMU] 인스타 카드 렌더 실패: {str(error)[:120]}")
        return ""


def _already_today(db, today: str) -> bool:
    try:
        rows = db.q("select id::text as id from public.sns_logs where source = 'routine' and slot_key = "
                    + lit(OSMU_SLOT_KEY) + " and evidence->>'osmu_date' = " + lit(today) + " limit 1")
        return bool(isinstance(rows, list) and rows)
    except Exception:  # noqa: BLE001
        return False


def run_osmu(db, now=None) -> dict:
    """OSMU 1회 — 하루 1주제 → 4출력 초안 기록(sns_logs). OSMU_MODE=0 이면 아무것도 안 한다."""
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    today = now.date().isoformat()
    ev = {"date": today, "mode": "osmu", "platforms": list(OSMU_PLATFORMS), "created": [], "gates": list(OSMU_GATES)}
    if not osmu_enabled():
        return {"status": "done", "skipped": True, "reason": "switch_off", "note": "OSMU — 스위치 OFF(OSMU_MODE=0)", "evidence": ev}
    import mw_sns
    if not mw_sns.daily_fill_enabled(db):
        return {"status": "done", "skipped": True, "reason": "daily_fill_off", "note": "OSMU — 일상 보충 스위치 OFF", "evidence": ev}
    if _already_today(db, today):
        return {"status": "done", "skipped": True, "reason": "already_today", "note": "OSMU — 오늘 이미 처리", "evidence": ev}
    topic = generate_daily_topic(db, now)
    if not topic:
        return {"status": "done", "skipped": True, "reason": "no_material", "note": "OSMU — 소재 없음(강제 발행 0)", "evidence": ev}
    v = variants(topic)
    legal = has_legal_risk(" ".join([topic.get("title", "")] + list(topic.get("key_points") or []) + [topic.get("conclusion", "")]))
    status = "pending_review"
    card_path = ""
    try:
        card_path = render_instagram_card(topic, osmu_card_dir() / f"{today}.jpg")
    except Exception:  # noqa: BLE001
        card_path = ""
    base_ev = {"osmu": True, "osmu_date": today, "osmu_topic": topic, "gates": list(OSMU_GATES),
               "gate_legal": bool(legal), "model": topic.get("_model", "")}
    logs = []
    for plat, ch, body in (("threads", OSMU_THREADS_A, v["threads_a"]), ("threads", OSMU_THREADS_B, v["threads_b"])):
        lid = mw_sns.write_log(db, source="routine", slot_key=OSMU_SLOT_KEY, channel=ch, platform=plat, kind="daily",
                               topic=str(topic.get("title") or ""), body=body, link_url="", link_status=None,
                               link_ok=None, status=status, evidence={**base_ev, "osmu_output": "threads_a" if ch == OSMU_THREADS_A else "threads_b"})
        logs.append(lid)
    lid = mw_sns.write_log(db, source="routine", slot_key=OSMU_SLOT_KEY, channel=OSMU_THREADS_A, platform="instagram",
                           kind="daily", topic=str(topic.get("title") or ""), body=v["instagram"], link_url="",
                           link_status=None, link_ok=None, status=status,
                           evidence={**base_ev, "osmu_output": "instagram", "card": card_path})
    logs.append(lid)
    ev["created"] = logs
    ev["outputs"] = [{"platform": "naver", "how": "notion_raw_row", "payload": v["naver"]},
                     {"platform": "threads_a", "channel": OSMU_THREADS_A, "len": len(v["threads_a"])},
                     {"platform": "threads_b", "channel": OSMU_THREADS_B, "len": len(v["threads_b"])},
                     {"platform": "instagram", "card": card_path}]
    ev["topic_title"] = str(topic.get("title") or "")
    ev["osmu_topic"] = topic
    ev["model"] = str(topic.get("_model") or "")
    ev["gate_legal"] = bool(legal)
    note = f"OSMU 1주제 → 4출력 초안 {len(logs)}건 · '{ev['topic_title'][:24]}' · {'법적 게이트' if legal else '일반'}"
    log("INFO", "[OSMU] " + note[:160])
    return {"status": "done", "note": note[:1500], "evidence": ev}


# ---------------------------------------------------------------- 원자료함 48h 1줄 플래그
def stale_raw_rows(rows: list, now=None) -> list[dict]:
    """'원자료 대기' 로 48시간 넘게 남은 행(운영 지침·보관 행 제외)."""
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    out = []
    for r in rows or []:
        if not isinstance(r, dict) or r.get("archived"):
            continue
        if str(r.get("status") or "").strip() != "원자료 대기":
            continue
        if str(r.get("title") or "").startswith("📌 [운영 지침]"):
            continue
        ts = str(r.get("created_time") or "").strip()
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            continue
        dt = dt.astimezone(KST) if dt.tzinfo else dt.replace(tzinfo=KST)
        if (now - dt) >= timedelta(hours=OSMU_RAW_STALE_HOURS):
            out.append(r)
    return out


def _raw_flag_done(db, today: str) -> bool:
    try:
        rows = db.q("select value from public.lab_settings where key = " + lit(OSMU_RAW_FLAG_KEY) + " limit 1")
        if not rows:
            return False
        v = rows[0].get("value")
        if isinstance(v, str):
            v = json.loads(v)
        return isinstance(v, dict) and str(v.get("date") or "") == today
    except Exception:  # noqa: BLE001
        return False


def _raw_flag_mark(db, today: str, count: int) -> None:
    try:
        db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
             + lit(OSMU_RAW_FLAG_KEY) + ", " + lit(json.dumps({"date": today, "stale": int(count)}, ensure_ascii=False))
             + "::jsonb, now(), 'osmu') on conflict (key) do update set value = excluded.value, "
             "updated_at = now(), updated_by = excluded.updated_by")
    except Exception:  # noqa: BLE001
        pass


def check_blog_raw_status(db, now=None, rows=None) -> dict:
    """원자료함 48시간 초과 '원자료 대기' 1줄 플래그 — 하루 1회만 조회(Notion 부하 0)."""
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    today = now.date().isoformat()
    if rows is None and _raw_flag_done(db, today):
        return {"checked": False, "reason": "already_today", "count": 0, "line": ""}
    if rows is None:
        try:
            import mw_blog_handoff
            rows = mw_blog_handoff.query_all_rows()
        except Exception as error:  # noqa: BLE001
            log("WARN", f"[OSMU] 원자료함 상태 조회 실패: {str(error)[:120]}")
            return {"checked": False, "reason": "query_failed", "count": 0, "line": ""}
    stale = stale_raw_rows(rows, now)
    if rows is not None and db is not None:
        _raw_flag_mark(db, today, len(stale))
    line = ""
    if stale:
        titles = ", ".join(str(r.get("title") or "")[:20] for r in stale[:4])
        line = f"[블로그 원자료] '원자료 대기' 48시간 초과 {len(stale)}건 — 발행 즉시 '발행 완료'+URL 갱신 필요: {titles}"
        log("WARN", line[:300])
    return {"checked": True, "count": len(stale), "line": line,
            "pages": [str(r.get("page_id") or "") for r in stale]}


def reaction_assignment_ok(samples: int, median: float, value: float) -> bool:
    """반응 재배정 기준 — 채널별 최소 10건·14일 중앙값이 있고, 그 중앙값을 넘을 때만 재배정(1건 히트 금지)."""
    try:
        return int(samples) >= OSMU_MIN_SAMPLES and float(median) > 0 and float(value) > float(median)
    except (TypeError, ValueError):
        return False

