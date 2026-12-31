# -*- coding: utf-8 -*-
"""selfcheck_sns_accounts.py — @alzzajikgu 7:3 SNS 자동 연동(AZ) 자체점검 (2026-12-25)

DB·네트워크·외부패키지 없음: mw_sns 의 DB 호출과 모델·링크 점검을 가짜로 바꿔 계정별 7:3(최근 10건)·14일 중복 창·
[홍보 후속] 초안 제한(Threads 계정 있는 채널만, gakkeum daily 링크 없음)을 확인한다.
통과 → SELFCHECK OK · exit 0, 실패 → 목록 출력 · exit 1
"""
import inspect
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_sns as S  # noqa: E402

fails = []
total = [0]


def check(name, ok, detail=""):
    total[0] += 1
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeQ:
    """q(sql) 호출을 기록하고 정해 둔 응답을 돌려준다."""
    def __init__(self, rows=None, claim=None):
        self.rows = rows or []
        self.claim = claim if claim is not None else [{"id": "t1"}]
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.lab_settings" in sql:
            return [{"rows": []}]      # 2026-12-30 PPAUSE — 상품 제휴 중지 스위치 기본(행 없음 → active)
        if "from public.sns_logs" in sql or "from public.tasks where title" in sql:
            return [{"rows": self.rows}]
        if "returning id::text as id" in sql:
            return self.claim
        return []


def _validate_ok(w):
    try:
        import mw_sns_post as P
        ok, _reason = P.validate_draft({"kind": w.get("kind"), "body": w.get("body") or "",
                                        "first_comment": w.get("first_comment") or "",
                                        "link_url": w.get("link_url") or ""})
        return bool(ok)
    except Exception:  # noqa: BLE001
        return False


try:
    # ------------------------------------------------ 1) 계정 묶음(같은 Meta 계정 → 같은 7:3 창)
    check("account_channels commafinds → 자기만", S.account_channels("commafinds") == ("commafinds",))
    check("account_channels comma → comma·gakkeum", S.account_channels("comma") == ("comma", "gakkeum"))
    check("account_channels gakkeum → comma·gakkeum", S.account_channels("gakkeum") == ("comma", "gakkeum"))
    check("account_channels 계정 없는 채널은 자기만", S.account_channels("lighthouse") == ("lighthouse",))
    check("account_channels 빈 값 → 기본 계정(comma·gakkeum)", S.account_channels("") == ("comma", "gakkeum"))
    check("sns_account_channels = comma·commafinds·gakkeum",
          tuple(sorted(S.sns_account_channels())) == ("comma", "commafinds", "gakkeum"))

    # ------------------------------------------------ 2) recent_kind_counts — 계정 단위 7:3
    db = FakeQ(rows=[{"kind": "daily"}, {"kind": "daily"}, {"kind": "ad"}, {"kind": "daily"}])
    c = S.recent_kind_counts(db, "commafinds")
    check("recent_kind_counts commafinds SQL 계정 필터 · 2026-12-30 v1.1 posted 만(draft·pending·approved 제외)",
          len(db.sqls) == 1 and "channel in ('commafinds')" in db.sqls[0]
          and "status = 'posted'" in db.sqls[0] and "status in ('draft','posted')" not in db.sqls[0]
          and "limit 10" in db.sqls[0])
    check("recent_kind_counts 반환", c == {"daily": 3, "ad": 1, "total": 4}, str(c))
    db = FakeQ(rows=[])
    S.recent_kind_counts(db, "comma")
    check("recent_kind_counts comma 는 comma·gakkeum 합산", "channel in ('comma', 'gakkeum')" in db.sqls[0])
    db = FakeQ(rows=[])
    S.recent_kind_counts(db)
    check("recent_kind_counts 채널 없으면 기존 전체(호환)", "channel in" not in db.sqls[0])

    # ------------------------------------------------ 3) run_promo — 채널(계정) 기준 7:3 판정
    calls = {}
    orig = (S.recent_kind_counts, S.check_links, S.generate_daily_drafts, S.pick_ad_product,
            S.generate_ad_draft, S.write_log, S.log)
    try:
        S.check_links = lambda urls: [{"url": urls[0], "status": 200, "ok": True, "note": "ok"}]
        S.recent_kind_counts = lambda db_, channel=None: (calls.setdefault("ratio", []).append(channel)
                                                          or {"daily": 7, "ad": 2, "total": 9})
        S.generate_daily_drafts = lambda db_, n=2, channel="comma": [
            {"topic": "주제1", "body": "본문", "model": "m", "platform": "threads"}]
        S.pick_ad_product = lambda db_, channel="comma": (calls.setdefault("product", []).append(channel) or None)
        S.write_log = lambda db_, **kw: (calls.setdefault("logs", []).append(kw) or "id-1")
        S.log = lambda *a, **k: None
        res = S.run_promo(FakeQ(), "promo-bg-1600", "2026-12-25", channel="commafinds")
        check("run_promo 7:3 판정은 계정(채널) 기준", calls.get("ratio") == ["commafinds"], str(calls.get("ratio")))
        check("run_promo 광고 허용(광고 2 < 3) · 상품 조회 commafinds",
              res.get("evidence", {}).get("ad_allowed") is True and calls.get("product") == ["commafinds"])
        check("run_promo 일상 초안 channel=commafinds 기록",
              len(calls.get("logs", [])) == 1 and calls["logs"][0].get("channel") == "commafinds")
        calls.clear()
        S.recent_kind_counts = lambda db_, channel=None: (calls.setdefault("ratio", []).append(channel)
                                                          or {"daily": 6, "ad": 3, "total": 9})
        res = S.run_promo(FakeQ(), "promo-bg-1000", "2026-12-25", channel="comma")
        check("run_promo 광고 3건이면 광고 초안 없음(7:3 한도)",
              res.get("evidence", {}).get("ad_allowed") is False and calls.get("product") is None)
    finally:
        (S.recent_kind_counts, S.check_links, S.generate_daily_drafts, S.pick_ad_product,
         S.generate_ad_draft, S.write_log, S.log) = orig

    # ------------------------------------------------ 4) _recent_topics — 계정별 · 14일 창
    db = FakeQ(rows=[{"topic": "주제1"}])
    topics = S._recent_topics(db, "commafinds")
    check("_recent_topics 계정·14일 창 SQL",
          topics == ["주제1"] and "channel in ('commafinds')" in db.sqls[0]
          and "interval '14 days'" in db.sqls[0] and "status in ('posted','draft','pending','approved')" in db.sqls[0])
    db = FakeQ(rows=[])
    S._recent_topics(db)
    check("_recent_topics 채널 없으면 필터 없음", "channel in" not in db.sqls[0])

    check("TOPIC_POOL 140개(2026-12-30 v1.1 · 중복 없음 · 계정 2개 × 5건/일 × 14일 중복 방지)",
          len(S.TOPIC_POOL) == 140 and len(set(S.TOPIC_POOL)) == 140,
          f"{len(S.TOPIC_POOL)}/{len(set(S.TOPIC_POOL))}")

    seen = {}
    orig_rt, orig_gen = S._recent_topics, S._generate
    try:
        S._recent_topics = lambda db_, channel=None: (seen.setdefault("rt", []).append(channel) or [])
        S._generate = lambda persona, prompt: ("일상 본문입니다. 오늘은 원룸 창문 결로 이야기를 해볼까요? 어떻게 생각하시나요?",
                                               "groq:test")
        out = S.generate_daily_drafts(FakeQ(), 2, "commafinds")
        check("generate_daily_drafts 는 계정 최근 주제로 거른다",
              seen.get("rt") == ["commafinds"] and len(out) == 2
              and len({d["topic"] for d in out}) == 2)
    finally:
        S._recent_topics, S._generate = orig_rt, orig_gen

    # ------------------------------------------------ 5) process_promo_followups — 계정 있는 채널만 · gakkeum 링크 없는 daily
    orig_cl, orig_wl, orig_gad = S.check_links, S.write_log, S.generate_ad_draft
    written = []
    link_calls = []
    try:
        S.check_links = lambda urls: (link_calls.append(urls)
                                      or [{"url": urls[0], "status": 200, "ok": True, "note": "ok"}])
        S.write_log = lambda db_, **kw: (written.append(kw) or "log-1234")
        S.generate_ad_draft = lambda db_, product, ch=None: {
            "body": "※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n상품 소개 본문입니다.",
            "first_comment": "👉 https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n#광고",
            "model": "groq:test", "topic": product.get("title"), "link": "https://example.com/hub"}

        # (a) 계정 없는 채널 — 초안을 만들지 않고 task 에 표시만 남긴다(다음 tick 에 다시 조회되지 않게)
        task_lh = {"id": "11111111-1111-1111-1111-111111111111",
                   "title": "[홍보 후속] 등대지기 · 2027년 국민연금 달라져요",
                   "description": "- 채널: 등대지기 (lighthouse)\n- 업로드 영상 ID: Wi1RNIH8tX8", "status": "pending"}
        db_lh = FakeQ(rows=[task_lh])
        n = S.process_promo_followups(db_lh)
        check("followup 계정 없는 채널(lighthouse) 초안 0", n == 0 and not written)
        check("followup 계정 없는 채널 task 표시(재조회 제외)",
              any("update public.tasks" in s and "Threads 계정이 없는 채널(lighthouse)" in s and "[mw_sns]" in s
                  for s in db_lh.sqls)
              and not any("insert into public.sns_logs" in s for s in db_lh.sqls))

        # (b) gakkeum — daily 후속 글에 URL 을 넣지 않는다(skipped_url 방지)
        written.clear()
        link_calls.clear()
        task_gk = {"id": "22222222-2222-2222-2222-222222222222",
                   "title": "[홍보 후속] 오늘의 한 장 · 2027년 복권제도, 이렇게 바뀐다",
                   "description": "- 채널: 오늘의 한 장 (gakkeum)\n- 업로드 영상 ID: 8izDzhOuWlM", "status": "pending"}
        db_gk = FakeQ(rows=[task_gk])
        n = S.process_promo_followups(db_gk)
        check("followup gakkeum 초안 1건", n == 1 and len(written) == 1)
        w = written[0] if written else {}
        body = str(w.get("body") or "")
        check("followup gakkeum daily 본문 URL 없음(validate_draft 'url' 회피)",
              w.get("kind") == "daily" and "http" not in body and "👉" not in body and "전문몰" not in body)
        check("followup gakkeum 링크 없음 — link_url '' · link_ok None · link_status None",
              w.get("link_url") == "" and w.get("link_ok") is None and w.get("link_status") is None
              and (w.get("evidence") or {}).get("link_check", {}).get("note") == "no_link_daily")
        check("followup gakkeum 링크 점검 호출 없음", len(link_calls) == 0)
        check("followup gakkeum validate_draft 통과", _validate_ok(w))
        check("followup gakkeum [mw_sns] 블록에 '링크 없음'",
              any("update public.tasks" in s and "링크 없음" in s and "[mw_sns]" in s for s in db_gk.sqls))

        # (c) 쇼핑 채널(comma) — 기존 그대로 링크 있는 광고 초안
        written.clear()
        link_calls.clear()
        task_cm = {"id": "33333333-3333-3333-3333-333333333333",
                   "title": "[홍보 후속] 쉼표의자리 · 브리타 필터 3개",
                   "description": "- 채널: 쉼표의자리 (comma)\n- 업로드 영상 ID: B6jBVO6RQOw", "status": "pending"}
        db_cm = FakeQ(rows=[task_cm])
        n = S.process_promo_followups(db_cm)
        w = written[0] if written else {}
        check("followup 쇼핑 comma: 본문 링크 0 + 첫 줄 대가성 고지 + first_comment 에 링크·대가성 고지(2026-12-29 TF)",
              n == 1 and w.get("kind") == "ad" and bool(w.get("link_url")) and w.get("link_ok") is True
              and "👉" not in str(w.get("body") or "") and "http" not in str(w.get("body") or "")
              and str(w.get("body") or "").startswith("※ 쿠팡 파트너스")
              and "👉 https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma" in str(w.get("first_comment") or "")
              and "수수료를 받습니다" in str(w.get("first_comment") or "")
              and _validate_ok(w))

        # (d) 2026-12-25 SHP — 직구(commafinds) 후속: 알리 상품에 '쿠팡 파트너스' 문구 금지
        written.clear()
        seen_args = []
        S.generate_ad_draft = lambda db_, product, ch=None: (seen_args.append((dict(product), ch)) or None)
        task_cf = {"id": "44444444-4444-4444-4444-444444444444",
                   "title": "[홍보 후속] 쉼표 직구템 · UGREEN 블루투스 무선 마우스",
                   "description": "- 채널: 쉼표 직구템 (commafinds)\n- 업로드 영상 ID: SQPVm2diIcI", "status": "pending"}
        db_cf = FakeQ(rows=[task_cf])
        n = S.process_promo_followups(db_cf)
        w = written[0] if written else {}
        body = str(w.get("body") or "")
        check("followup commafinds(알리): generate_ad_draft 에 affiliate_platform=aliexpress 전달",
              n == 1 and len(seen_args) == 1 and seen_args[0][0].get("affiliate_platform") == "aliexpress",
              str(seen_args)[:120])
        check("followup commafinds(알리) 템플릿: 알리익스프레스 어필리에이트 문구 · 쿠팡 파트너스 없음",
              "알리익스프레스 어필리에이트" in body and "쿠팡 파트너스" not in body and "수수료를 받습니다" in body,
              body[-90:])
        check("followup commafinds(알리) 템플릿 validate_draft 통과", _validate_ok(w))
        check("followup commafinds(알리) 템플릿: 본문 링크 0 · 첫 줄 대가성 고지 · first_comment 에 알리 어필리에이트 고지 + 허브 링크 + #광고",
              "http" not in body and "👉" not in body
              and body.startswith("※ 알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.\n\n")
              and "알리익스프레스 어필리에이트" in str(w.get("first_comment") or "")
              and "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=commafinds" in str(w.get("first_comment") or "")
              and "#광고" in str(w.get("first_comment") or ""),
              str(w.get("first_comment") or "")[-120:])
    finally:
        S.check_links, S.write_log, S.generate_ad_draft = orig_cl, orig_wl, orig_gad

    # ------------------------------------------------ 5b) 2026-12-25 SHP — 대가성 문구 판매처 분기(알리=어필리에이트 · 쿠팡=파트너스)
    check("channel_affiliate_platform: comma→coupang · commafinds→aliexpress · 모르는 채널→other",
          S.channel_affiliate_platform("comma") == "coupang" and S.channel_affiliate_platform("commafinds") == "aliexpress"
          and S.channel_affiliate_platform("") == "other")
    check("ad_disclosure: 알리=알리익스프레스 어필리에이트 · 쿠팡=쿠팡 파트너스 · 그 외=제휴 링크 문구(모두 '수수료를 받습니다' 포함)",
          "알리익스프레스 어필리에이트" in S.ad_disclosure("aliexpress") and "쿠팡 파트너스" not in S.ad_disclosure("aliexpress")
          and "쿠팡 파트너스" in S.ad_disclosure("coupang")
          and all("수수료를 받습니다" in S.ad_disclosure(x) for x in ("aliexpress", "coupang", "other")))
    # 2026-12-29 TF — 오늘의집·텐핑 확정 문구 추가(hub-partners.json disclosures 원문 그대로 · 링크 도메인으로도 인식)
    check("ad_disclosure: 오늘의집(ohou·ozip.me)·텐핑(tenping·poery.me) 확정 문구 — 일반 폴백 아님",
          S.ad_disclosure("ohou") == "이 포스팅은 오늘의집 큐레이터 활동의 일환으로, 구매시 이에 따른 일정액의 수수료를 제공받습니다."
          and S.ad_disclosure("https://ozip.me/FcJvfq9?af") == S.ad_disclosure("ohou")
          and S.ad_disclosure("tenping") == "이 포스팅은 텐핑 소문내기 활동의 일환으로, 광고주로부터 경제적 대가(수수료)를 제공받습니다."
          and S.ad_disclosure("https://poery.me/t8hh7izdpg") == S.ad_disclosure("tenping")
          and "오늘의집" not in S.ad_disclosure("other") and "텐핑" not in S.ad_disclosure("other"))
    check("is_disclosure_line: 고지 줄만 True(판매처 문구·오늘의집·텐핑) · 일반 문장 False",
          S.is_disclosure_line(S.ad_disclosure("coupang")) and S.is_disclosure_line(S.ad_disclosure("aliexpress"))
          and S.is_disclosure_line(S.ad_disclosure("ohou")) and S.is_disclosure_line(S.ad_disclosure("tenping"))
          and not S.is_disclosure_line("3년 동안 알리에서 11번 반복해서 산 맥심 모카골드입니다.")
          and not S.is_disclosure_line("수수료 관련 문의는 고객센터로"))
    # 2026-12-29 TF — notes/affiliate-platform-policy-gate-20261229.md 마스터 표: 8개 제휴사 대가성 문구
    check("ad_disclosure 8개 제휴사 일치 — 쿠팡·알리·오늘의집·텐핑·테무·네이버·애드픽 + 그 외(모두 '수수료' 포함)",
          "테무 제휴" in S.ad_disclosure("temu") and "네이버 쇼핑 커넥트" in S.ad_disclosure("naver")
          and "애드픽 쇼핑메이트" in S.ad_disclosure("adpick")
          and S.ad_disclosure("https://www.temu.com/kr/x") == S.ad_disclosure("temu")
          and S.ad_disclosure("naver_brand") == S.ad_disclosure("naver")
          and S.ad_disclosure("https://adpick.co.kr/x") == S.ad_disclosure("adpick")
          and S.ad_disclosure("ohou") == S.ad_disclosure("https://ozip.me/FcJvfq9?af")
          and all("수수료" in S.ad_disclosure(k) for k in ("coupang", "aliexpress", "ohou", "tenping", "temu", "naver", "adpick", "other"))
          and all(S.is_disclosure_line(S.ad_disclosure(k)) for k in ("coupang", "aliexpress", "ohou", "tenping", "temu", "naver", "adpick")),
          S.ad_disclosure("temu") + " | " + S.ad_disclosure("naver") + " | " + S.ad_disclosure("adpick"))
    fc_txt = S.first_comment_text("https://example.com/hub?ch=comma", "coupang")
    check("first_comment_text: 추적 링크 + 판매처 대가성 고지 + #광고 (본문 링크 0 규칙)",
          fc_txt.split("\n")[0] == "👉 https://example.com/hub?ch=comma"
          and "쿠팡 파트너스" in fc_txt and "수수료를 받습니다" in fc_txt
          and fc_txt.split("\n")[-1] == "#광고"
          and S.first_comment_text("", "coupang") == "" and "쿠팡 파트너스" not in S.first_comment_text("https://x", "aliexpress")
          and "알리익스프레스 어필리에이트" in S.first_comment_text("https://x", "aliexpress"), fc_txt)
    prompts = []
    orig_gen = S._generate
    try:
        S._generate = lambda persona, prompt: (prompts.append(prompt) or "UGREEN 무선 마우스 소개 글입니다. 좋은 제품이에요.", "groq:test")
        d_ali = S.generate_ad_draft(FakeQ(), {"title": "UGREEN 무선 마우스", "channel": "commafinds",
                                               "affiliate_platform": "aliexpress"}, "commafinds")
        pr_ali = prompts[-1] if prompts else ""
        d_cp = S.generate_ad_draft(FakeQ(), {"title": "브리타 필터", "channel": "comma",
                                              "affiliate_platform": "coupang"}, "comma")
        pr_cp = prompts[-1] if prompts else ""
    finally:
        S._generate = orig_gen
    check("generate_ad_draft: 프롬프트·본문 자동 첨부 모두 판매처 문구 — 알리 상품에 '쿠팡 파트너스' 없음",
          bool(d_ali) and "알리익스프레스 어필리에이트" in pr_ali and "쿠팡 파트너스" not in pr_ali
          and "알리익스프레스 어필리에이트" in (d_ali or {}).get("body", "") and "쿠팡 파트너스" not in (d_ali or {}).get("body", "")
          and "쿠팡 파트너스" in pr_cp and "쿠팡 파트너스" in (d_cp or {}).get("body", ""),
          (pr_ali[:80] if pr_ali else "") + " || " + ((d_ali or {}).get("body", "")[-80:]))
    check("generate_ad_draft: 대가성 고지가 본문 첫 줄(더보기 전) · 링크 0 · first_comment 분리 (2026-12-29 TF)",
          (d_ali or {}).get("body", "").startswith("※ 알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.\n\n")
          and (d_cp or {}).get("body", "").startswith("※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n")
          and "http" not in (d_ali or {}).get("body", "") and "http" not in (d_cp or {}).get("body", "")
          and "👉 https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=commafinds" in (d_ali or {}).get("first_comment", "")
          and "대가성 문구(본문 첫 줄 · 글자 그대로)" in pr_ali and "링크 주소(URL)는 본문에 쓰지 않는다" in pr_ali,
          ((d_ali or {}).get("body", "")[:70]) + " || " + ((d_ali or {}).get("first_comment", ""))[:60])
    # 모델이 고지를 맨 끝에 썼어도 첫 줄로 옮긴다(중복 고지 줄 제거)
    prompts.clear()
    try:
        S._generate = lambda persona, prompt: (prompts.append(prompt) or "상품 설명입니다. 정말 좋아요. ※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.", "groq:test")
        d_tail = S.generate_ad_draft(FakeQ(), {"title": "브리타 필터", "channel": "comma", "affiliate_platform": "coupang"}, "comma")
    finally:
        S._generate = orig_gen
    check("generate_ad_draft: 모델이 고지를 끝에 써도 첫 줄로 이동·고지 줄 1개만",
          (d_tail or {}).get("body", "").startswith("※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n상품 설명입니다.")
          and (d_tail or {}).get("body", "").count("수수료") == 1, ((d_tail or {}).get("body", ""))[:120])

    # ------------------------------------------------ 6) write_log — 링크 없음(None) 이 실제 INSERT SQL 에서 null 로 나간다
    wsqls = []

    class WriteDB:
        def q(self, sql):
            wsqls.append(sql)
            return [{"id": "log-9"}]

    row_id = S.write_log(WriteDB(), source="followup", slot_key="", channel="gakkeum", platform="threads",
                         kind="daily", topic="오늘의 한 장 · 제목", body="영상에서 자세히 다뤘습니다.",
                         link_url="", link_status=None, link_ok=None, status="draft",
                         evidence={"link_check": {"note": "no_link_daily"}})
    check("write_log 링크 없음 → link_status·link_ok null 리터럴(sns_logs 두 컬럼 nullable)",
          row_id == "log-9" and len(wsqls) == 1 and ", '', '', null, null, 'draft', ''" in wsqls[0]
          and "first_comment" in wsqls[0]
          and "'gakkeum'" in wsqls[0] and "'followup'" in wsqls[0],
          (wsqls[0][:260] if wsqls else "no sql"))
    wsqls.clear()
    S.write_log(WriteDB(), source="followup", slot_key="", channel="comma", platform="threads",
                kind="ad", topic="상품", body="본문", link_url="https://example.com/hub",
                link_status=200, link_ok=True, status="draft", evidence={})
    check("write_log 링크 있음 → link_status·link_ok 그대로(200·true)",
          len(wsqls) == 1 and "'https://example.com/hub', 200, true, 'draft'" in wsqls[0],
          (wsqls[0][:260] if wsqls else "no sql"))
    wsqls.clear()
    S.write_log(WriteDB(), source="routine", slot_key="promo-1000", channel="comma", platform="threads",
                kind="ad", topic="상품", body="본문",
                first_comment="👉 https://example.com/hub\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n#광고",
                link_url="https://example.com/hub", link_status=200, link_ok=True, status="draft", evidence={})
    check("write_log first_comment 컬럼 저장 — 본문(링크 0)과 분리 INSERT",
          len(wsqls) == 1 and "first_comment" in wsqls[0] and "👉 https://example.com/hub" in wsqls[0]
          and wsqls[0].index("👉 https://example.com/hub") < wsqls[0].index("'https://example.com/hub', 200"),
          (wsqls[0][:300] if wsqls else "no sql"))

    # ------------------------------------------------ 2026-12-29 SEP — SNS 채널 분리(유형별 플랫폼 기준표 · 전단지 IG 제외)
    check("sns_content_type 별칭 — 내수·직구→product · 일상→daily · 정보→info · 전단지/제휴전단지→flyer · 쿠팡 트래블→travel",
          S.sns_content_type("내수") == "product" and S.sns_content_type("직구") == "product"
          and S.sns_content_type("전단지") == "flyer" and S.sns_content_type("제휴전단지") == "flyer"
          and S.sns_content_type("쿠팡 트래블") == "travel" and S.sns_content_type("일상") == "daily"
          and S.sns_content_type("정보") == "info" and S.sns_content_type("flyer") == "flyer"
          and S.sns_content_type("상품영상") == "product",
          str([S.sns_content_type(x) for x in ("내수", "직구", "전단지", "제휴전단지", "쿠팡 트래블", "일상", "정보", "상품영상")]))
    check("모호한 별칭 없음 — '제휴'·'영상'·'글'·'상품'은 별칭 아님(상품·전단지 구분 모호 → 기준 키 그대로)",
          S.sns_content_type("제휴") == "제휴" and S.sns_content_type("영상") == "영상"
          and S.sns_content_type("글") == "글" and S.sns_content_type("상품") == "상품"
          and "제휴" not in S.SNS_CONTENT_TYPE_ALIASES and "영상" not in S.SNS_CONTENT_TYPE_ALIASES,
          str([S.sns_content_type(x) for x in ("제휴", "영상", "글", "상품")]))
    check("sns_platforms_for — 상품= youtube·instagram·threads·hub · 일상/정보= instagram·threads·blog · 전단지(flyer/travel)= threads·hub",
          S.sns_platforms_for("product") == ("youtube", "instagram", "threads", "hub")
          and S.sns_platforms_for("daily") == ("instagram", "threads", "blog")
          and S.sns_platforms_for("info") == ("instagram", "threads", "blog")
          and S.sns_platforms_for("flyer") == ("threads", "hub") and S.sns_platforms_for("travel") == ("threads", "hub"))
    check("전단지 유형은 IG target 불가 — sns_platform_allowed(flyer/travel, instagram) False · threads·hub True",
          S.sns_platform_allowed("flyer", "instagram") is False and S.sns_platform_allowed("travel", "instagram") is False
          and S.sns_platform_allowed("flyer", "threads") is True and S.sns_platform_allowed("flyer", "hub") is True
          and S.sns_platform_allowed("travel", "threads") is True and S.sns_platform_allowed("travel", "hub") is True
          and S.sns_platform_allowed("product", "instagram") is True and S.sns_platform_allowed("daily", "instagram") is True
          and S.sns_platform_allowed("info", "instagram") is True and S.sns_platform_allowed("product", "youtube") is True
          and S.sns_platform_allowed("daily", "blog") is True and S.sns_platform_allowed("daily", "youtube") is False)
    check("제휴 상품(내수·직구 상품 영상=product)은 차단되지 않음 — sns_instagram_blocked(내수·직구·product) False",
          S.sns_instagram_blocked("내수") is False and S.sns_instagram_blocked("직구") is False
          and S.sns_instagram_blocked("product") is False and S.sns_platform_allowed("내수", "instagram") is True
          and S.sns_platform_allowed("직구", "instagram") is True)
    check("모르는 유형은 빈 허용목록(fail-closed) — sns_platforms_for('무엇'·'제휴'·'') == ()",
          S.sns_platforms_for("무엇") == () and S.sns_platforms_for("제휴") == () and S.sns_platforms_for("") == ()
          and S.sns_platform_allowed("무엇", "threads") is False and S.sns_platform_allowed("무엇", "instagram") is False)
    check("sns_instagram_blocked fail-closed — 전단지·flyer·travel·빈 값·모르는 유형 True · product·daily·info False",
          S.sns_instagram_blocked("flyer") is True and S.sns_instagram_blocked("travel") is True
          and S.sns_instagram_blocked("전단지") is True and S.sns_instagram_blocked("") is True
          and S.sns_instagram_blocked("무엇") is True and S.sns_instagram_blocked("제휴") is True
          and S.sns_instagram_blocked("product") is False and S.sns_instagram_blocked("daily") is False
          and S.sns_instagram_blocked("info") is False)
    check("SNS_INSTAGRAM_BLOCKED_TYPES = ('flyer','travel') · SNS_PLATFORMS['flyer'] == ('threads','hub') 상수 고정",
          S.SNS_INSTAGRAM_BLOCKED_TYPES == ("flyer", "travel") and S.SNS_PLATFORMS.get("flyer") == ("threads", "hub")
          and S.SNS_PLATFORMS.get("travel") == ("threads", "hub"))

    class FlyerDB:
        def __init__(self, existing=None):
            self.existing = existing or []
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if sql.lstrip().lower().startswith("select"):
                return self.existing
            return [{"id": "log-f1"}]

    fdb = FlyerDB()
    fl_id = S.log_flyer_post(fdb, channel="commafinds", topic="양주눈꽃축제 눈썰매장", body="본문",
                             first_comment="👉 https://link.coupang.com/a/x\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n#광고",
                             link_url="https://link.coupang.com/a/x",
                             posted_url="https://www.threads.com/@alzzajikgu/post/X")
    insql = [q for q in fdb.sqls if q.lstrip().lower().startswith("insert")]
    check("log_flyer_post — 중복 조회 뒤 INSERT(source='flyer'·platform='threads'·kind='ad'·status='posted'·evidence.content_type='flyer')",
          fl_id == "log-f1" and len(insql) == 1 and "select id::text as id from public.sns_logs where source = 'flyer'" in fdb.sqls[0]
          and "posted_url = 'https://www.threads.com/@alzzajikgu/post/X'" in fdb.sqls[0]
          and "'flyer'" in insql[0] and "'threads'" in insql[0] and "'ad'" in insql[0]
          and "'posted'" in insql[0] and "'commafinds'" in insql[0] and "\"content_type\": \"flyer\"" in insql[0],
          (insql[0][:300] if insql else "no insert"))
    fdb_dup = FlyerDB(existing=[{"id": "log-old"}])
    fl_dup = S.log_flyer_post(fdb_dup, posted_url="https://www.threads.com/@alzzajikgu/post/X")
    check("log_flyer_post 같은 posted_url 이 이미 있으면 기존 행 id 반환 · INSERT 0(광고 2건으로 안 셈)",
          fl_dup == "log-old" and len(fdb_dup.sqls) == 1 and fdb_dup.sqls[0].lstrip().lower().startswith("select"))
    dbx = FakeQ(rows=[{"kind": "ad"}, {"kind": "daily"}])
    cx = S.recent_kind_counts(dbx, "commafinds")
    check("전단지 기록(기본 채널 commafinds = @alzzajikgu)이 그 계정 7:3 창(channel in ('commafinds'))에 광고 1건으로 들어간다",
          S.account_channels("commafinds") == ("commafinds",) and cx == {"daily": 1, "ad": 1, "total": 2}
          and "channel in ('commafinds')" in dbx.sqls[0] and "kind in ('daily','ad')" in dbx.sqls[0]
          and "source" not in inspect.getsource(S.recent_kind_counts))


    # ------------------------------------------------ 9) 2026-12-30 v1.1 — 7:3 일상 글 자동 보충(run_daily_fill)
    check("v1.1 상수 — 5건 시작 · 막힌 날 6건 · 간격 120분 · 스위치 키 sns.daily_fill",
          S.DAILY_FILL_TARGET == 5 and S.DAILY_FILL_MAX == 6 and S.DAILY_FILL_GAP_MINUTES == 120
          and S.DAILY_FILL_SWITCH_KEY == "sns.daily_fill" and S.DAILY_FILL_CHANNELS == ("comma", "commafinds"))

    class FillDB:
        def __init__(self, switch=None, daily_times=None, ad=0, queued=False, generated=None):
            self.switch = switch
            self.times = daily_times or {}
            self.ad = ad
            self.queued = queued
            self.generated = generated
            self.sqls = []
            self.writes = 0

        def q(self, sql):
            self.sqls.append(sql)
            if "from public.lab_settings" in sql and "sns.daily_fill" in sql:
                return [{"rows": ([{"value": self.switch}] if self.switch is not None else [])}]
            if "from public.lab_settings" in sql:
                return [{"rows": []}]
            if "select id from public.flyer_items where status = 'queued'" in sql:
                return [{"rows": ([{"id": "q1"}] if self.queued else [])}]
            if "select to_char(created_at at time zone" in sql:
                ch = "commafinds" if "channel in ('commafinds')" in sql else "comma"
                return [{"rows": [{"created_kst": t} for t in self.times.get(ch, [])]}]
            if "select kind from public.sns_logs where status = 'posted'" in sql:
                return [{"rows": ([{"kind": "ad"}] * self.ad + [{"kind": "daily"}] * (3 - min(self.ad, 3)))[:10]}]
            if "insert into public.sns_logs" in sql:
                self.writes += 1
                return [{"id": "fill-log-%d" % self.writes}]
            return []

    now_fill = datetime(2026, 12, 30, 15, 0, tzinfo=KST) if False else None
    from datetime import datetime as _dt
    from mw_core import KST as _KST
    now_t = _dt(2026, 12, 30, 15, 0, tzinfo=_KST)
    db_off = FillDB(switch=None)
    res = S.run_daily_fill(db_off, now_t)
    check("v1.1 run_daily_fill — 스위치 없음(OFF) → 생성 0 · skipped switch_off(fail-closed)",
          res.get("skipped") is True and res.get("reason") == "switch_off" and db_off.writes == 0)

    db_on = FillDB(switch={"v": 1, "on": True}, daily_times={"comma": ["2026-12-30T10:00:00", "2026-12-30T10:00:00"],
                                                              "commafinds": ["2026-12-30T10:00:00", "2026-12-30T10:00:00"]})
    orig_gen, orig_log = S.generate_daily_drafts, S.write_log
    made = []
    logged = []
    try:
        S.generate_daily_drafts = lambda db_, n=1, channel="comma": (made.append(channel) or
            [{"topic": "테스트 주제", "body": "테스트 본문입니다.", "model": "groq:test"}])
        S.write_log = lambda db_, **kw: (logged.append(kw) or "fill-log-x")
        # 15:00 · 마지막 생성 10:00 → 300분 경과(2시간 이상) → 계정 A 1건 생성
        res = S.run_daily_fill(db_on, now_t)
        check("v1.1 run_daily_fill — 5건 목표 미달 + 2시간 경과 → 계정 A(comma) 1건 생성 · 계정 B(commafinds) 1건 생성 · evidence created 2",
              len(res.get("evidence", {}).get("created") or []) == 2 and made == ["comma", "commafinds"]
              and logged and logged[0]["kind"] == "daily" and logged[0]["slot_key"] == "daily-fill"
              and logged[0].get("link_url", "") == "" and logged[0]["evidence"]["fill"] == "daily_fill"
              and logged[0]["evidence"]["account"] == "comma" and logged[0]["status"] == "draft", res.get("note"))
        # 2시간 간격 — 마지막 생성 13:30 (90분 전) → gap_wait
        made.clear(); logged.clear()
        db_gap = FillDB(switch={"v": 1, "on": True}, daily_times={"comma": ["2026-12-30T13:30:00"], "commafinds": ["2026-12-30T13:30:00"]})
        S.generate_daily_drafts = lambda db_, n=1, channel="comma": (made.append(channel) or
            [{"topic": "테스트 주제", "body": "테스트 본문입니다.", "model": "groq:test"}])
        S.write_log = lambda db_, **kw: (logged.append(kw) or "fill-log-x")
        res = S.run_daily_fill(db_gap, now_t)
        acts = [a["action"] for a in res["evidence"]["accounts"]]
        check("v1.1 run_daily_fill — 계정 내 2시간 미경과 → gap_wait · 생성 0",
              acts == ["gap_wait", "gap_wait"] and not made and not logged, acts)
        # 목표 달성 (5건) → full
        made.clear(); logged.clear()
        db_full = FillDB(switch={"v": 1, "on": True}, daily_times={"comma": ["2026-12-30T0%d:00:00" % i for i in range(5)],
                                                                   "commafinds": ["2026-12-30T0%d:00:00" % i for i in range(5)]})
        res = S.run_daily_fill(db_full, now_t)
        acts = [a["action"] for a in res["evidence"]["accounts"]]
        check("v1.1 run_daily_fill — 오늘 5건이면 full · 생성 0",
              acts == ["full", "full"] and not made and not logged, acts)
        # 막힌 날 → 6건 (최근 10건 광고 3건)
        made.clear(); logged.clear()
        db_block = FillDB(switch={"v": 1, "on": True}, ad=3,
                          daily_times={"comma": ["2026-12-30T0%d:00:00" % i for i in range(5)],
                                       "commafinds": ["2026-12-30T0%d:00:00" % i for i in range(5)]})
        res = S.run_daily_fill(db_block, now_t)
        tg = {a["channel"]: a["target"] for a in res["evidence"]["accounts"]}
        check("v1.1 run_daily_fill — 막힌 날(최근 10건 광고 3건) 이면 목표 6건 → 5건 상태에서 1건 더 생성",
              tg == {"comma": 6, "commafinds": 6} and len(made) == 2, (tg, made))
        # queued 전단지 ≥1 → 6건
        made.clear(); logged.clear()
        db_q6 = FillDB(switch={"v": 1, "on": True}, queued=True,
                       daily_times={"comma": ["2026-12-30T0%d:00:00" % i for i in range(5)],
                                    "commafinds": ["2026-12-30T0%d:00:00" % i for i in range(5)]})
        res = S.run_daily_fill(db_q6, now_t)
        tg = {a["channel"]: a["target"] for a in res["evidence"]["accounts"]}
        check("v1.1 run_daily_fill — 그 계정 queued 전단지 ≥1 이면 목표 6건", tg == {"comma": 6, "commafinds": 6}, tg)
    finally:
        S.generate_daily_drafts, S.write_log = orig_gen, orig_log

    src_fill = inspect.getsource(S.run_daily_fill) + inspect.getsource(S.run_background_promo)
    check("v1.1 run_daily_fill — tick(run_background_promo 끝)에서 호출 · 새 schedule_plan 슬롯 0(SQL 없음) · 생성 실패는 skip(억지 채우기 0)",
          "run_daily_fill(db, now)" in inspect.getsource(S.run_background_promo)
          and "schedule_plan" not in inspect.getsource(S.run_daily_fill).replace("새 schedule_plan 슬롯 0", "")
          and "generate_failed" in inspect.getsource(S.run_daily_fill))

    # ------------------------------------------------ 10) 2026-12-31 DF — 배정 전 사전 보충(run_daily_fill_shortage)
    S.generate_daily_drafts = lambda db_, n=1, channel="comma": (made.append(channel) or
        [{"topic": "테스트 주제", "body": "테스트 본문입니다.", "model": "groq:test"}])
    S.write_log = lambda db_, **kw: (logged.append(kw) or "fill-log-x")
    made.clear(); logged.clear()
    db_off_s = FillDB(switch=None)
    res_so = S.run_daily_fill_shortage(db_off_s, now_t)
    check("DF1 run_daily_fill_shortage — 스위치 없음(OFF) → skipped switch_off · 생성 0(fail-closed)",
          res_so.get("skipped") is True and res_so.get("reason") == "switch_off" and not res_so["evidence"]["created"]
          and db_off_s.writes == 0)
    made.clear(); logged.clear()
    db_short = FillDB(switch={"v": 1, "on": True}, ad=4,
                      daily_times={"comma": ["2026-12-30T04:00:00", "2026-12-30T06:00:00"],
                                   "commafinds": ["2026-12-30T04:00:00", "2026-12-30T06:00:00"]})
    res_s = S.run_daily_fill_shortage(db_short, now_t)
    acts = {a["channel"]: a["action"] for a in res_s["evidence"]["accounts"]}
    check("DF2 사전 보충 — 최근 10건 광고 4건(부족 2) · 07:40 간격 무시 · 목표 6건 안에서 계정별 2건 → 4건 생성 · fill evidence",
          len(res_s["evidence"]["created"]) == 4 and acts == {"comma": "created", "commafinds": "created"}
          and len(made) == 4 and all(k["evidence"]["fill"] == "daily_fill_shortage" for k in logged)
          and all(k["status"] == "draft" and k["slot_key"] == "daily-fill" and k["kind"] == "daily" for k in logged),
          (acts, len(made), res_s.get("note")))
    made.clear(); logged.clear()
    db_s3 = FillDB(switch={"v": 1, "on": True}, ad=3,
                   daily_times={"comma": ["2026-12-30T0%d:00:00" % i for i in range(5)],
                                "commafinds": ["2026-12-30T0%d:00:00" % i for i in range(5)]})
    res_s3 = S.run_daily_fill_shortage(db_s3, now_t)
    check("DF3 사전 보충 — 광고 3건(부족 1) · 오늘 5건 → 막힌 날 목표 6건까지 계정별 1건만(초과 생성 0)",
          len(res_s3["evidence"]["created"]) == 2 and len(made) == 2
          and all(a.get("room") == 1 for a in res_s3["evidence"]["accounts"]), res_s3.get("note"))
    made.clear(); logged.clear()
    db_s4 = FillDB(switch={"v": 1, "on": True}, ad=2,
                   daily_times={"comma": ["2026-12-30T04:00:00"], "commafinds": ["2026-12-30T04:00:00"]})
    res_s4 = S.run_daily_fill_shortage(db_s4, now_t)
    check("DF4 사전 보충 — 최근 10건 광고 2건(7:3 자리 있음) → need 0 · 생성 0(억지 생성 0)",
          res_s4["evidence"]["created"] == [] and [a["action"] for a in res_s4["evidence"]["accounts"]] == ["enough", "enough"])
    made.clear(); logged.clear()
    db_s5 = FillDB(switch={"v": 1, "on": True}, ad=4,
                   daily_times={"comma": ["2026-12-30T0%d:00:00" % i for i in range(6)],
                                "commafinds": ["2026-12-30T0%d:00:00" % i for i in range(6)]})
    res_s5 = S.run_daily_fill_shortage(db_s5, now_t)
    check("DF5 사전 보충 — 광고 4건이어도 오늘 목표(6건) 이미 채움 → room 0 · target_full · 생성 0",
          res_s5["evidence"]["created"] == [] and [a["action"] for a in res_s5["evidence"]["accounts"]] == ["target_full", "target_full"])
    src_short = inspect.getsource(S.run_daily_fill_shortage)
    check("DF6 정적 — 사전 보충은 스위치(sns.daily_fill) 확인 · 간격(DAILY_FILL_GAP_MINUTES) 무시 · 부족분=광고−(7:3 한계−1) · 목표 안(min(need, room))",
          "daily_fill_enabled(db)" in src_short and "DAILY_FILL_GAP_MINUTES" not in src_short
          and "AD_RATIO_MAX - 1" in src_short and "min(need, room)" in src_short
          and "schedule_plan" not in src_short and "urllib" not in src_short)
    S.generate_daily_drafts, S.write_log = orig_gen, orig_log

except Exception as e:  # noqa: BLE001
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("SELFCHECK FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {total[0] - len(fails)}/{total[0]}")
sys.exit(0)
