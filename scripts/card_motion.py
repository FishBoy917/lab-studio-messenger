# -*- coding: utf-8 -*-
"""카드 3채널(등대지기 · Vector Rider Lab · 오늘의 한 장) 2D 모션 그래픽 엔진 — scripts/card_motion.py (2026-12-25 C3M)

무엇을 하나
-----------
정적 카드 1장(기존 CT·FN 디자인·Pretendard·색상 그대로)과 요소 좌표 메타(mw_pillow_chart 의 motion)로
1080×1920 프레임을 1장씩 만들어 ffmpeg rawvideo 파이프로 바로 흘려보낸다 — 프레임을 메모리·디스크에 쌓지 않는다(8GB 서버 안전).
 ① 장면 전환  … 컷 경계 0.30초 크로스디졸브(하드컷 대신 · 전체 길이 그대로)
 ② 순차 등장  … 헤더 강조 바 와이프 → 태그 → 제목 → 불릿 1·2·3(대본 음성 위치에 맞춰) → 출처 판 → 푸터 : 페이드인 + 16px 슬라이드업
 ③ 상단 진행 바 … 영상 전체 길이에 맞춰 왼쪽→오른쪽으로 차오르는 12px 게이지(채널 테마 색)
 ④ 배경 미세 모션 … 주제 배경 사진(어두운 오버레이 0.70) 좌우 ±8px 드리프트 · 폴백은 채널 그라데이션 + 은은한 빛 띠
 ⑤ SFX 트랙  … whoosh(장면 전환) · pop(헤더 강조 바) · ding(장면 첫 불릿)를 순수 파이썬으로 합성(저작권 위험 0)

의존성: Pillow 만. ffmpeg 는 shorts_assembler 가 띄우고, 이 모듈은 프레임 바이트와 효과음 WAV 만 만든다.
"""
from __future__ import annotations

import array
import math
import random
import wave
from pathlib import Path

from PIL import Image, ImageDraw

MOTION_VERSION = "card3-motion-2026-12-25.v1"

# ---- 모양·시간 기본값 (의뢰서 §2)
TRANSITION_SEC = 0.30      # 장면 전환 크로스디졸브(초)
REVEAL_SEC = 0.32          # 요소 페이드인 + 슬라이드업 길이(초)
SLIDE_PX = 16              # slide-up 거리(px)
PROGRESS_H = 12            # 상단 진행 바 두께(px)
BACKDROP_DIM = 0.70        # 배경 사진 어두운 오버레이 불투명도(0.65~0.75)
BACKDROP_DRIFT_PX = 8      # 배경 사진 좌우 미세 이동(±px)
SHEEN_ALPHA = 9            # 그라데이션 폴백의 은은한 빛 띠 최대 알파(0~255 · 가독성 영향 0)
SHEEN_W = 300              # 빛 띠 폭(px)
LEAD_SEC = 0.10            # 장면 시작 뒤 첫 요소 등장 여유(초)
BULLET_GAP = 0.34          # 음성 위치를 못 찾았을 때 불릿 간격(초)
DING_ROLES = ("bullet",)   # 핵심 숫자·불릿 등장 → ding


def clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def ease_out(p: float) -> float:
    p = clamp01(p)
    return 1.0 - (1.0 - p) ** 3


def smooth(p: float) -> float:
    p = clamp01(p)
    return p * p * (3.0 - 2.0 * p)


def _norm(s) -> str:
    return "".join(str(s or "").split()).lower()


def _clamp_rect(rect, w: int, h: int):
    try:
        x0, y0, x1, y1 = [int(round(float(v))) for v in rect]
    except (TypeError, ValueError):
        return None
    x0, y0 = max(0, min(w, x0)), max(0, min(h, y0))
    x1, y1 = max(0, min(w, x1)), max(0, min(h, y1))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return x0, y0, x1, y1


def plan_reveals(elements, narration, scene_len, *, reveal: float = REVEAL_SEC):
    """요소별 등장 시각(t0)·길이(dur)·애니를 정한다.

    - 불릿(핵심 숫자·강조 박스): 대본(음성)에서 그 불릿 글이 읽히는 위치(글자 비율) 직전에 등장.
      대본에서 못 찾으면 장면 시작 뒤 0.38초부터 BULLET_GAP 간격으로 차례로.
    - 헤더 강조 바는 0초(와이프), 태그·페이지·제목은 앞 요소 뒤에 이어서, 출처 판·출처·푸터는 마지막 불릿 뒤에.
    - 모든 요소는 장면 끝 0.20초 전에는 다 드러난다(전환 때 다음 컷과 겹치지 않게).
    """
    els = [e for e in (elements or []) if isinstance(e, dict)]
    reveal = max(0.12, float(reveal or REVEAL_SEC))
    length = max(0.4, float(scene_len or 0.0))
    narr = _norm(narration)
    out: list[dict] = []
    bullet_i = 0
    bullet_n = sum(1 for e in els if str(e.get("role") or "") in DING_ROLES or str(e.get("role") or "") == "emphasis")
    # v1.1 — 음성에서 불릿 글을 못 찾을 때: 장면 길이에 비례해 펼진다(짧은 장면은 BULLET_GAP 그대로 · 긴 장면은 최대 1.4초 간격)
    fb_step = max(BULLET_GAP, min(1.4, (length - 1.3) / max(1, bullet_n)))
    scan = 0          # v1.1 — 같은 문구가 대본에 두 번 나오면 앞 불릿 뒤부터 찾아 각자의 위치를 쓴다
    title_t = LEAD_SEC
    last_bullet_t = None
    box_t = None
    prev_source_t = None
    for el in els:
        role = str(el.get("role") or "")
        anim = str(el.get("anim") or "fade_up")
        dur = float(el.get("dur") or reveal)
        if role == "header":
            anim, t0, dur = "wipe", 0.0, min(0.26, reveal)
        elif role in ("tag", "page"):
            anim, t0, dur = "fade_up", LEAD_SEC, min(0.26, reveal)
        elif role == "title":
            anim, t0 = "fade_up", LEAD_SEC + 0.06
            title_t = t0
        elif role == "sub":
            anim, t0 = "fade_up", title_t + 0.16
        elif role in DING_ROLES or role == "emphasis":
            txt = _norm(el.get("text") or "")
            pos = narr.find(txt, scan) if (txt and len(narr) >= 4) else -1
            if pos >= 0:
                scan = pos + len(txt)
                t0 = LEAD_SEC + (pos / float(len(narr))) * max(0.0, length - LEAD_SEC)
            else:
                t0 = LEAD_SEC + 0.28 + bullet_i * fb_step
            t0 = max(0.28, min(t0, max(0.28, length - 0.95 - dur)))
            bullet_i += 1
            last_bullet_t = t0
            anim = "fade_up"
        elif role == "box":
            base = last_bullet_t if last_bullet_t is not None else (title_t + 0.30)
            anim, t0, dur = "wipe", base + 0.30, min(0.26, reveal)
            box_t = t0
        elif role == "source":
            anim, t0 = "fade_up", ((box_t if box_t is not None else title_t + 0.30) + 0.16)
            dur = min(dur, 0.26)
            prev_source_t = t0
        elif role == "footer":
            anim, t0 = "fade", ((prev_source_t if prev_source_t is not None else (box_t if box_t is not None else title_t)) + 0.16)
            dur = min(dur, 0.24)
        else:
            anim, t0 = anim, LEAD_SEC + 0.06
        t0 = max(0.0, min(t0, max(0.0, length - dur - 0.20)))
        out.append({"t0": round(t0, 3), "dur": round(max(0.08, dur), 3), "anim": anim, "role": role})
    return out


def _sheen_strip(w: int, h: int):
    """그라데이션 배경 폴백용 은은한 빛 띠 — 흰색 RGB + 가운데가 밝은 L 마스크(최대 SHEEN_ALPHA)."""
    sw = max(80, min(int(SHEEN_W), max(80, w // 2)))
    rgb = Image.new("RGB", (sw, h), (255, 255, 255))
    mask = Image.new("L", (sw, h))
    px = mask.load()
    half = sw / 2.0
    sig = sw / 5.0
    prof = [int(SHEEN_ALPHA * math.exp(-(((x - half) / sig) ** 2))) for x in range(sw)]
    for x in range(sw):
        a = prof[x]
        if a <= 0:
            continue
        for y in range(h):
            px[x, y] = a
    return rgb, mask, sw


class CardMotionRenderer:
    """프레임 생성기 — `frames()` 가 rgb24 바이트를 한 장씩 yield(메모리 상한 고정).

    scenes: shorts_assembler.Scene 목록(속성 start·length·text·tts·frame·card_motion·no_subtitle)
    config: script_json["card_motion"] (transition·reveal·slide_px·progress·backdrop·sfx)
    """

    def __init__(self, scenes, *, fps: int, width: int, height: int, config: dict,
                 cover_fn=None, gradient_fn=None, accent=(150, 72, 50), subtitle_fn=None):
        self.scenes = list(scenes)
        self.fps = max(1, int(fps))
        self.w, self.h = int(width), int(height)
        self.cfg = dict(config or {})
        self.cover_fn = cover_fn
        self.gradient_fn = gradient_fn
        self.accent = tuple(accent)
        self.subtitle_fn = subtitle_fn
        self.xf = max(0.0, float(self.cfg.get("transition") if self.cfg.get("transition") is not None else TRANSITION_SEC))
        self.xf = min(self.xf, 0.6)
        self.slide = int(self.cfg.get("slide_px") if self.cfg.get("slide_px") is not None else SLIDE_PX)
        self.reveal = float(self.cfg.get("reveal") if self.cfg.get("reveal") is not None else REVEAL_SEC)
        # 2027-01-02 OP — instant: 장면 첫 프레임부터 완성 프레임(요소 페이드·와이프 없음). 오늘의 한 장 썸네일 선명 노출용
        self.instant = bool(self.cfg.get("instant"))
        self.total = sum(float(sc.length) for sc in self.scenes)
        self._cache: dict = {}
        self._subs: dict = {}
        pg = self.cfg.get("progress") if isinstance(self.cfg.get("progress"), dict) else {}
        self.pg_h = max(0, int(pg.get("h") if pg.get("h") is not None else PROGRESS_H))
        self.pg_track = Image.new("RGB", (self.w, max(1, self.pg_h)), tuple(pg.get("track") or (24, 24, 24)))
        self.pg_fill = Image.new("RGB", (self.w, max(1, self.pg_h)), tuple(pg.get("fill") or (255, 255, 255)))

    # ------------------------------------------------------------------ layers
    def _scene_cm(self, sc) -> dict:
        cm = getattr(sc, "card_motion", None)
        return cm if isinstance(cm, dict) else {}

    def _backdrop(self, panel_h: int) -> dict:
        # 2026-12-27 UD v8 — 세로 100% 풀프레임 카드(panel_h == h): 배경 띠 자리 없음(카드가 화면 전체를 덮는다)
        if panel_h >= self.h:
            return {"kind": "none", "band": None, "drift": 0, "sheen": None, "bh": 0}
        bh = max(1, self.h - panel_h)
        bd_cfg = self.cfg.get("backdrop") if isinstance(self.cfg.get("backdrop"), dict) else {}
        path = str(bd_cfg.get("path") or "").strip()
        dim = float(bd_cfg.get("dim") if bd_cfg.get("dim") is not None else BACKDROP_DIM)
        dim = max(0.0, min(0.85, dim))
        drift = max(0, int(bd_cfg.get("drift_px") if bd_cfg.get("drift_px") is not None else BACKDROP_DRIFT_PX))
        drift = min(drift, 40)
        band, kind = None, "gradient"
        if path and Path(path).is_file():
            try:
                with Image.open(path) as im:
                    src = im.convert("RGB")
                wide = self.w + 2 * drift
                if self.cover_fn is not None:
                    big = self.cover_fn(src, wide, self.h, "center")
                else:
                    big = src.resize((wide, self.h), Image.LANCZOS)
                if big.size != (wide, self.h):
                    big = big.resize((wide, self.h), Image.LANCZOS)
                # 어두운 반투명 오버레이 — opacity dim = 검정과 blend(dim)
                big = Image.blend(big, Image.new("RGB", big.size, (0, 0, 0)), dim)
                band = big.crop((0, panel_h, wide, self.h)).copy()
                kind = "photo"
            except Exception:  # noqa: BLE001 — 사진 실패는 그라데이션 폴백
                band = None
        if band is None:
            if self.gradient_fn is not None:
                gc = self.gradient_fn(self.w, self.h, self.accent)
            else:
                gc = Image.new("RGB", (self.w, self.h), (18, 22, 34))
            band = gc.crop((0, panel_h, self.w, self.h)).copy() if gc.size == (self.w, self.h) else gc.resize((self.w, bh))
            drift = 0
            kind = "gradient"
        sheen = _sheen_strip(self.w, bh) if kind == "gradient" else None
        return {"kind": kind, "band": band, "drift": drift, "sheen": sheen, "bh": bh}

    def _layers(self, k: int) -> dict:
        if k in self._cache:
            return self._cache[k]
        for old in [x for x in self._cache if x < k - 1]:
            del self._cache[old]          # 두 장면 앞 레이어는 버린다(메모리 상한)
        sc = self.scenes[k]
        cm = self._scene_cm(sc)
        elements = [e for e in (cm.get("elements") or []) if isinstance(e, dict)]
        kx, ky = self.w / 1080.0, self.h / 1920.0      # 카드 좌표(1080×1920 프레임 기준) → 출력 크기 비율
        panel_h = max(1, min(self.h, int(round(int(cm.get("panel_h") or 0) * ky)))) if cm.get("panel_h") else self.h
        with Image.open(sc.frame) as im:
            final = im.convert("RGB")
        if final.size != (self.w, self.h):
            final = final.resize((self.w, self.h), Image.LANCZOS)
        panel = final.crop((0, 0, self.w, panel_h))
        bg = tuple(cm.get("bg") or (255, 255, 255))
        # 요소를 뒤(z-order 역순)에서부터 지운 패널 — 등장 전 상태의 바탕
        erased = panel.copy()
        rects = []
        for el in elements:
            rr = el.get("rect")
            if isinstance(rr, (list, tuple)) and len(rr) == 4:
                rr = [rr[0] * kx, rr[1] * ky, rr[2] * kx, rr[3] * ky]
            else:
                rr = None
            rects.append(_clamp_rect(rr, self.w, panel_h))
        ed = ImageDraw.Draw(erased)
        for el, r in reversed(list(zip(elements, rects))):
            if r is None:
                continue
            fill = tuple(el.get("fill") or bg)
            ed.rectangle([r[0], r[1], r[2] - 1, r[3] - 1], fill=fill)
        reveals = plan_reveals(elements, (getattr(sc, "tts", "") or getattr(sc, "text", "") or ""),
                               float(sc.length), reveal=self.reveal)
        elems = []
        for i, (el, r, rv) in enumerate(zip(elements, rects, reveals)):
            if r is None:
                continue
            x0, y0, x1, y1 = r
            # v1.1 — 요소 crop 은 '그 뒤에 그려지는(z 가 높은) 자식 요소'를 판 색으로 지운 뒤 뜬다.
            #   헤더 판 crop 에 태그·페지 번호가 들어 있어 와이프 때 먼저 드러나고 이후 페이드와 겹치는 고스트 방지.
            later = [j for j in range(i + 1, len(elements))
                     if rects[j] is not None and rects[j][0] < x1 and rects[j][1] < y1 and rects[j][2] > x0 and rects[j][3] > y0]
            if later:
                tmp = panel.copy()
                td = ImageDraw.Draw(tmp)
                for j in later:
                    rj = rects[j]
                    td.rectangle([rj[0], rj[1], rj[2] - 1, rj[3] - 1], fill=tuple(elements[j].get("fill") or bg))
                crop = tmp.crop((x0, y0, x1, y1))
            else:
                crop = panel.crop((x0, y0, x1, y1))
            elems.append({"rect": (x0, y0, x1 - x0, y1 - y0), "crop": crop,
                          "mask": Image.new("L", crop.size, 255), **rv})
        layers = {"panel": panel, "erased": erased, "elems": elems, "panel_h": panel_h,
                  "bd": self._backdrop(panel_h)}
        self._cache[k] = layers
        return layers

    def _sub_layer(self, sc):
        key = id(sc)
        if key not in self._subs:
            try:
                self._subs[key] = self.subtitle_fn(sc) if callable(self.subtitle_fn) else None
            except Exception:  # noqa: BLE001
                self._subs[key] = None
        return self._subs[key]

    def _band_at(self, L: dict, local: float, length: float) -> Image.Image:
        bd = L["bd"]
        img = Image.new("RGB", (self.w, self.h))
        if bd["kind"] == "none":
            return img                    # 2026-12-27 UD v8 — 풀프레임 카드(패널이 전체를 덮는다)
        if bd["kind"] == "photo" and bd["drift"] > 0 and length > 0:
            f = clamp01(local / length)
            ox = int(round((1.0 - f) * 2.0 * bd["drift"]))       # 왼쪽 → 오른쪽으로 천천히
            band = bd["band"].crop((ox, 0, ox + self.w, bd["bh"]))
        else:
            band = bd["band"]
        img.paste(band, (0, L["panel_h"]))
        if bd["kind"] == "gradient" and bd["sheen"] is not None and length > 0:
            srgb, smask, sw = bd["sheen"]
            f = clamp01(local / length)
            sx = int(round(-sw + (self.w + sw) * f))
            img.paste(srgb, (sx, L["panel_h"]), smask)
        return img

    def _paste_sub(self, img: Image.Image, sc, alpha: float = 1.0) -> None:
        sub = self._sub_layer(sc)
        if sub:
            rgb, mask, x, y = sub
            if alpha >= 0.999:
                img.paste(rgb, (x, y), mask)
            elif alpha > 0.0:
                img.paste(rgb, (x, y), mask.point(lambda v, a=alpha: int(v * a)))

    def _content(self, k: int, local: float, *, copy: bool = True, with_sub: bool = True) -> Image.Image:
        L = self._layers(k)
        sc = self.scenes[k]
        length = float(sc.length)
        # v1.1 — 등장이 끝났어도 배경 밴드(사진 드리프트 · 빛 띄)는 지금 시각(local) 기준으로 매 프레임 합성한다.
        #   (완성 프레임을 장면 끝 위치로 캐시해 두면 마지막 요소 완성 순간 배경이 점프한다 — 뮤즈 TASK-228 필수 보완 2)
        img = self._band_at(L, local, length)
        # 2027-01-02 OP — instant 면 등장 애니메이션 없이 항상 완성 패널(0.0s부터 선명)
        done = self.instant or all(local >= e["t0"] + e["dur"] for e in L["elems"])
        img.paste(L["panel"] if done else L["erased"], (0, 0))
        for e in ([] if done else L["elems"]):
            p = (local - e["t0"]) / max(1e-6, e["dur"])
            if p <= 0:
                continue
            x, y, w, h = e["rect"]
            if p >= 1:
                img.paste(e["crop"], (x, y))
            elif e["anim"] == "wipe":
                wp = max(1, int(round(w * ease_out(p))))
                img.paste(e["crop"].crop((0, 0, wp, h)), (x, y))
            else:
                q = ease_out(p)
                m = e["mask"].point(lambda v, q=q: int(v * q))
                dy = int(round((1.0 - q) * self.slide)) if e["anim"] == "fade_up" else 0
                img.paste(e["crop"], (x, y + dy), m)
        if with_sub:                       # 2026-12-27 UD v8 — 풀프레임 카드도 하단 낭독 자막을 다시 그린다(panel_h 조건 제거)
            self._paste_sub(img, sc)
        return img

    # ------------------------------------------------------------------ output
    def frames(self):
        n_total = max(1, int(round(self.total * self.fps)))
        starts, acc = [], 0.0
        for sc in self.scenes:
            starts.append(acc)
            acc += float(sc.length)
        k, xf = 0, self.xf
        for n in range(n_total):
            t = n / float(self.fps)
            while k < len(self.scenes) - 1 and t >= starts[k] + float(self.scenes[k].length) - 1e-9:
                k += 1
            local = t - starts[k]
            if k > 0 and xf > 0 and len(self.scenes) > 1 and local < xf:
                a = smooth(local / xf)
                cur = self._content(k, local, with_sub=False)
                prev = self._content(k - 1, float(self.scenes[k - 1].length), copy=False, with_sub=False)
                img = Image.blend(prev, cur, a)
                self._paste_sub(img, self.scenes[k], alpha=a)     # 자막은 두 장면이 겹쳐 뭉개지지 않게 새 자막만 페이드인
            else:
                img = self._content(k, local)
            if self.pg_h > 0:
                wp = int(round(self.w * clamp01(t / max(self.total, 1e-6))))
                img.paste(self.pg_track, (0, 0))
                if wp > 0:
                    img.paste(self.pg_fill.crop((0, 0, min(self.w, wp), self.pg_h)), (0, 0))
            yield img.tobytes()

    def sfx_events(self):
        """(시각, 종류) 목록 — whoosh: 장면 전환 · pop: 헤더 강조 바 등장 · ding: 장면 첫 불릿 등장."""
        ev, acc = [], 0.0
        for k, sc in enumerate(self.scenes):
            cm = self._scene_cm(sc)
            elements = [e for e in (cm.get("elements") or []) if isinstance(e, dict)]
            reveals = plan_reveals(elements, (getattr(sc, "tts", "") or getattr(sc, "text", "") or ""),
                                   float(sc.length), reveal=self.reveal)
            if k > 0 and self.xf > 0:
                ev.append((round(max(0.0, acc - 0.05), 3), "whoosh"))
            ding_done = False
            for el, rv in zip(elements, reveals):
                role = str(el.get("role") or "")
                if role == "header":
                    ev.append((round(acc, 3), "pop"))
                elif role in DING_ROLES and not ding_done:
                    ev.append((round(acc + rv["t0"], 3), "ding"))
                    ding_done = True
            acc += float(sc.length)
        return ev


# ============================================================ SFX 합성 (ffmpeg·외부 파일 없이 순수 파이썬)
_SFX_RATE = 44100


def _synth_whoosh(rate: int = _SFX_RATE, dur: float = 0.26, seed: int = 11):
    """장면 전환 바람 소리 — 저역으로 거른 잡음을 부드러운 종 모양으로."""
    n = int(rate * dur)
    rnd = random.Random(seed)
    buf = array.array("h", bytes(2 * n))
    lp = 0.0
    for i in range(n):
        lp += 0.085 * (rnd.uniform(-1.0, 1.0) - lp)
        env = math.sin(math.pi * i / max(1, n - 1)) ** 1.6
        buf[i] = int(max(-1.0, min(1.0, lp * 2.3 * env)) * 0.20 * 32767)
    return buf


def _synth_pop(rate: int = _SFX_RATE, dur: float = 0.10):
    """헤더 강조 바 등장 — 짧게 떨어지는 톤."""
    n = int(rate * dur)
    buf = array.array("h", bytes(2 * n))
    ph = 0.0
    for i in range(n):
        t = i / float(rate)
        f = 620.0 * math.exp(-t * 9.0) + 190.0
        ph += 2.0 * math.pi * f / rate
        env = math.exp(-t * 26.0) * min(1.0, i / (0.004 * rate))
        buf[i] = int(max(-1.0, min(1.0, math.sin(ph) * env)) * 0.14 * 32767)
    return buf


def _synth_ding(rate: int = _SFX_RATE, dur: float = 0.55):
    """핵심 숫자·첫 불릿 등장 — 은은한 3음 딩."""
    n = int(rate * dur)
    buf = array.array("h", bytes(2 * n))
    for i in range(n):
        t = i / float(rate)
        env = math.exp(-t * 7.5) * min(1.0, i / (0.003 * rate))
        s = (0.62 * math.sin(2.0 * math.pi * 1318.5 * t) + 0.30 * math.sin(2.0 * math.pi * 1975.5 * t)
             + 0.08 * math.sin(2.0 * math.pi * 2637.0 * t))
        buf[i] = int(max(-1.0, min(1.0, s * env)) * 0.16 * 32767)
    return buf


_SFX_BUILDERS = {"whoosh": _synth_whoosh, "pop": _synth_pop, "ding": _synth_ding}


def build_sfx_track(events, total_sec: float, out_path, rate: int = _SFX_RATE):
    """이벤트 [(시각, 종류)] → mono 16-bit WAV 한 파일. 같은 소리 0.12초 안 중복은 한 번만. 실패는 조용히 None."""
    try:
        total_sec = max(0.2, float(total_sec))
        n = int(rate * total_sec) + 1
        mix = array.array("f", bytes(4 * n))
        bufs, last = {}, {}
        for t, kind in sorted([(float(e[0]), str(e[1])) for e in (events or [])], key=lambda x: x[0]):
            if kind not in _SFX_BUILDERS:
                continue
            if t < 0:
                t = 0.0
            if kind in last and (t - last[kind]) < 0.12:
                continue
            last[kind] = t
            if kind not in bufs:
                bufs[kind] = _SFX_BUILDERS[kind](rate)
            b = bufs[kind]
            off = int(t * rate)
            if off >= n:
                continue
            m = min(len(b), n - off)
            for i in range(m):
                mix[off + i] += b[i] / 32768.0
        pcm = array.array("h", bytes(2 * n))
        for i in range(n):
            v = mix[i]
            pcm[i] = int(max(-1.0, min(1.0, v)) * 32767)
        wp = Path(out_path)
        wp.parent.mkdir(parents=True, exist_ok=True)
        w = wave.open(str(wp), "wb")
        try:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(rate))
            w.writeframes(pcm.tobytes())
        finally:
            w.close()
        return str(wp)
    except Exception:  # noqa: BLE001 — 효과음 실패는 소리만 빠지고 렌더는 계속
        return None
