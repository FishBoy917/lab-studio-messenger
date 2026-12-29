# -*- coding: utf-8 -*-
"""mw_flyer_collect.py — 전단지 제휴 4차: 수동 JSON 입구 (2026-12-29 FC-1)

설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md §4-1 · §7 4차 FC-1
연결:
  사람이 상세페이지에서 실측한 값(가격·기간·공식 소재 URL·경로 등)을 JSON 1건으로 받아
  **구조 검증(네트워크 0)** → `row_hash` 계산(빈 값 금지) → `flyer_ingest` RPC(draft) 로 안전 적재한다.
  → 10:30 `flyer_daily` 가 draft 행을 집어 G-01~G-13 게이트(DB·허브 중복 사실 포함) → 카드·자산 → 게시 → 허브 카드로 이어 간다.

원칙
  · 브라우저 로그인 자동 수집 어댑터는 4차에서도 보류(뮤즈 의견) — 이 모듈에는 로그인·브라우저·HTTP 호출 0.
    (자동 수집 스위치 `AUTO_COLLECT_ENABLED = False` — 켜는 코드 없음 · 로그인 만료 감지 시 중단만.)
  · 전체 게이트 G-01~G-13 은 10:30 `flyer_daily` 가 draft 행을 집어 dup(DB 30일 창 · sns_logs · 허브 파일) 사실과
    함께 실행한다. 수집 시점에는 30일 중복·허브 겹침 사실을 알 수 없으므로 여기서 게이트를 두 번 돌리지 않는다.
  · 이 모듈의 검증은 "DB 제약·게이트에 걸리기 전에 사람 입력 실수를 먼저 잡는" 구조 검증이다:
      - 필수 키 · 타입(숫자·날짜·목록·불리언) · 제휴사 신원 짝(partner↔platform↔mall↔disclosure_key↔tracking_domain)
      - 트래킹 링크 형식(제휴사 접두·호스트 · 타사 단축 URL 반려 · 공백 금지)
      - 소재 호스트 허용목록 · official_media_type ↔ media_source ↔ video_available 짝
      - 유효기간 규칙(ongoing ↔ valid_until/revalidate_at · valid_from ≤ valid_until)
      - placeholder('확인 필요'·todo·tbd·미정 등) 금지 · hub_slug 형식 · policy_version 일치
      - row_hash 비어 있지 않음 — 입력에 row_hash 가 없거나 달라도 **항목 값으로 계산한 값으로 덮는다**(빈 row_hash 금지)
      - dedupe_key 가 비어 있으면 partner + 정규화 제목으로 만든다(같은 제목·같은 제휴사 → 같은 키)
  · 적재는 `mw_flyer_store.ingest` → `public.flyer_ingest` RPC 하나만 쓴다(pg_advisory_xact_lock 직렬화 + 30일 중복 창 원자 INSERT).
    RPC 가 거부하면(duplicate_30d · hub_slug_exists · constraint_violation) 그 결과를 그대로 돌려준다(행 0).

CLI (집 서버 worker 폴더에서)
  python mw_flyer_collect.py <상품.json>            # 검증 → flyer_ingest 적재 → 결과 JSON 출력
  python mw_flyer_collect.py <상품.json> --dry-run  # 검증만(DB 호출 0 · row_hash 확인)
  python mw_flyer_collect.py --template adpick      # 빈 뼈대(후보 목록 초안 — 신원 필드만 채워 둠)
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, timedelta, timezone

import mw_flyer_gate as G

KST = timezone(timedelta(hours=9))

AUTO_COLLECT_ENABLED = False          # 브라우저 로그인 자동 수집 — 4차 보류(뮤즈 의견) · 켜는 코드 없음

# 사람이 채우는 입력 필드(설계서 §3-2 컬럼 이름 그대로). account 는 받지 않는다(RPC 가 'commafinds' 고정).
TEXT_FIELDS = (
    "partner", "mall", "platform", "disclosure_key", "platform_label", "title",
    "price_text", "orig_text", "off_text", "season_reason",
    "source_url", "official_media_url", "official_media_type", "media_source",
    "video_checked_at", "media_sha256", "tracking_url", "tracking_domain", "hub_slug",
    "policy_version", "dedupe_key",
)
DATE_FIELDS = ("as_of", "valid_from", "valid_until", "revalidate_at")
BOOL_FIELDS = ("ongoing", "season_fit", "video_available")
INT_FIELDS = ("price", "orig_price", "discount_pct")
LIST_FIELDS = ("summary", "body_facts")
TAG_FIELDS = ("season_tags",)

PLACEHOLDER_TOKENS = tuple(G.PLACEHOLDER_TOKENS)
_THIRD_PARTY_SHORT_RE = re.compile(r"(bit\.ly|t\.co|goo\.gl|tinyurl\.com|is\.gd)/", re.I)
_WS_RE = re.compile(r"\s")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------- 정규화 도우미
def _to_int(value):
    """정수(또는 '10,000' 같은 숫자 문자열) → int. 실패면 None(호출부가 오류로 센다)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    text = str(value).replace(",", "").strip()
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return None


def _to_date_text(value):
    """날짜 → 'YYYY-MM-DD' 문자열(또는 빈 문자열). 형식이 아니면 원문 그대로 돌려줘 검증에서 걸리게 한다."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.astimezone(KST).date().isoformat() if value.tzinfo else value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _to_bool(value):
    """진짜 bool 만 받는다 — 문자열 'true'·1 같은 값은 None(오류) 으로 둔다."""
    if isinstance(value, bool):
        return value
    return None


def _to_str_list(value):
    """문자열 목록(또는 문자열 1개) → 공백 정리한 문자열 목록. 목록이 아니면 None(오류)."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return None
    out = []
    for item in value:
        if item is None:
            continue
        if isinstance(item, (dict, list, tuple, bool)):
            return None
        text = str(item).strip()
        if text:
            out.append(text)
    return out


def _has_placeholder(*values) -> bool:
    for value in values:
        items = value if isinstance(value, (list, tuple)) else [value]
        for item in items:
            text = str(item or "").strip().lower()
            if not text:
                continue
            for token in PLACEHOLDER_TOKENS:
                if token in text:
                    return True
    return False


def normalize(item: dict) -> dict:
    """입력 JSON → 표준 항목(모르는 키는 버린다 · account 는 받지 않는다)."""
    src = item if isinstance(item, dict) else {}
    out: dict = {}
    for key in TEXT_FIELDS:
        value = src.get(key)
        out[key] = "" if value is None else str(value).strip()
    for key in DATE_FIELDS:
        out[key] = _to_date_text(src.get(key))
    for key in BOOL_FIELDS:
        value = src.get(key)
        out[key] = value if isinstance(value, bool) else (False if value is None else value)
    for key in INT_FIELDS:
        value = src.get(key)
        out[key] = None if value is None or (isinstance(value, str) and not value.strip()) else _to_int(value)
    for key in LIST_FIELDS:
        out[key] = _to_str_list(src.get(key))
    for key in TAG_FIELDS:
        tags = _to_str_list(src.get(key))
        out[key] = sorted(set(tags)) if isinstance(tags, list) else tags
    raw = src.get("raw")
    out["raw"] = raw if isinstance(raw, dict) else ({} if raw is None else raw)
    # row_hash 는 입력값을 믿지 않는다 — 아래 prepare() 가 항목 값으로 계산해 채운다.
    return out


def make_dedupe_key(partner: str, title: str) -> str:
    """dedupe_key 기본값 — 제휴사 + 공백·기호를 뺀 소문자 제목(같은 제목·같은 제휴사 → 같은 키)."""
    norm = re.sub(r"[\s\W_]+", "", str(title or ""), flags=re.UNICODE).lower()
    return f"{str(partner or '').strip()}:{norm}" if norm else ""


# ---------------------------------------------------------------- 구조 검증 (네트워크 0)
def validate(item: dict) -> list:
    """표준 항목의 구조 검증 → 오류 목록(빈 목록이면 통과). DB·게이트 없이 알 수 있는 것만 본다."""
    errs: list = []
    if not isinstance(item, dict):
        return ["not_object"]

    partner = str(item.get("partner") or "").strip()
    spec = G.PARTNERS.get(partner)
    if spec is None:
        errs.append("partner_unknown:" + (partner or "empty"))

    # ---- 필수값
    missing = [k for k in ("platform", "disclosure_key", "platform_label", "title", "as_of", "source_url",
                           "official_media_url", "official_media_type", "media_source", "tracking_url",
                           "tracking_domain", "hub_slug") if not str(item.get(k) or "").strip()]
    facts = item.get("body_facts")
    if not isinstance(facts, list) or not [x for x in facts if str(x).strip()]:
        missing.append("body_facts")
    if item.get("price") is None:
        missing.append("price")
    if item.get("ongoing") is True:
        if not str(item.get("revalidate_at") or "").strip():
            missing.append("revalidate_at")
    else:
        for key in ("valid_from", "valid_until"):
            if not str(item.get(key) or "").strip():
                missing.append(key)
    if missing:
        errs.append("missing:" + ",".join(missing))

    # ---- 제휴사 신원 짝 (DB 교차 CHECK · 게이트 G-02 와 같은 표)
    if spec is not None:
        if str(item.get("platform") or "") != spec["platform"]:
            errs.append("platform_mismatch")
        if str(item.get("mall") or "") not in spec["malls"]:
            errs.append("mall_mismatch")
        if str(item.get("disclosure_key") or "") != spec["disclosure_key"]:
            errs.append("disclosure_key_mismatch")
        track = str(item.get("tracking_url") or "").strip()
        if _THIRD_PARTY_SHORT_RE.search(track):
            errs.append("short_url_third_party")
        if str(item.get("tracking_domain") or "") != spec["tracking_domain"]:
            errs.append("tracking_domain_mismatch")
        elif G.host_of(track) != spec["tracking_domain"]:
            errs.append("tracking_domain_mismatch")
        elif not track.startswith(spec["tracking_prefix"]) or len(track) <= len(spec["tracking_prefix"]):
            errs.append("tracking_url_format")
        if _WS_RE.search(track):
            errs.append("tracking_url_format")

    # ---- placeholder 금지
    for key in ("title", "platform_label", "price_text", "orig_text", "off_text", "season_reason",
                "summary", "body_facts", "source_url", "official_media_url", "tracking_url"):
        if _has_placeholder(item.get(key)):
            errs.append("placeholder:" + key)
            break

    # ---- 날짜 형식
    for key in DATE_FIELDS:
        text = str(item.get(key) or "").strip()
        if not text:
            continue
        if not _DATE_RE.match(text):
            errs.append("date_format:" + key)
            continue
        try:
            date.fromisoformat(text)
        except ValueError:
            errs.append("date_format:" + key)

    # ---- 숫자 규칙
    price = item.get("price")
    orig = item.get("orig_price")
    pct = item.get("discount_pct")
    if price is not None and (not isinstance(price, int) or isinstance(price, bool) or price < 0):
        errs.append("price_invalid")
    if orig is not None and (not isinstance(orig, int) or isinstance(orig, bool) or orig < 0):
        errs.append("orig_price_invalid")
    if pct is not None and (not isinstance(pct, int) or isinstance(pct, bool) or pct < 0 or pct > 100):
        errs.append("discount_pct_invalid")
    if isinstance(price, int) and isinstance(orig, int) and not isinstance(price, bool) and not isinstance(orig, bool):
        if price == 0:
            if orig not in (0, None) or pct not in (0, None):
                errs.append("discount_pct_invalid")
        elif orig > price:
            expect = round((1 - float(price) / float(orig)) * 100)
            if pct is None or abs(int(pct) - expect) > 1:
                errs.append("discount_pct_invalid")
        else:
            errs.append("orig_price_invalid")
    elif isinstance(price, int) and not isinstance(price, bool) and price > 0:
        errs.append("orig_price_invalid")

    # ---- 목록·불리언
    if not isinstance(item.get("summary"), list):
        errs.append("summary_invalid")
    if not isinstance(item.get("body_facts"), list):
        errs.append("body_facts_invalid")
    tags = item.get("season_tags")
    if not isinstance(tags, list) or not tags:
        errs.append("season_tags_invalid")
    elif any(str(t) not in G.SEASONS for t in tags):
        errs.append("season_tags_invalid")
    for key in BOOL_FIELDS:
        if not isinstance(item.get(key), bool):
            errs.append(key + "_invalid")
    if not isinstance(item.get("raw"), dict):
        errs.append("raw_invalid")

    # ---- 유효기간 (DB validity CHECK 와 같은 규칙)
    ongoing = item.get("ongoing")
    valid_from = str(item.get("valid_from") or "")[:10]
    valid_until = str(item.get("valid_until") or "")[:10]
    revalidate_at = str(item.get("revalidate_at") or "")[:10]
    if ongoing is True:
        if valid_until:
            errs.append("validity_invalid")
        if not revalidate_at:
            errs.append("validity_invalid")
    elif ongoing is False:
        if not valid_from or not valid_until:
            errs.append("validity_invalid")
        elif valid_from > valid_until:
            errs.append("validity_invalid")

    # ---- 소재 (DB media CHECK · 게이트 G-03 짝)
    media_type = str(item.get("official_media_type") or "")
    media_source = str(item.get("media_source") or "")
    if media_type not in ("video", "image"):
        errs.append("media_type_invalid")
    if media_source not in ("official_detail_video", "official_detail_gallery"):
        errs.append("media_source_invalid")
    if "review" in media_source.lower() or "review" in str(item.get("official_media_url") or "").lower():
        errs.append("review_media_forbidden")
    video_available = item.get("video_available")
    if not str(item.get("video_checked_at") or "").strip():
        errs.append("video_checked_missing")
    if video_available is True:
        if media_type != "video" or media_source != "official_detail_video":
            errs.append("video_must_be_used")
    elif video_available is False:
        if media_type == "video" or media_source != "official_detail_gallery":
            errs.append("media_type_mismatch")
    if spec is not None:
        source_url = str(item.get("source_url") or "").strip()
        media_url = str(item.get("official_media_url") or "").strip()
        if source_url and not G.host_allowed(source_url, spec["hosts"]):
            errs.append("media_host_not_allowed")
        if media_url and not G.host_allowed(media_url, spec["hosts"]):
            errs.append("media_host_not_allowed")

    # ---- hub_slug · policy_version · 미디어 해시
    if not G.HUB_SLUG_RE.match(str(item.get("hub_slug") or "")):
        errs.append("hub_slug_format")
    policy = str(item.get("policy_version") or "").strip()
    if policy and policy != G.POLICY_VERSION:
        errs.append("policy_version_mismatch")
    sha = str(item.get("media_sha256") or "").strip().lower()
    if sha and not _SHA_RE.match(sha):
        errs.append("media_sha256_invalid")
    return errs


# ---------------------------------------------------------------- 준비(검증 → row_hash · 기본값)
def prepare(item: dict, *, today: date | None = None) -> dict:
    """normalize → validate → policy_version 기본값 · dedupe_key 기본값 → row_hash 계산(빈 값 금지).
    반환 {ok, errors, item}. ok=False 면 DB 적재 금지."""
    norm = normalize(item)
    errs = validate(norm)
    if not str(norm.get("policy_version") or "").strip():
        norm["policy_version"] = G.POLICY_VERSION
    if not str(norm.get("dedupe_key") or "").strip():
        norm["dedupe_key"] = make_dedupe_key(norm.get("partner") or "", norm.get("title") or "")
    if not str(norm.get("dedupe_key") or "").strip():
        errs.append("dedupe_key_missing")
    # row_hash — 항목 값으로 계산한 값으로 항상 덮는다(입력 row_hash 무시 · 빈 row_hash 금지)
    digest = ""
    try:
        digest = G.row_hash(norm)
    except Exception:  # noqa: BLE001
        digest = ""
    if not re.match(G.SHA256_RE, str(digest or "")):
        errs.append("row_hash_missing")
    norm["row_hash"] = str(digest or "")
    return {"ok": not errs, "errors": errs, "item": norm}


# ---------------------------------------------------------------- 적재 (flyer_ingest RPC)
def ingest_item(db, item: dict, *, today: date | None = None) -> dict:
    """검증(구조 + row_hash) → `mw_flyer_store.ingest`(flyer_ingest RPC · draft) 로 적재.
    실패 시 reason: invalid(errors) | duplicate_30d | hub_slug_exists | constraint_violation | …"""
    import mw_flyer_store as STORE

    prep = prepare(item, today=today)
    if not prep["ok"]:
        return {"ok": False, "reason": "invalid", "errors": prep["errors"], "item": prep["item"]}
    try:
        result = STORE.ingest(db, prep["item"])
    except Exception as error:  # noqa: BLE001 — RPC·DB 오류는 결과로 돌려준다
        return {"ok": False, "reason": "rpc_error", "detail": f"{type(error).__name__}: {str(error)[:200]}",
                "errors": [], "item": prep["item"]}
    out = dict(result or {})
    out.setdefault("errors", [] if out.get("ok") else [str(out.get("reason") or "ingest_failed")])
    out["row_hash"] = prep["item"]["row_hash"]
    out["dedupe_key"] = prep["item"].get("dedupe_key") or ""
    return out


def ingest_json(db, text: str, *, today: date | None = None) -> dict:
    """JSON 문자열 → 검증 → 적재. JSON 파싱 실패는 bad_json(행 0)."""
    try:
        data = json.loads(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False))
    except (TypeError, ValueError) as error:
        return {"ok": False, "reason": "bad_json", "errors": ["bad_json: " + str(error)[:120]]}
    if not isinstance(data, dict):
        return {"ok": False, "reason": "bad_json_shape", "errors": ["JSON 최상위는 객체 1개여야 합니다"]}
    return ingest_item(db, data, today=today)


def ingest_file(db, path, *, today: date | None = None) -> dict:
    """JSON 파일 → 검증 → 적재 (BOM 허용 · utf-8)."""
    try:
        with open(str(path), "r", encoding="utf-8-sig") as handle:
            text = handle.read()
    except OSError as error:
        return {"ok": False, "reason": "file_error", "errors": [str(error)[:160]]}
    return ingest_json(db, text, today=today)


# ---------------------------------------------------------------- 후보 목록 초안 (빈 뼈대)
def template(partner: str) -> dict:
    """수동 입력용 빈 뼈대 — 제휴사 신원 필드(platform·mall·disclosure_key·tracking_domain·라벨)만 채워 둔다.
    빈 칸을 채우지 않으면 prepare() 가 missing:* 로 거부한다(placeholder 금지)."""
    spec = G.PARTNERS.get(str(partner or "").strip())
    if spec is None:
        return {"ok": False, "reason": "partner_unknown:" + str(partner or "")}
    mall = next((m for m in spec["malls"] if m), "")
    return {"ok": True, "item": {
        "partner": spec["partner"], "mall": mall, "platform": spec["platform"],
        "disclosure_key": spec["disclosure_key"], "platform_label": spec["label"],
        "tracking_domain": spec["tracking_domain"],
        "title": "", "summary": [], "body_facts": [],
        "price": None, "orig_price": None, "discount_pct": None,
        "price_text": "", "orig_text": "", "off_text": "",
        "as_of": "", "valid_from": "", "valid_until": "", "ongoing": False, "revalidate_at": "",
        "season_tags": [], "season_fit": False, "season_reason": "",
        "source_url": "", "official_media_url": "", "official_media_type": "image",
        "media_source": "official_detail_gallery",
        "video_available": False, "video_checked_at": "", "media_sha256": "",
        "tracking_url": "", "hub_slug": "", "dedupe_key": "",
        "policy_version": G.POLICY_VERSION, "raw": {},
    }}


# ---------------------------------------------------------------- CLI
def _make_db():
    import os
    from mw_core import DB, DEFAULT_REF, load_env

    load_env()
    token = str(os.environ.get("SUPABASE_PAT", "") or "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")
    ref = str(os.environ.get("LAB_REF", DEFAULT_REF) or DEFAULT_REF).strip()
    return DB(ref, token)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("사용법: python mw_flyer_collect.py <상품.json> [--dry-run] | --template <partner>")
        return 2
    if args[0] == "--template":
        partner = args[1] if len(args) > 1 else ""
        print(json.dumps(template(partner), ensure_ascii=False, indent=1))
        return 0 if template(partner).get("ok") else 1
    dry = "--dry-run" in args
    path = next((a for a in args if not a.startswith("--")), "")
    if not path:
        print("사용법: python mw_flyer_collect.py <상품.json> [--dry-run]")
        return 2
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            text = handle.read()
    except OSError as error:
        print(json.dumps({"ok": False, "reason": "file_error", "errors": [str(error)[:160]]}, ensure_ascii=False))
        return 1
    if dry:
        try:
            data = json.loads(text)
        except ValueError as error:
            print(json.dumps({"ok": False, "reason": "bad_json", "errors": [str(error)[:120]]}, ensure_ascii=False))
            return 1
        prep = prepare(data if isinstance(data, dict) else {})
        out = {"ok": prep["ok"], "errors": prep["errors"], "row_hash": prep["item"].get("row_hash", ""),
               "dedupe_key": prep["item"].get("dedupe_key", ""), "dry_run": True}
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0 if prep["ok"] else 1
    result = ingest_file(_make_db(), path)
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
