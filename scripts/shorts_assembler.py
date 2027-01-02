#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
쇼츠 조립기 (v0.1) — 로기 P2 기반 코드
================================================
이미지 + 대본(자막) + edge-tts 음성 -> 1080x1920 세로형 MP4 (0원 파이프라인)

필요한 것
---------
- Python 3.10+ / ffmpeg + ffprobe (PATH) / pip: edge-tts, pillow

쓰는 법
-------
  # 1) 문장 하나짜리 5초 시험 렌더
  python scripts/shorts_assembler.py --demo --out D:\\LabStudio\\workspace\\test_shorts.mp4

  # 2) 대본 JSON으로 본 렌더
  python scripts/shorts_assembler.py --script scripts/sample_script.json --out out.mp4

대본 JSON
---------
  {
    "title": "작업 이름(로그용)",
    "voice": "ko-KR-SunHiNeural",          // 또는 ko-KR-InJoonNeural (기본값)
    "rate": "-5%", "volume": "+0%",         // edge-tts 속도/크기
    "accent": "#FFD400",                    // 강조색(제목·진행바)
    "bgm": "D:\\\\LabStudio\\\\audio\\\\bgm\\\\lofi.mp3", // 없으면 무음
    "bgm_volume": 0.18,
    "scenes": [
      {"text": "화면 자막", "tts": "읽을 문장(없으면 text로 읽음)", "image": "C:\\\\img\\\\a.png",
       "duration": null, "min_duration": 1.5}
    ]
  }

출력 요약은 마지막 줄에 JSON 한 줄로 찍는다(기계가 읽기 좋게).
"""
from __future__ import annotations
from typing import NoReturn

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except Exception:  # pragma: no cover
    print("ERROR: Pillow 가 필요합니다.  pip install pillow", file=sys.stderr)
    raise

W_DEFAULT, H_DEFAULT = 1080, 1920
_SIZE = {"w": W_DEFAULT, "h": H_DEFAULT}
# 2027-01-02 FLOW — 클립 씬(구글 플로우 Veo 클립) 고정값: fps 24 · 앞 8.0초만 · 세그먼트 타임아웃 120초
CLIP_FPS = 24
CLIP_MAX_SECONDS = 8.0
CLIP_SEG_TIMEOUT_S = 120.0
VOICE_FEMALE = "ko-KR-SunHiNeural"
VOICE_MALE = "ko-KR-InJoonNeural"

# 자막 안전영역(1080x1920 기준). 숏츠 UI(오른쪽 버튼·아래 설명)를 피한다.
SAFE_TOP = 340
SAFE_BOTTOM = 1560
SAFE_LEFT = 120
SAFE_RIGHT = 120

HANGUL_FONTS = [
    r"C:\Windows\Fonts\malgunbd.ttf",
    r"C:\Windows\Fonts\malgun.ttf",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Bold.otf",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]


# ---------------------------------------------------------------- helpers
def die(msg: str, code: int = 2) -> "NoReturn":
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(code)


def need_tool(name: str) -> str:
    p = shutil.which(name)
    if not p:
        die(f"'{name}' 를 찾을 수 없습니다. PATH 를 확인하세요 (winget install Gyan.FFmpeg).")
    return p


def pick_font(explicit: str | None) -> str:
    """한글 자막용 폰트를 고른다.

    라틴 전용 폰트(arial 등)로 넘어가면 한글이 네모(두부)로 굳어 버리는데
    렌더는 '성공'한 것처럼 끝난다. 그래서 한글 폰트만 후보로 두고,
    없으면 조용히 넘어가지 않고 크게 실패한다.
    """
    if explicit:
        if not Path(explicit).exists():
            die(f"폰트 파일이 없습니다: {explicit}")
        return explicit
    for c in HANGUL_FONTS:
        if Path(c).exists():
            return c
    die("한글 폰트를 찾지 못했습니다. --font 로 ttf/otf 경로를 지정하세요.\n"
        "  Windows: C:\\Windows\\Fonts\\malgun.ttf 가 없으면 한국어 언어 기능을 설치하거나,\n"
        "  아무 한글 ttf(예: 나눔고딕)를 받아 --font 로 넘기세요.")


def hex_rgb(v: str) -> tuple[int, int, int]:
    v = v.strip().lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    if len(v) != 6:
        die(f"색상값이 이상합니다: {v}")
    return tuple(int(v[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def ffprobe_duration(path: Path) -> float:
    out = subprocess.run(
        [need_tool("ffprobe"), "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        die(f"ffprobe 실패: {path}\n{out.stderr.strip()}")
    try:
        return max(0.0, float(out.stdout.strip()))
    except ValueError:
        die(f"길이를 읽지 못했습니다: {path}")


# 모바일(안드로이드 크롬·삼성 인터넷·인앱 웹뷰) 호환 인코딩 고정값 — 2026-12-19
#  · h264 Main L4.0 yuv420p  · AAC-LC 44.1kHz 스테레오  · 전 출력 +faststart
#  (기존: libx264 기본 High · loudnorm 뒤 AAC 96kHz 모노 → 안드로이드 MediaCodec 디코더 실패)
VIDEO_PROFILE_ARGS = ["-profile:v", "main", "-level", "4.0", "-pix_fmt", "yuv420p"]
AUDIO_ARGS = ["-ar", "44100", "-ac", "2"]
FASTSTART_ARGS = ["-movflags", "+faststart"]


def ffprobe_video_info(path: Path) -> dict:
    """출력 검증용 — 첫 비디오/오디오 스트림의 profile·level·pix_fmt·sample_rate·channels."""
    out = subprocess.run(
        [need_tool("ffprobe"), "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,profile,level,pix_fmt,width,height,sample_rate,channels",
         "-of", "json", str(path)], capture_output=True, text=True,
    )
    info: dict = {}
    try:
        streams = (json.loads(out.stdout or "{}").get("streams") or [])
    except ValueError:
        return info
    for st in streams:
        if st.get("codec_type") == "video" and "video_codec" not in info:
            info["video_codec"] = st.get("codec_name")
            info["video_profile"] = st.get("profile")
            info["video_level"] = st.get("level")
            info["pix_fmt"] = st.get("pix_fmt")
        if st.get("codec_type") == "audio" and "audio_codec" not in info:
            info["audio_codec"] = st.get("codec_name")
            info["audio_profile"] = st.get("profile")
            info["audio_sample_rate"] = st.get("sample_rate")
            info["audio_channels"] = st.get("channels")
    return info


# ---------------------------------------------------------------- 길이 자동맞춤(P1) · 단일 measure(P2) — 2027-01-02 VIDOPT
def _env_on(name: str, default: bool = False) -> bool:
    v = str(os.environ.get(name) or "").strip().lower()
    return default if not v else (v not in ("0", "false", "off", "no"))


def _rate_pct(rate: str) -> int:
    m = re.search(r"([+-]?\d+)", str(rate or "0"))
    return int(m.group(1)) if m else 0


def _fit_next_pct(cur_pct: int, total: float, lo: float, hi: float) -> int:
    """범위 밖 길이를 맞출 다음 말 속도(%) — producer 렌더 재시도와 같은 공식·클램프(하한 -20 · 상한 +70)."""
    tgt = (hi - 1.0) if total > hi else (lo + 1.0)
    new = int(round((1 + cur_pct / 100.0) * (total / tgt) * 100 - 100))
    return max(-20, min(70, new))


def _reset_measure_state(scenes: list[Scene]) -> None:
    """자동 길이맞춤 재측정 전 상태 초기화 — 내레이션 없는 장면은 synth 가 다시 만들지 않으므로 이전 measure 결과를 지운다."""
    for sc in scenes:
        if not sc.narration:
            sc.audio = None
        sc.audio_len = 0.0
        sc.length = 0.0
        sc.start = 0.0


def run(cmd: list[str], what: str) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        die(f"{what} 실패\n명령: {' '.join(cmd)}\n{r.stderr.strip()[-2000:]}")


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# ---------------------------------------------------------------- scenes
@dataclass
class Scene:
    text: str = ""
    tts: str = ""
    image: str | None = None
    clip: str | None = None       # 2027-01-02 FLOW — AI 클립 mp4(있으면 정지 이미지 대신 클립 씬 + 투명 오버레이 PNG)
    duration: float | None = None
    min_duration: float = 1.5
    badge: str = ""
    sub: str = ""
    head: str = ""
    deal: str = ""
    crop_mode: str = ""          # 2026-12-24 N10 — 장면별 크롭(pad | center | pad_full), 빈 값이면 CLI 기본
    no_subtitle: bool = False    # 카드·공식 장면 자막 끄기(카드 출처와 겹침 방지)
    hold: float = 0.0            # 2026-12-27 UD v8 — 장면 끝에 붙이는 꼬리 여유(초 · 완성 화면 읽을 시간)
    hide_channel: bool = False   # 2026-12-24 FT — 자체 뉴스 카드 장면은 상단 채널명 글자를 그리지 않는다(카드 제목과 겹침 방지)
    no_veil: bool = False        # 2026-12-24 CN — 생활 카드뉴스 카드 장면은 자막용 하단 베일을 덮지 않는다(카드 글자 가림 방지)
    card_motion: dict | None = None   # 2026-12-25 C3M — 카드 3채널 2D 모션 메타(elements·panel_h·bg) · 없으면 정적 카드
    countdown: dict | None = None     # 2027-01-02 OP — 응시 구간 카운트다운 숫자(예 {"from":15,"to":1}) · 1초씩 작은 반투명 흰 글씨 · 상단 우측
    # 채워지는 값
    audio: Path | None = None
    audio_len: float = 0.0
    length: float = 0.0
    frame: Path | None = None
    start: float = 0.0

    @property
    def narration(self) -> str:
        return (self.tts or self.text).strip()


@dataclass
class Project:
    title: str = "shorts"
    voice: str = VOICE_MALE
    rate: str = "-5%"
    volume: str = "+0%"
    accent: str = "#FFD400"
    bgm: str | None = None
    bgm_volume: float = 0.18
    style: str = ""
    pitch: str = ""
    pad: float | None = None
    tail: float | None = None
    motion_zoom: float | None = None
    footer: dict | None = None
    cta: dict | None = None
    sub_max_lines: int = 3       # 2026-12-24 N10 — 자막 최대 줄 수(등대·벡터 2줄)
    sub_min_font: int = 48       # 이 크기 밑으로는 자동 축소하지 않고 검증 실패로 반환
    sub_max_chars: int = 0       # 한 줄 최대 글자 수(0 = 제한 없음 · 등대 16 · 벡터 18)
    sub_style: str = "bar_line"  # 2027-01-02 LH v4 — bar_line(기본·현행) | two_tier(2단 자막 옵션)
    transition_sec: float = 0.0  # 2026-12-25 CT — 정지 컷 전환 크로스디졸브 길이(초) · 0이면 기존 하드컷
    card_motion: dict | None = None   # 2026-12-25 C3M — 카드 3채널 모션 설정(전환·진행 바·배경 사진·효과음)
    scenes: list[Scene] = field(default_factory=list)


def load_project(args: argparse.Namespace) -> Project:
    if args.demo:
        p = Project(title="demo", voice=args.voice or VOICE_MALE, rate=args.rate, accent=args.accent)
        # 1문장 · 5초 안팎 시험 렌더
        p.scenes = [
            Scene(text="무료로 만드는 쇼츠 조립기",
                  tts="무료로 만드는 쇼츠 조립기, 지금 시작합니다.",
                  min_duration=3.5),
        ]
        return p

    if not args.script:
        die("--script 대본 JSON 또는 --demo 중 하나가 필요합니다.")
    raw: dict[str, Any] = json.loads(Path(args.script).read_text(encoding="utf-8"))
    p = Project(
        title=str(raw.get("title") or Path(args.script).stem),
        voice=args.voice or str(raw.get("voice") or VOICE_MALE),
        rate=str(raw.get("rate") or args.rate),
        volume=str(raw.get("volume") or args.volume),
        accent=str(raw.get("accent") or args.accent),
        bgm=args.bgm or raw.get("bgm"),
        bgm_volume=float(args.bgm_volume if args.bgm_volume is not None else raw.get("bgm_volume", 0.18)),
        style=str(args.style if getattr(args, "style", None) is not None else (raw.get("style") or "")),
        pitch=str(args.pitch if getattr(args, "pitch", None) is not None else (raw.get("pitch") or "")),
        pad=(float(raw["pad"]) if raw.get("pad") is not None else None),
        tail=(float(raw["tail"]) if raw.get("tail") is not None else None),
        motion_zoom=(float(raw["motion_zoom"]) if raw.get("motion_zoom") is not None else None),
        footer=(raw.get("footer") if isinstance(raw.get("footer"), dict) else None),
        cta=(raw.get("cta") if isinstance(raw.get("cta"), dict) else None),
        sub_max_lines=int(raw.get("sub_max_lines") or 3),
        sub_min_font=int(raw.get("sub_min_font") or 48),
        sub_max_chars=int(raw.get("sub_max_chars") or 0),
        sub_style=str(raw.get("sub_style") or "bar_line"),
        transition_sec=float(raw.get("transition_sec") or 0.0),
        card_motion=(raw.get("card_motion") if isinstance(raw.get("card_motion"), dict) else None),
    )
    base = Path(args.script).resolve().parent
    for i, s in enumerate(raw.get("scenes") or []):
        if not isinstance(s, dict):
            die(f"scenes[{i}] 형식이 잘못됐습니다(객체여야 함).")
        img = s.get("image")
        if img:
            ip = Path(img)
            if not ip.is_absolute():
                ip = (base / ip)
            if not ip.exists():
                die(f"scenes[{i}].image 파일이 없습니다: {ip}")
            img = str(ip)
        clip = s.get("clip")
        if clip:
            cp = Path(str(clip))
            if not cp.is_absolute():
                cp = (base / cp)
            if not cp.is_file():
                die(f"scenes[{i}].clip 파일이 없습니다: {cp}")
            clip = str(cp)
        p.scenes.append(Scene(
            text=str(s.get("text") or ""),
            tts=str(s.get("tts") or ""),
            image=img,
            clip=clip,
            duration=(float(s["duration"]) if s.get("duration") else None),
            min_duration=float(s.get("min_duration") or 1.5),
            badge=str(s.get("badge") or ""),
            sub=str(s.get("sub") or ""),
            head=str(s.get("head") or ""),
            deal=str(s.get("deal") or ""),
            crop_mode=str(s.get("crop_mode") or ""),
            no_subtitle=bool(s.get("no_subtitle")),
            hold=float(s.get("hold") or 0.0),
            hide_channel=bool(s.get("hide_channel")),
            no_veil=bool(s.get("no_veil")),
            card_motion=(s.get("card_motion") if isinstance(s.get("card_motion"), dict) else None),
            countdown=(s.get("countdown") if isinstance(s.get("countdown"), dict) else None),
        ))
    if not p.scenes:
        die("scenes 가 비어 있습니다.")
    if not any(sc.narration for sc in p.scenes):
        die("읽을 문장(tts/text)이 하나도 없습니다.")
    return p


# ---------------------------------------------------------------- tts
async def _tts_one(text: str, voice: str, rate: str, volume: str, out: Path, pitch: str = "") -> None:
    import edge_tts  # pip install edge-tts
    kwargs = {"text": text, "voice": voice, "rate": rate, "volume": volume}
    if pitch:
        kwargs["pitch"] = pitch
    com = edge_tts.Communicate(**kwargs)
    await com.save(str(out))


def synth(scenes: list[Scene], voice: str, rate: str, volume: str, work: Path, pitch: str = "") -> None:
    sem = asyncio.Semaphore(4)  # 동시 TTS 합성 제한
    
    async def _one(i: int, sc: Scene) -> None:
        if not sc.narration:
            return
        dst = work / f"tts_{i:02d}.mp3"
        last: Exception | None = None
        for attempt in range(3):          # edge-tts 는 가끔 끊긴다 → 3회 재시도
            try:
                async with sem:
                    await _tts_one(sc.narration, voice, rate, volume, dst, pitch=pitch)
                if dst.exists() and dst.stat().st_size > 800:
                    last = None
                    break
                last = RuntimeError("빈 오디오")
            except Exception as e:        # noqa: BLE001
                last = e
                await asyncio.sleep(1.5 * (attempt + 1))
        if last is not None:
            die(f"[{i}] 음성 합성 실패: {last}")
        sc.audio = dst
    
    async def _all() -> None:
        await asyncio.gather(*[_one(i, sc) for i, sc in enumerate(scenes)])
    
    asyncio.run(_all())


def silence(dst: Path, seconds: float) -> None:
    run([need_tool("ffmpeg"), "-y", "-v", "error", "-f", "lavfi",
         "-i", "anullsrc=r=24000:cl=mono", "-t", f"{max(seconds, 0.05):.3f}",
         "-c:a", "libmp3lame", "-b:a", "48k", str(dst)], "무음 생성")


def _measure_single(scenes: list[Scene], work: Path) -> None:
    """2027-01-02 VIDOPT P2 — 패딩(무음 채움)이 필요한 장면을 ffmpeg 1회 호출로 만든다(ASSEMBLER_MEASURE_SINGLE=1).
    오디오 있는 장면 `apad=whole_dur={sc.length}` → work/aud_{i}.mp3 · 무음 장면 anullsrc → work/sil_{i}.mp3.
    실패하면 예외를 올린다 — measure() 가 기존 silence()+concat 경로로 폴백한다(부분 변경 없음).
    """
    ff = need_tool("ffmpeg")
    jobs = []
    for i, sc in enumerate(scenes):
        gap = sc.length - sc.audio_len
        if gap > 0.02:
            jobs.append((i, sc.audio, gap, sc.length))
    if not jobs:
        return
    cmd = [ff, "-y", "-v", "error"]
    parts: list[str] = []
    outs: list[str] = []
    for k, (i, audio, gap, length) in enumerate(jobs):
        if audio:
            cmd += ["-i", str(audio)]
            parts.append(f"[{k}:a]apad=whole_dur={length:.3f}[a{i}]")
            dst = work / f"aud_{i:02d}.mp3"
        else:
            cmd += ["-f", "lavfi", "-t", f"{max(gap, 0.05):.3f}", "-i", "anullsrc=r=24000:cl=mono"]
            parts.append(f"[{k}:a]anull[a{i}]")
            dst = work / f"sil_{i:02d}.mp3"
        outs += ["-map", f"[a{i}]", "-c:a", "libmp3lame", "-b:a", "48k", str(dst)]
    cmd += ["-filter_complex", ";".join(parts)] + outs
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip()[-300:])
    for i, audio, gap, _length in jobs:
        sc = scenes[i]
        if audio:
            sc.audio = work / f"aud_{i:02d}.mp3"
        else:
            sc.audio = work / f"sil_{i:02d}.mp3"
            sc.audio_len = gap


def _durations_multi(scenes: list[Scene]) -> dict:
    """2027-01-02 VIDOPT P2 — 오디오 있는 장면들의 길이를 ffmpeg 1회 호출(입력별 Duration 줄)로 읽는다.
    Windows 에서는 ffprobe 1회 기동이 0.3초씩 들어 7씬이면 2.2초 → 한 번에 읽어 0.3초대로 줄인다.
    실패·부족하면 빈 dict 를 돌려주어 measure() 가 ffprobe_duration 으로 채워 넣는다(폴백).
    """
    items = [(i, sc.audio) for i, sc in enumerate(scenes) if sc.audio]
    if len(items) < 2:
        return {}
    cmd = [need_tool("ffmpeg"), "-hide_banner", "-nostats"]
    for _, audio in items:
        cmd += ["-i", str(audio)]
    cmd += ["-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except Exception:  # noqa: BLE001
        return {}
    out: dict = {}
    cur = None
    for ln in (r.stderr or "").splitlines():
        s = ln.strip()
        if s.startswith("Input #"):
            m = re.match(r"Input #(\d+)", s)
            cur = int(m.group(1)) if m else None
        elif cur is not None and cur < len(items) and s.startswith("Duration:"):
            mm = re.search(r"Duration: (\d+):(\d+):([\d.]+)", s)
            if mm:
                out[items[cur][0]] = int(mm.group(1)) * 3600 + int(mm.group(2)) * 60 + float(mm.group(3))
            cur = None
    return out


def measure(scenes: list[Scene], pad: float, work: Path, default_dur: float, tail: float | None = None) -> None:
    t = 0.0
    _single_on = _env_on("ASSEMBLER_MEASURE_SINGLE")
    _dur_multi: dict = {}
    if _single_on:
        try:                          # P2 — ffprobe 7회 기동 대신 ffmpeg 1회로 길이 읽기(실패 시 ffprobe 폴백)
            _dur_multi = _durations_multi(scenes)
        except Exception:  # noqa: BLE001
            _dur_multi = {}
    for i, sc in enumerate(scenes):
        if sc.audio:
            sc.audio_len = float(_dur_multi.get(i) or ffprobe_duration(sc.audio))
        if sc.duration:
            sc.length = float(sc.duration)
        elif sc.audio:
            gap_pad = pad if i < len(scenes) - 1 else (tail if tail is not None else pad)
            sc.length = max(sc.min_duration, sc.audio_len + gap_pad) + max(0.0, float(sc.hold or 0.0))
        else:
            sc.length = default_dur
    done = False
    if _single_on:
        try:                          # 2027-01-02 VIDOPT P2 — ffmpeg 1회로 패딩·무음 만들기(실패 시 기존 경로 폴백)
            _measure_single(scenes, work)
            done = True
        except Exception as _p2_err:  # noqa: BLE001
            print(f"[2/5] WARN measure 단일 호출 실패 → 기존 경로 폴백: {type(_p2_err).__name__}: {str(_p2_err)[:200]}", file=sys.stderr)
    if not done:
        for i, sc in enumerate(scenes):
            # 오디오가 장면보다 짧으면 무음으로 채운다.
            gap = sc.length - sc.audio_len
            if gap > 0.02:
                sil = work / f"sil_{i:02d}.mp3"
                silence(sil, gap)
                if sc.audio:
                    joined = work / f"aud_{i:02d}.mp3"
                    lst = work / f"alist_{i:02d}.txt"
                    lst.write_text(
                        "".join(f"file '{p.as_posix()}'\n" for p in (sc.audio, sil)), encoding="utf-8")
                    run([need_tool("ffmpeg"), "-y", "-v", "error", "-f", "concat", "-safe", "0",
                         "-i", str(lst), "-c:a", "libmp3lame", "-b:a", "48k", str(joined)],
                        "무음 붙이기")
                    sc.audio = joined
                else:
                    sc.audio = sil
                    sc.audio_len = gap
    for sc in scenes:
        sc.start = t
        t += sc.length


# ---------------------------------------------------------------- 클립 씬 가드(2027-01-02 FLOW)
def _has_clip_scenes(scenes: list[Scene]) -> bool:
    return any(bool(getattr(sc, "clip", None)) for sc in scenes or [])


def _validate_clip_scenes(scenes: list[Scene]) -> None:
    """클립 씬 길이 가드 — sc.length ≤ 8.0 하드 가드(넘으면 die) · ffprobe 클립 길이 ≥ sc.length(짧으면 die)."""
    for i, sc in enumerate(scenes or []):
        clip = getattr(sc, "clip", None)
        if not clip:
            continue
        if float(sc.length) > CLIP_MAX_SECONDS + 1e-6:
            die(f"클립 씬 길이 초과 — scenes[{i}] {sc.length:.2f}초 > {CLIP_MAX_SECONDS:.1f}초"
                " (대본 규칙: 클립 씬 나레이션 6.5초 이내 · 앞 8.0초만 사용 · 루프/슬로우 없음)")
        dur = ffprobe_duration(Path(str(clip)))
        if dur + 0.05 < float(sc.length):
            die(f"클립이 장면보다 짧습니다 — scenes[{i}] 클립 {dur:.2f}초 < 장면 {sc.length:.2f}초: {clip}")


# ---------------------------------------------------------------- frames
def cover(img: Image.Image, w: int, h: int, crop_mode: str = "pad") -> Image.Image:
    sw, sh = img.size
    if str(crop_mode or "pad") != "center" and sw / max(1, sh) > 1.2:
        # 가로 원본 — 자르지 않고 전체를 넣고 빈 곳은 흐린 배경
        bg = img.resize((w, h), Image.LANCZOS).filter(ImageFilter.GaussianBlur(36))
        fg = img.copy()
        fg.thumbnail((w, h), Image.LANCZOS)
        bg.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
        return bg
    scale = max(w / sw, h / sh)
    nw, nh = int(sw * scale + 0.5), int(sh * scale + 0.5)
    img = img.resize((nw, nh), Image.LANCZOS)
    left, top = (nw - w) // 2, (nh - h) // 2
    return img.crop((left, top, left + w, top + h))


def gradient_bg(w: int, h: int, accent: tuple[int, int, int]) -> Image.Image:
    """어두운 세로 그라데이션 + 강조색 기운 (시니어 기준: 고대비·눈부심 없음)"""
    base = Image.new("RGB", (1, h))
    top = (24, 30, 48)
    bottom = (10, 13, 22)
    for y in range(h):
        k = y / max(h - 1, 1)
        px = tuple(int(top[i] + (bottom[i] - top[i]) * k) for i in range(3))
        base.putpixel((0, y), px)
    img = base.resize((w, h))
    glow = Image.new("RGB", (w, h), (0, 0, 0))
    d = ImageDraw.Draw(glow)
    r = int(min(w, h) * 0.62)
    d.ellipse([w // 2 - r, int(h * 0.10) - r // 2, w // 2 + r, int(h * 0.10) + r],
              fill=tuple(int(c * 0.55) for c in accent))
    d.ellipse([w // 2 - r // 2, int(h * 0.72) - r // 3, w // 2 + r // 2, int(h * 0.72) + r // 3],
              fill=tuple(int(c * 0.28) for c in accent))
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    return Image.blend(img, glow, 0.62)


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_w: int, draw: ImageDraw.ImageDraw) -> list[str]:
    """한글은 어절 단위로 접는다. 폭을 넘는 어절은 글자 단위로 쪼갠다."""
    tokens: list[str] = []
    for word in text.replace("\n", " ").split():
        tokens.append(word)
    lines: list[str] = []
    cur = ""
    for tk in tokens:
        cand = f"{cur} {tk}".strip()
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
            continue
        if cur:
            lines.append(cur)
            cur = ""
        if draw.textlength(tk, font=font) <= max_w:
            cur = tk
        else:                                   # 너무 긴 어절은 글자로
            piece = ""
            for ch in tk:
                if draw.textlength(piece + ch, font=font) <= max_w:
                    piece += ch
                else:
                    lines.append(piece)
                    piece = ch
            cur = piece
    if cur:
        lines.append(cur)
    return lines


# ============================================================ 공통 글자 틀 (2026-12-24 FT)
# □(두부) 방지 — 맑은 고딕(Malgun Gothic)이 못 그리는 문자를 렌더 전에 지원 문자로 바꾸고, 남으면 렌더를 멈춘다.
#   · 줄바꿈·치환 함수를 이 파일에 둔다 — shorts_assembler 는 최상단에서 comma_shorts_layout 을 import 하지 않으므로
#     (render_frames·write_srt 안에서만 import) comma_shorts_layout 이 이 파일을 import 해도 순환은 없다.
DASH_CHARS = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"
TOFU_MAP = {"\u2026": "...", "\u00b7": "·", "\u2022": "·", "\u25cf": "·", "\u25a0": "·", "\u25a1": " ", "\u25af": " ",
            "\u26a0": "!", "\u2714": "O", "\u2705": "O", "\u2716": "X", "\u274c": "X", "\u00a0": " ",
            "\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u21d2": "=>", "\u21d4": "<=>"}
# 맑은 고딕이 그리는 문자 범위(실측 + KS X 1001 완성형 기호) — ASCII·한글·아래 범위 밖의 비ASCII 문자는 모두 위험으로 본다.
TOFU_SAFE_RANGES = ((0x00A0, 0x00FF),   # ° ± × ÷ ½ ¼ ¾ ² ³ · 등 라틴-1 기호
                    (0x2100, 0x213F),   # ℃ ℉ ℓ № 등
                    (0x2190, 0x2193),   # ← ↑ → ↓
                    (0x2460, 0x2473),   # ①~⑮
                    (0x25A0, 0x25CF),   # ■ □ ▲ △ ◆ ◇ ○ ● 등 도형
                    (0x2605, 0x2606),   # ★ ☆
                    (0x3131, 0x318E),   # 한글 자모
                    (0xAC00, 0xD7A3),   # 한글 음절
                    (0x3390, 0x33FF))   # ㎀~㎿ 단위 기호


def _is_tofu_char(ch: str) -> bool:
    """맑은 고딕이 못 그리는 문자인가 — 위험 범위 밖의 비ASCII 는 전부 위험(이모지·딩뱃·화살표 등)."""
    o = ord(ch)
    if o < 0x80:
        return False
    for lo, hi in TOFU_SAFE_RANGES:
        if lo <= o <= hi:
            return False
    return True


def tofu_risk(text: str) -> list:
    """아직 □ 로 깨질 위험이 남은 문자 목록 — 렌더 전 검사용."""
    return [ch for ch in str(text or "") if _is_tofu_char(ch)]


def safe_text(text: str) -> str:
    """□ 깨짐 방지 — 대시·말줄임·주의표시·스마트따옴표를 지원 문자로 바꾼다(그 밖의 위험 문자는 지우지 않는다 — clean_text 가 세운다)."""
    s = str(text or "")
    for ch in DASH_CHARS:
        s = s.replace(ch, "-")
    for k, v in TOFU_MAP.items():
        s = s.replace(k, v)
    return s.replace("\ufe0e", "").replace("\ufe0f", "").replace("\u200d", "")


def clean_text(text: str) -> str:
    """렌더 직전 공통 검사 — safe_text 로 바꾸고도 위험 문자가 남으면 ValueError 로 렌더를 멈춘다(□ 금지 · 무음 삭제 없음)."""
    s = safe_text(text)
    bad = sorted(set(tofu_risk(s)))
    if bad:
        raise ValueError("두부(□) 위험 문자: " + " ".join(bad))
    return s


def dedupe_lines(lines, limit: int = 3) -> list:
    """카드 불릿 중복 제거 — 공백·문장부호를 뺀 키가 같거나, 한쪽을 담으면서 길이비 0.8 이상·숫자까지 같을 때만 버린다."""
    out, keys, nums = [], [], []
    for ln in (lines or []):
        t = str(ln or "").strip()
        k = re.sub(r"[\s.,·!?%~…\-\[\](){}'\"]+", "", t).lower()
        ns = set(re.findall(r"\d+", t))
        if not k:
            continue
        if any(k == pk or ((k in pk or pk in k) and min(len(k), len(pk)) >= 0.8 * max(len(k), len(pk)) and ns == pn)
               for pk, pn in zip(keys, nums)):
            continue
        keys.append(k); nums.append(ns); out.append(t)
        if len(out) >= limit:
            break
    return out


def wrap_words(text: str, font: ImageFont.FreeTypeFont, max_w: int, draw: ImageDraw.ImageDraw,
               max_chars: int = 0, max_lines: int = 0) -> list[str]:
    """한글 어절(단어) 단위 줄바꿈 — 어절이 폭/글자 수를 넘으면 그 어절만 글자로 나눈다(예: 자/식 금지)."""
    out: list[str] = []
    cur = ""
    for tk in str(text or "").replace("\n", " ").split():
        cand = f"{cur} {tk}".strip()
        if draw.textlength(cand, font=font) <= max_w and (not max_chars or len(cand) <= max_chars):
            cur = cand
            continue
        if cur:
            out.append(cur); cur = ""
        if draw.textlength(tk, font=font) <= max_w and (not max_chars or len(tk) <= max_chars):
            cur = tk
        else:
            piece = ""
            for ch in tk:
                if draw.textlength(piece + ch, font=font) <= max_w and (not max_chars or len(piece) + 1 <= max_chars):
                    piece += ch
                else:
                    if piece:
                        out.append(piece)
                    piece = ch
            cur = piece
    if cur:
        out.append(cur)
    return out[:max_lines] if max_lines else out


def draw_text_block(img: Image.Image, text: str, font_path: str, accent: tuple[int, int, int],
                    max_lines: int = 3, min_font: int = 48, max_chars: int = 0) -> bool:
    """자막 블록 — 2026-12-24 N10: min_font 밑으로 자동 축소하지 않는다. 줄 수·한 줄 글자 수에 안 맞으면 False(검증 실패)."""
    if not text.strip():
        return True
    text = clean_text(text)      # 2026-12-24 FT — □ 깨짐 문자 사전 치환 + 렌더 전 검사
    w, h = img.size
    max_w = w - SAFE_LEFT - SAFE_RIGHT
    draw = ImageDraw.Draw(img)
    size = 84
    lines: list[str] = []
    font: ImageFont.FreeTypeFont | None = None
    fits = False
    _paras = [p for p in str(text).split("\n") if p.strip()]      # 2026-12-25 FN — 대본 text 의 줄바꿈(\n)은 자막 줄 경계로 지킨다
    while size >= int(min_font):
        font = ImageFont.truetype(font_path, size)
        lines = []
        for _p in _paras:
            lines.extend(wrap_text(_p, font, max_w, draw))
        if len(lines) <= max_lines and (not max_chars or all(len(x) <= int(max_chars) for x in lines)):
            fits = True
            break
        size -= 4
    if not fits:      # 2026-12-25 FN(v1.1) — 문단(줄바꿈)을 지키면 상한을 못 맞출 때 기존처럼 개행을 합쳐 접는 폴백
        for _sz in range(84, int(min_font) - 1, -4):
            font = ImageFont.truetype(font_path, _sz)
            _m = wrap_text(text, font, max_w, draw)
            if len(_m) <= max_lines and (not max_chars or all(len(x) <= int(max_chars) for x in _m)):
                lines = _m
                size = _sz
                fits = True
                break
    if not fits:
        return False
    assert font is not None
    line_h = int(size * 1.28)
    block_h = line_h * len(lines)
    top = SAFE_BOTTOM - block_h

    # 가독성: 자막 뒤 어두운 판(그라데이션)
    pad = 26
    plate = Image.new("RGBA", (w, block_h + pad * 2 + 24), (0, 0, 0, 0))
    pd = ImageDraw.Draw(plate)
    for y in range(plate.size[1]):
        a = int(190 * min(1.0, y / 90) * min(1.0, (plate.size[1] - y) / 40 + 0.25))
        pd.line([(0, y), (w, y)], fill=(0, 0, 0, a))
    img.paste(plate, (0, top - pad), plate)

    draw = ImageDraw.Draw(img)
    y = top
    for ln in lines:
        tw = draw.textlength(ln, font=font)
        x = (w - tw) / 2
        for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3), (-2, 2), (2, 2)):
            draw.text((x + dx, y + dy), ln, font=font, fill=(0, 0, 0, 255))
        draw.text((x, y), ln, font=font, fill=(255, 255, 255, 255))
        y += line_h

    # 2026-12-20(대표님): 자막 아래 노란 강조 밑줄 제거
    return True


# ============================================================ 2027-01-02 LH v4 — 2단 자막(파일럿 옵션 · LH_SUB_STYLE=two_tier)
TT_HEAD_Y0, TT_HEAD_Y1 = 180, 320          # 상단 헤드라인 밴드
TT_HEAD_SIZE_MIN, TT_HEAD_SIZE_MAX, TT_HEAD_MAX_CHARS = 54, 64, 18
TT_SUB_Y0, TT_SUB_Y1 = 1380, 1620          # 하단 자막 밴드
TT_SUB_SIZE_MIN, TT_SUB_SIZE_MAX = 72, 84
TT_SUB_MAX_CHARS, TT_SUB_MAX_LINES = 12, 2
TT_OUTLINE = 6
TT_LINE_SPACING = 1.15
TT_BG_ALPHA = 140                          # 검은 반투명 배경 55%
TT_BG_PAD = 24
TT_SIDE_MARGIN = 48                        # 12자×84px 가 들어가는 좌우 여백
TT_KEYWORD_COLOR = (255, 212, 0, 255)      # #FFD400 — 금액·기한·대상 숫자 정확히 1개
_TT_KEYWORD_RE = re.compile(r"\d[\d,.]*\s*(?:만\s*원|천\s*원|억\s*원|만원|원|%|퍼센트|세|명|개월|개|일|년|월|분|시간|회)")


def two_tier_keyword(text: str) -> str:
    """2단 자막 노란 키워드 — 금액·기한·대상 숫자 중 첫 1개(없으면 빈 문자열)."""
    m = _TT_KEYWORD_RE.search(str(text or ""))
    return m.group(0) if m else ""


def _tt_wrap_chars(s: str, max_chars: int) -> list[str]:
    out: list[str] = []
    for para in str(s or "").split("\n"):
        para = para.strip()
        while len(para) > max_chars:
            out.append(para[:max_chars])
            para = para[max_chars:]
        if para:
            out.append(para)
    return out


def draw_text_block_two_tier(img: Image.Image, text: str, font_path: str, accent: tuple[int, int, int],
                             head: str = "") -> bool:
    """2027-01-02 LH v4 — 2단 자막(파일럿 옵션 · LH_SUB_STYLE=two_tier · 기본 bar_line 유지).
    상단 헤드라인: y 180~320 · 54~64px · 18자 이내 1줄 (장면 head 가 있을 때만).
    하단 자막: y 1380~1620 · 72~84px 볼드 · 12자×최대 2줄 · 외곽선 6px · 행간 1.15 · 검은 반투명 배경(55%·패딩 24px)
    · 노란 키워드 정확히 1개(#FFD400 · 금액·기한·대상 숫자만). 규격을 못 맞추면 False(호출부가 기존처럼 die)."""
    text = clean_text(text)
    head = clean_text(head or "")
    w, h = img.size
    draw = ImageDraw.Draw(img, "RGBA")
    max_w = w - TT_SIDE_MARGIN * 2
    if head.strip():
        h1 = head.split("\n")[0].strip()
        if len(h1) > TT_HEAD_MAX_CHARS:
            return False
        hsize = TT_HEAD_SIZE_MAX
        hfont = ImageFont.truetype(font_path, hsize)
        while hsize > TT_HEAD_SIZE_MIN and draw.textlength(h1, font=hfont) > max_w:
            hsize -= 2
            hfont = ImageFont.truetype(font_path, hsize)
        if hsize < TT_HEAD_SIZE_MIN or draw.textlength(h1, font=hfont) > max_w:
            return False
        ty = TT_HEAD_Y0 + (TT_HEAD_Y1 - TT_HEAD_Y0 - hsize) // 2
        tw = draw.textlength(h1, font=hfont)
        draw.text(((w - tw) / 2, ty), h1, font=hfont, fill=(255, 255, 255, 255), stroke_width=4, stroke_fill=(0, 0, 0, 255))
    if not text.strip():
        return True
    lines = _tt_wrap_chars(text, TT_SUB_MAX_CHARS)
    if len(lines) > TT_SUB_MAX_LINES:
        return False
    size = TT_SUB_SIZE_MAX
    font = ImageFont.truetype(font_path, size)
    while size > TT_SUB_SIZE_MIN and any(draw.textlength(ln, font=font) > max_w for ln in lines):
        size -= 2
        font = ImageFont.truetype(font_path, size)
    if size < TT_SUB_SIZE_MIN or any(draw.textlength(ln, font=font) > max_w for ln in lines):
        return False
    line_h = int(round(size * TT_LINE_SPACING))
    block_h = line_h * len(lines)
    top = TT_SUB_Y1 - block_h
    if top < TT_SUB_Y0:
        return False
    max_line_w = max(draw.textlength(ln, font=font) for ln in lines)
    x0 = int((w - max_line_w) / 2 - TT_BG_PAD)
    x1 = int((w + max_line_w) / 2 + TT_BG_PAD)
    draw.rounded_rectangle([x0, top - TT_BG_PAD, x1, top + block_h + TT_BG_PAD], radius=18, fill=(0, 0, 0, TT_BG_ALPHA))
    kw = two_tier_keyword(text)
    y = top
    for ln in lines:
        tw = draw.textlength(ln, font=font)
        x = (w - tw) / 2
        if kw and kw in ln:
            pre, post = ln.split(kw, 1)
            cx = x
            for seg, color in ((pre, (255, 255, 255, 255)), (kw, TT_KEYWORD_COLOR), (post, (255, 255, 255, 255))):
                if not seg:
                    continue
                draw.text((cx, y), seg, font=font, fill=color, stroke_width=TT_OUTLINE, stroke_fill=(0, 0, 0, 255))
                cx += draw.textlength(seg, font=font)
            kw = ""        # 노란 키워드는 정확히 1개만
        else:
            draw.text((x, y), ln, font=font, fill=(255, 255, 255, 255), stroke_width=TT_OUTLINE, stroke_fill=(0, 0, 0, 255))
        y += line_h
    return True


def render_frames(p: Project, scenes: list[Scene], work: Path, font_path: str,
                  width: int, height: int, channel: str | None) -> None:
    if p.style == "comma":
        import comma_shorts_layout as L
        for i, sc in enumerate(scenes):
            frame = work / f"frame_{i:02d}.png"
            sd = {"text": sc.text, "tts": sc.tts, "badge": sc.badge, "sub": sc.sub, "head": sc.head, "deal": sc.deal}
            if sc.clip:      # 2027-01-02 FLOW — 클립 씬은 투명 오버레이 PNG(RGBA 1080×1920)만 그린다(클립이 배경·사진 자리)
                L.comma_overlay(i, sd, p.footer or {}, p.cta or {}, font_path).save(frame, "PNG")
            else:
                L.comma_frame(sc.image, i, sd, p.footer or {}, p.cta or {}, font_path).save(frame, "PNG")
            sc.frame = frame
        return
    accent = hex_rgb(p.accent)
    for i, sc in enumerate(scenes):
        if sc.clip:          # 클립 씬 — 정지 프레임 대신 투명 오버레이(베일·채널명·자막만)
            bg = None
        elif sc.image:
            src = Image.open(sc.image).convert("RGB")
            bg = cover(src, width, height, sc.crop_mode or "pad")
            if src.size[0] < width or src.size[1] < height:
                bg = bg.filter(ImageFilter.GaussianBlur(1.2))
            if not sc.no_veil:                           # 2026-12-24 CN — 카드뉴스 카드 장면은 베일 없이 그대로 보여 준다
                veil = Image.new("RGBA", (width, height), (0, 0, 0, 0))
                vd = ImageDraw.Draw(veil)
                for y in range(height):                  # 아래로 갈수록 진하게
                    a = int(150 * max(0.0, (y - height * 0.35) / (height * 0.65)))
                    vd.line([(0, y), (width, y)], fill=(0, 0, 0, a))
                bg = Image.alpha_composite(bg.convert("RGBA"), veil).convert("RGB")
        else:
            bg = gradient_bg(width, height, accent)

        img = Image.new("RGBA", (width, height), (0, 0, 0, 0)) if bg is None else bg.convert("RGBA")
        if bg is None and not sc.no_veil:
            _v = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            _vd = ImageDraw.Draw(_v)
            for _y in range(height):
                _a = int(150 * max(0.0, (_y - height * 0.35) / (height * 0.65)))
                _vd.line([(0, _y), (width, _y)], fill=(0, 0, 0, _a))
            img = Image.alpha_composite(img, _v)
        d = ImageDraw.Draw(img)
        # 2026-12-20(대표님): 상단 장면 진행 표시바(노란 가로선) 제거 · 상단 채널명은 부드러운 상단 그라데이션 + soft drop shadow로 부각(박스·테두리 없음)
        if channel and not sc.hide_channel:
            grad = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            gd = ImageDraw.Draw(grad)
            top_h = int(height * 0.22)
            for gy in range(top_h):
                ga = int(110 * (1 - gy / top_h))
                gd.line([(0, gy), (width, gy)], fill=(0, 0, 0, ga))
            img = Image.alpha_composite(img, grad)
            d = ImageDraw.Draw(img)
            f = ImageFont.truetype(font_path, 40)
            tx, ty = SAFE_LEFT, SAFE_TOP - 100
            d.text((tx + 2, ty + 3), channel, font=f, fill=(0, 0, 0, 120))
            d.text((tx + 1, ty + 2), channel, font=f, fill=(0, 0, 0, 70))
            d.text((tx, ty), channel, font=f, fill=(255, 255, 255, 252))

        if p.sub_style == "two_tier":      # 2027-01-02 LH v4 — 2단 자막(옵션 · 기본 bar_line)
            if not sc.no_subtitle and not draw_text_block_two_tier(img, sc.text, font_path, accent, sc.head):
                die(f"자막 검증 실패(2단) — 장면 {i + 1} 두 줄 자막이 12자×2줄·72~84px 규격에 안 맞습니다: {sc.text[:40]!r}")
        elif not sc.no_subtitle and not draw_text_block(img, sc.text, font_path, accent, p.sub_max_lines,
                                                     p.sub_min_font, p.sub_max_chars):
            die(f"자막 검증 실패 — 장면 {i + 1} 자막이 {p.sub_max_lines}줄·{p.sub_min_font}px·한 줄 {p.sub_max_chars}자 안에 안 들어갑니다: {sc.text[:40]!r}")
        frame = work / f"frame_{i:02d}.png"
        img.convert("RGBA" if sc.clip else "RGB").save(frame, "PNG")
        sc.frame = frame


# ============================================================ 클립 씬 조립 (2027-01-02 FLOW)
def _clip_zoom_filter(motion: bool, motion_zoom: float | None, fps: int, w: int, h: int) -> str:
    if not motion:
        return ""
    if motion_zoom:
        rate = (float(motion_zoom) - 1.0) / max(int(round(CLIP_MAX_SECONDS * fps)) - 1, 1)
        return (f",zoompan=z='min(1+{rate:.6f}*on,{float(motion_zoom):.3f})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                f":d=1:s={w}x{h}:fps={fps}")
    return (f",zoompan=z='min(1+0.00035*on,1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps}")


def _run_segment(cmd: list[str], what: str, timeout: float | None = None) -> None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{what} 타임아웃 {float(timeout or 0):.0f}초") from None
    if r.returncode != 0:
        raise RuntimeError(f"{what} 실패: {(r.stderr or '')[-600:]}")


def _clip_segment(sc: Scene, i: int, work: Path, fps: int, w: int, h: int) -> Path:
    """클립 1컷 → seg_{i}.mp4 — 앞 8.0초만 쓰고 sc.length 로 trim(루프·슬로우 없음) · 투명 오버레이 합성 · 120초 타임아웃."""
    seg = work / f"seg_{i:02d}.mp4"
    length = float(sc.length)
    filt = (f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"setsar=1,fps={fps},trim=duration={length:.3f},setpts=PTS-STARTPTS[base];"
            f"[1:v]format=rgba[ov];[base][ov]overlay=0:0:format=auto,format=yuv420p[v]")
    cmd = [need_tool("ffmpeg"), "-y", "-v", "error", "-ss", "0", "-t", f"{min(CLIP_MAX_SECONDS, length):.3f}",
           "-i", str(sc.clip), "-i", str(sc.frame), "-filter_complex", filt, "-map", "[v]", "-an",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", *VIDEO_PROFILE_ARGS,
           "-r", str(fps), "-t", f"{length:.3f}", str(seg)]
    _run_segment(cmd, f"클립 세그먼트 {i + 1}컷", timeout=CLIP_SEG_TIMEOUT_S)
    return seg


def _clip_fallback_segment(sc: Scene, i: int, work: Path, fps: int, w: int, h: int,
                           motion: bool, motion_zoom: float | None) -> Path:
    """클립 세그먼트 실패·타임아웃 → 그 컷만 0원 모션 대체(원본 사진 zoompan + 오버레이 PNG · 같은 코덱·fps)."""
    seg = work / f"seg_{i:02d}.mp4"
    length = float(sc.length)
    zoom = _clip_zoom_filter(motion, motion_zoom, fps, w, h)
    if sc.image and Path(str(sc.image)).is_file():
        cmd = [need_tool("ffmpeg"), "-y", "-v", "error",
               "-loop", "1", "-framerate", str(fps), "-t", f"{length:.3f}", "-i", str(sc.image),
               "-i", str(sc.frame), "-filter_complex",
               (f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,"
                f"setsar=1,fps={fps}{zoom}[base];[1:v]format=rgba[ov];"
                f"[base][ov]overlay=0:0:format=auto,format=yuv420p[v]"),
               "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", *VIDEO_PROFILE_ARGS,
               "-r", str(fps), "-t", f"{length:.3f}", str(seg)]
    else:
        cmd = [need_tool("ffmpeg"), "-y", "-v", "error",
               "-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r={fps}:d={length:.3f}", "-i", str(sc.frame),
               "-filter_complex", "[0:v]format=rgba[base];[1:v]format=rgba[ov];[base][ov]overlay=0:0:format=auto,format=yuv420p[v]",
               "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", *VIDEO_PROFILE_ARGS,
               "-r", str(fps), "-t", f"{length:.3f}", str(seg)]
    _run_segment(cmd, f"클립 대체(0원 모션) 세그먼트 {i + 1}컷", timeout=CLIP_SEG_TIMEOUT_S)
    return seg


def _still_segment(frame: Path, length: float, seg: Path, fps: int, w: int, h: int,
                   motion: bool, motion_zoom: float | None) -> Path:
    """정지 컷 → 클립과 같은 코덱·fps·해상도 세그먼트(concat -c copy 용)."""
    vf = f"scale={w}:{h},fps={fps}{_clip_zoom_filter(motion, motion_zoom, fps, w, h)},format=yuv420p"
    cmd = [need_tool("ffmpeg"), "-y", "-v", "error", "-loop", "1", "-framerate", str(fps),
           "-t", f"{float(length):.3f}", "-i", str(frame), "-vf", vf, "-an",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", *VIDEO_PROFILE_ARGS,
           "-r", str(fps), "-t", f"{float(length):.3f}", str(seg)]
    _run_segment(cmd, f"정지 세그먼트 {seg.stem}", timeout=CLIP_SEG_TIMEOUT_S)
    return seg


def build_video_clips(p: Project, scenes: list[Scene], work: Path, out: Path, fps: int,
                      bgm: str | None, bgm_volume: float, font_path: str,
                      width: int, height: int, motion: bool = True) -> None:
    """클립 씬 혼합 조립 (2027-01-02 FLOW) — 컷마다 개별 세그먼트 선변환 → `-f concat -c copy` → 기존 음성·BGM 경로.

    · fps 24 고정(마크) · 세그먼트 1컷 타임아웃 120초(초과 → 그 컷 0원 모션 대체 · 전체는 기존 420초 안) ·
      filter_complex concat 금지 · 클립당 trim 은 앞 8.0초(content) → sc.length · 렌더 병렬 금지 유지.
    """
    ff = need_tool("ffmpeg")
    fps = CLIP_FPS
    segs: list[Path] = []
    for i, sc in enumerate(scenes):
        seg = work / f"seg_{i:02d}.mp4"
        if sc.clip:
            try:
                _clip_segment(sc, i, work, fps, width, height)
            except Exception as err:  # noqa: BLE001 — 그 컷만 0원 모션 대체
                print(f"[4/5] WARN 클립 세그먼트 실패 → {i + 1}컷 0원 모션 대체: {type(err).__name__}: {str(err)[:200]}",
                      file=sys.stderr)
                try:
                    seg.unlink(missing_ok=True)
                except OSError:
                    pass
                _clip_fallback_segment(sc, i, work, fps, width, height, motion, p.motion_zoom)
        else:
            _still_segment(sc.frame, sc.length, seg, fps, width, height, motion, p.motion_zoom)
        segs.append(seg)
    slist = work / "seg_list.txt"
    slist.write_text("".join(f"file '{s.as_posix()}'\n" for s in segs), encoding="utf-8")
    total = sum(sc.length for sc in scenes)
    tmp_v = work / "video_only.mp4"
    run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(slist), "-c", "copy", str(tmp_v)],
        "세그먼트 이어붙이기(concat copy)")
    mux_audio_tracks(scenes, work, out, total, bgm, bgm_volume, tmp_v)


# ============================================================ 카드 3채널 2D 모션 (2026-12-25 C3M)
def _card_motion_subtitle_layer(sc: Scene, width: int, height: int, font_path: str, accent: tuple[int, int, int],
                                max_lines: int, min_font: int, max_chars: int):
    """모션 카드 장면의 하단 낭독 자막만 투명 캔버스에 따로 그린다 → (rgb, mask, x, y).
    자막이 줄 수·글자 크기·글자 수 상한을 못 맞추면 False(호출부가 기존처럼 die)."""
    if sc.no_subtitle or not (sc.text or "").strip():
        return None
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if not draw_text_block(layer, sc.text, font_path, accent, max_lines, min_font, max_chars):
        return False
    bbox = layer.getchannel("A").getbbox()
    if not bbox:
        return None
    crop = layer.crop(bbox)
    return (crop.convert("RGB"), crop.getchannel("A"), bbox[0], bbox[1])


def mux_audio_tracks(scenes: list[Scene], work: Path, out: Path, total: float, bgm: str | None,
                     bgm_volume: float, tmp_v: Path, sfx_wav: str | None = None) -> None:
    """영상(tmp_v)에 음성·BGM·(카드 3채널이면)효과음 트랙을 합쳐 최종 MP4 로 — build_video 와 모션 경로가 함께 쓴다."""
    ff = need_tool("ffmpeg")
    alist = work / "audio_list.txt"
    alist.write_text("".join(f"file '{sc.audio.as_posix()}'\n" for sc in scenes if sc.audio), encoding="utf-8")
    have_audio = any(sc.audio for sc in scenes)
    tmp_a = work / "audio_only.m4a"
    if have_audio:
        run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(alist),
             "-c:a", "aac", "-b:a", "128k", *AUDIO_ARGS, str(tmp_a)], "음성 합치기")
    have_bgm = bool(bgm and Path(bgm).exists())
    have_sfx = bool(sfx_wav and Path(sfx_wav).exists())
    fade_start = max(0.0, total - 1.2)
    if have_bgm or have_sfx:
        # 입력: 0=영상, 1=음성(있으면), 그다음 BGM·효과음 — 모두 amix 로 섞는다(normalize=0: 음량 그대로)
        cmd = [ff, "-y", "-v", "error", "-i", str(tmp_v)]
        parts, mix_in, idx = [], [], 1
        if have_audio:
            cmd += ["-i", str(tmp_a)]
            parts.append(f"[{idx}:a]anull[a{idx}]")
            mix_in.append(f"[a{idx}]")
            idx += 1
        if have_bgm:
            cmd += ["-stream_loop", "-1", "-i", bgm]
            parts.append(f"[{idx}:a]volume={bgm_volume:.3f},afade=t=out:st={fade_start:.2f}:d=1.2[a{idx}]")
            mix_in.append(f"[a{idx}]")
            idx += 1
        if have_sfx:
            cmd += ["-i", str(sfx_wav)]
            parts.append(f"[{idx}:a]aresample=44100,aformat=channel_layouts=stereo[a{idx}]")
            mix_in.append(f"[a{idx}]")
            idx += 1
        parts.append("".join(mix_in) + f"amix=inputs={len(mix_in)}:duration=first:dropout_transition=0:normalize=0[a]")
        cmd += ["-filter_complex", ";".join(parts), "-map", "0:v", "-map", "[a]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", *AUDIO_ARGS,
                "-shortest", "-t", f"{total:.3f}", *FASTSTART_ARGS, str(out)]
        run(cmd, "BGM·효과음 믹싱" if have_bgm else "효과음 믹싱")
        return
    if have_audio:
        run([ff, "-y", "-v", "error", "-i", str(tmp_v), "-i", str(tmp_a),
             "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
             *AUDIO_ARGS, "-shortest", "-t", f"{total:.3f}", *FASTSTART_ARGS, str(out)], "영상+음성 붙이기")
        return
    # 무음 영상도 faststart 로 remux (기존 shutil.move 는 moov 가 뒤에 남았다)
    run([ff, "-y", "-v", "error", "-i", str(tmp_v), "-c", "copy", *FASTSTART_ARGS, str(out)],
        "무음 영상 remux")
    tmp_v.unlink(missing_ok=True)


def card3_preset() -> str:
    """2027-01-02 P3 — 카드모션 인코딩 프리셋 경량화: env CARD3_PRESET(superfast 등) · 미설정/이상값 = veryfast(현행)."""
    v = str(os.environ.get("CARD3_PRESET", "") or "").strip().lower()
    return v if v in ("ultrafast", "superfast", "veryfast", "faster", "fast") else "veryfast"


def build_video_motion(p: Project, scenes: list[Scene], work: Path, out: Path, fps: int,
                       bgm: str | None, bgm_volume: float, font_path: str,
                       width: int, height: int) -> None:
    """카드 3채널 2D 모션 경로 — 프레임 1장씩 Pillow → ffmpeg rawvideo 파이프(메모리 상한 고정) → 음성·BGM·효과음 믹싱.
    2026-12-25 C3M: 장면 전환 크로스디졸브 · 순차 등장 · 상단 진행 바 · 배경 드리프트 · SFX.
    """
    import card_motion as CM
    ff = need_tool("ffmpeg")
    accent = hex_rgb(p.accent)
    cm = p.card_motion if isinstance(p.card_motion, dict) else {}
    total = sum(sc.length for sc in scenes)
    sub_cache: dict = {}

    def _sub(sc: Scene):
        key = id(sc)
        if key not in sub_cache:
            lay = _card_motion_subtitle_layer(sc, width, height, font_path, accent,
                                              p.sub_max_lines, p.sub_min_font, p.sub_max_chars)
            if lay is False:
                die(f"자막 검증 실패(모션 카드) — 장면 자막이 {p.sub_max_lines}줄·{p.sub_min_font}px·한 줄 {p.sub_max_chars}자 안에 안 들어갑니다: {sc.text[:40]!r}")
            sub_cache[key] = lay
        return sub_cache[key]

    renderer = CM.CardMotionRenderer(scenes, fps=fps, width=width, height=height, config=cm,
                                     cover_fn=cover, gradient_fn=gradient_bg, accent=accent,
                                     subtitle_fn=_sub)
    tmp_v = work / "video_only.mp4"
    _preset = card3_preset()          # 2027-01-02 P3 — 카드모션 인코딩 프리셋 경량화(env CARD3_PRESET · 기본 veryfast)
    cmd = [ff, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
           "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", _preset, "-crf", "20",
           *VIDEO_PROFILE_ARGS, "-t", f"{total:.3f}", str(tmp_v)]
    err_log = work / "ffmpeg_motion_err.log"
    with open(err_log, "wb") as _ef:      # stderr 는 파이프 대신 파일 — 긴 출력에도 stdin 쓰기가 막히지 않는다(Windows·8GB 안전)
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=_ef)
        try:
            for buf in renderer.frames():
                proc.stdin.write(buf)        # 한 프레임씩 바로 흘려보낸다 — 쌓지 않는다
            proc.stdin.close()
        except BrokenPipeError:
            pass
        rc = proc.wait()
    err = err_log.read_text(encoding="utf-8", errors="replace") if err_log.exists() else ""
    if rc != 0 or not tmp_v.exists():
        raise RuntimeError(f"모션 영상 프레임 합치기(rawvideo 파이프) 실패\n{err.strip()[-1500:]}")   # v1.1 — Exception → main() 이 정적 경로로 폴백
    sfx_cfg = cm.get("sfx") if isinstance(cm.get("sfx"), dict) else {}
    sfx_wav = None
    if sfx_cfg.get("enabled"):
        sfx_wav = CM.build_sfx_track(renderer.sfx_events(), total, work / "sfx_track.wav")
    if sfx_wav and bgm:
        bgm_volume = min(float(bgm_volume or 0.0), 0.06)   # 효과음이 있으면 BGM 은 -24dB 이하(TTS 가독성 우선)
    mux_audio_tracks(scenes, work, out, total, bgm, bgm_volume, tmp_v, sfx_wav=sfx_wav)


# ---------------------------------------------------------------- mux
def _countdown_filters(cd: dict | None, local_start: float, font_path: str, scene_len: float | None = None) -> str:
    """2027-01-02 OP — 응시 구간 카운트다운(예 15→1 · 1초씩)을 장면 스트림에 drawtext 로 그린다.
    · 작고 은은한 반투명 흰 글씨 · 상단 우측(BLINK LAB 반대편 · 우측 여백 120 · y=236)
    · local_start: 이 장면 스트림의 로컬 0초 → 장면 완전 표시 시작까지의 지연(크로스디졸브 xf).
    · cd['sync'] 가 참이고 scene_len 이 있으면 숫자 개수를 실제 응시 길이(장면 길이 − local_start)에 맞춘다."""
    if not isinstance(cd, dict):
        return ""
    try:
        v_from = int(cd.get("from") or 0)
        v_to = int(cd.get("to") or 0)
        step = float(cd.get("step") or 1.0)
        size = int(cd.get("size") or 50)
        alpha = float(cd.get("alpha") if cd.get("alpha") is not None else 0.42)
        if cd.get("sync") and scene_len and float(scene_len) > 0:
            v_from = max(v_to + 1, int(round(float(scene_len) - float(local_start or 0.0))))
    except (TypeError, ValueError):
        return ""
    if v_from <= v_to or step <= 0:
        return ""
    ff = str(font_path).replace("\\", "/").replace(":", "\\:")
    out = []
    for k in range(v_from - v_to + 1):
        t0 = local_start + k * step
        t1 = t0 + step
        out.append(
            f",drawtext=fontfile='{ff}':text='{v_from - k}':fontsize={size}:fontcolor=white@{alpha:.2f}"
            f":shadowcolor=black@0.28:shadowx=2:shadowy=2"
            f":x=w-text_w-120:y=236:enable='between(t,{t0:.3f},{t1:.3f})'"
        )
    return "".join(out)


def build_video(p: Project, scenes: list[Scene], work: Path, out: Path,
                fps: int, bgm: str | None, bgm_volume: float, motion: bool = False,
                motion_zoom: float | None = None, transition: float = 0.0) -> None:
    ff = need_tool("ffmpeg")
    vlist = work / "video_list.txt"
    vlist.write_text("".join(
        f"file '{sc.frame.as_posix()}'\nduration {sc.length:.3f}\n" for sc in scenes if sc.frame
    ) + f"file '{scenes[-1].frame.as_posix()}'\n", encoding="utf-8")   # 마지막 프레임 유지

    alist = work / "audio_list.txt"
    alist.write_text("".join(
        f"file '{sc.audio.as_posix()}'\n" for sc in scenes if sc.audio
    ), encoding="utf-8")

    total = sum(sc.length for sc in scenes)
    tmp_v = work / "video_only.mp4"
    
    # 1-pass 인코딩: motion(zoompan)을 첫 인코딩에 합침
    vf = f"scale={_SIZE['w']}:{_SIZE['h']},fps={fps},format=yuv420p"
    if motion:
        if motion_zoom:
            total_frames = max(int(round(total * fps)), 1)
            rate = (float(motion_zoom) - 1.0) / max(total_frames - 1, 1)
            vf += (f",zoompan=z='min(1+{rate:.6f}*on,{float(motion_zoom):.3f})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                   f":d=1:s={_SIZE['w']}x{_SIZE['h']}:fps={fps}")
        else:
            vf += (f",zoompan=z='min(1+0.00035*on,1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                   f":d=1:s={_SIZE['w']}x{_SIZE['h']}:fps={fps}")
    
    xf = max(0.0, float(transition or 0.0))
    if xf > 0 and not motion and len(scenes) > 1:
        # 2026-12-25 CT — 정지 컷 전환 크로스디졸브: 컷 경계 xf 초 전에 앞 컷 끝·뒷 컷 처음이 겹쳐 바뀐다(전체 길이는 그대로).
        #   i번 컷 스틸 길이 = sc.length + xf(i>0) → xfade offset = 지금까지 누적 길이 - xf · 총 길이 = sum(sc.length)
        xin, xparts, xacc = [], [], 0.0
        for i, sc in enumerate(scenes):
            xdur = sc.length + (xf if i > 0 else 0.0)
            xin += ["-loop", "1", "-framerate", str(fps), "-t", f"{xdur:.3f}", "-i", str(sc.frame)]
            _cd = _countdown_filters(sc.countdown, (xf if i > 0 else 0.0), pick_font(None), sc.length) if sc.countdown else ""
            xparts.append(f"[{i}:v]scale={_SIZE['w']}:{_SIZE['h']},fps={fps},format=yuv420p,setsar=1,settb=AVTB{_cd}[v{i}]")
        xlast = "v0"
        for i, sc in enumerate(scenes):
            if i == 0:
                xacc = sc.length
                continue
            xparts.append(f"[{xlast}][v{i}]xfade=transition=fade:duration={xf:.3f}:offset={max(0.0, xacc - xf):.3f}[x{i}]")
            xlast = f"x{i}"
            xacc += sc.length
        run([ff, "-y", "-v", "error", *xin, "-filter_complex", ";".join(xparts), "-map", f"[{xlast}]",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", *VIDEO_PROFILE_ARGS,
             "-t", f"{total:.3f}", str(tmp_v)],
            "영상 프레임 합치기(1-pass · 크로스디졸브)")
    else:
        run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(vlist),
             "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", *VIDEO_PROFILE_ARGS,
             "-t", f"{total:.3f}", str(tmp_v)],
            "영상 프레임 합치기(1-pass)")

    mux_audio_tracks(scenes, work, out, total, bgm, bgm_volume, tmp_v)


def write_srt(scenes: list[Scene], out: Path, comma: bool = False) -> None:
    lines: list[str] = []
    if comma:
        import comma_shorts_layout as _L
        idx = 0
        for sc in scenes:
            for (st, en, txt) in _L.comma_cues(sc, sc.start, sc.length):
                idx += 1
                lines += [str(idx), f"{srt_time(st)} --> {srt_time(en)}", str(txt).strip(), ""]
        out.write_text("\n".join(lines), encoding="utf-8")
        return
    for i, sc in enumerate(scenes, 1):
        if not sc.text.strip():
            continue
        lines += [str(i), f"{srt_time(sc.start)} --> {srt_time(sc.start + sc.length)}",
                  sc.text.strip(), ""]
    out.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="쇼츠 조립기 (1080x1920 · edge-tts · ffmpeg)")
    ap.add_argument("--script", help="대본 JSON 경로")
    ap.add_argument("--demo", action="store_true", help="샘플 5초 시험 렌더")
    ap.add_argument("--out", required=True, help="출력 MP4 경로")
    ap.add_argument("--voice", default=None, help=f"{VOICE_MALE} / {VOICE_FEMALE}")
    ap.add_argument("--rate", default="-5%")
    ap.add_argument("--volume", default="+0%")
    ap.add_argument("--style", default=None, help="화면 틀 스타일(comma = 쉼표 2채널 전용 레이아웃)")
    ap.add_argument("--pitch", default=None, help="edge-tts 피치(예 +3Hz)")
    ap.add_argument("--accent", default="#FFD400")
    ap.add_argument("--bgm", default=None)
    ap.add_argument("--bgm-volume", dest="bgm_volume", type=float, default=None)
    ap.add_argument("--pad", type=float, default=0.35, help="문장 뒤 여유(초)")
    ap.add_argument("--scene-duration", type=float, default=3.0, help="음성 없는 장면 길이")
    ap.add_argument("--width", type=int, default=W_DEFAULT)
    ap.add_argument("--height", type=int, default=H_DEFAULT)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--fit-min", dest="fit_min", type=float, default=None, help="자동 길이맞춤 하한(초) — 없으면 끔(P1)")
    ap.add_argument("--fit-max", dest="fit_max", type=float, default=None, help="자동 길이맞춤 상한(초) — 없으면 끔(P1)")
    ap.add_argument("--fit-max-rounds", dest="fit_max_rounds", type=int, default=2, help="자동 길이맞춤 최대 횟수(기본 2)")
    ap.add_argument("--font", default=None, help="한글 폰트 경로(기본: malgunbd.ttf 자동)")
    ap.add_argument("--channel", default=None, help="좌상단 채널 이름(선택)")
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--keep", action="store_true", help="중간 파일 보관")
    ap.add_argument("--srt", action="store_true", help="옆에 .srt 자막도 남긴다")
    ap.add_argument("--motion", action="store_true", help="약한 줌(움직임)을 넣는다(F6 정지 화면 방지)")
    ap.add_argument("--lufs", type=float, default=None, help="라우드니스 목표 LUFS (단일 패스 loudnorm, TP -1.5/LRA 10)")
    ap.add_argument("--crop-mode", dest="crop_mode", default=None, choices=["pad", "center", "pad_full"],
                    help="장면 기본 크롭 모드(장면별 crop_mode 가 있으면 그쪽 우선)")
    ap.add_argument("--sub-max-lines", dest="sub_max_lines", type=int, default=None, help="자막 최대 줄 수")
    ap.add_argument("--sub-min-font", dest="sub_min_font", type=int, default=None, help="자막 최소 글자 크기(미달이면 검증 실패)")
    ap.add_argument("--sub-max-chars", dest="sub_max_chars", type=int, default=None, help="자막 한 줄 최대 글자 수(0=제한 없음)")
    ap.add_argument("--no-motion", action="store_true", help="줌 모션 끄기(카드·공식 장면 중심 영상)")
    args = ap.parse_args(argv)

    need_tool("ffmpeg")
    need_tool("ffprobe")
    _SIZE["w"], _SIZE["h"] = args.width, args.height
    font_path = pick_font(args.font)

    p = load_project(args)
    if args.crop_mode:
        for sc in p.scenes:
            sc.crop_mode = sc.crop_mode or args.crop_mode
    if args.sub_max_lines is not None:
        p.sub_max_lines = max(1, int(args.sub_max_lines))
    if args.sub_min_font is not None:
        p.sub_min_font = max(16, int(args.sub_min_font))
    if args.sub_max_chars is not None:
        p.sub_max_chars = max(0, int(args.sub_max_chars))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    work = Path(args.workdir) if args.workdir else Path(
        tempfile.mkdtemp(prefix="shorts_"))
    work.mkdir(parents=True, exist_ok=True)

    print(f"[1/5] 음성 합성 · {len(p.scenes)}장면 · voice={p.voice} rate={p.rate}")
    synth(p.scenes, p.voice, p.rate, p.volume, work, pitch=p.pitch)

    print("[2/5] 길이 계산")
    pad = p.pad if p.pad is not None else args.pad
    measure(p.scenes, pad, work, args.scene_duration, tail=p.tail)

    # 2027-01-02 VIDOPT P1 — 자동 길이맞춤: 렌더 뒤 재렌더 대신 여기서 말 속도를 최대 2회 조정(같은 공식·상한 +70%)
    fit_log: list[dict] = []
    fit_rounds = 0
    if args.fit_min is not None and args.fit_max is not None and float(args.fit_max) > float(args.fit_min) \
            and not _has_clip_scenes(p.scenes):
        # 2027-01-02 FLOW — 클립 씬이 있으면 자동 길이맞춤(P1) 생략(고정 8초 클립과 말 속도 자동조정 충돌)
        _lo, _hi = float(args.fit_min), float(args.fit_max)
        _max_rounds = max(0, min(5, int(args.fit_max_rounds if args.fit_max_rounds is not None else 2)))
        while fit_rounds < _max_rounds:
            total = sum(sc.length for sc in p.scenes)
            if _lo <= total <= _hi:
                break
            cur = _rate_pct(p.rate)
            new = _fit_next_pct(cur, total, _lo, _hi)
            if new == cur:              # 더 조정해도 달라지지 않으면 중단 → producer 재렌더 백스톱
                break
            fit_rounds += 1
            p.rate = f"{new:+d}%"
            print(f"[2/5] 길이 자동맞춤 {fit_rounds}/{_max_rounds} · {total:.2f}초 → rate {p.rate}")
            _reset_measure_state(p.scenes)
            synth(p.scenes, p.voice, p.rate, p.volume, work, pitch=p.pitch)
            measure(p.scenes, pad, work, args.scene_duration, tail=p.tail)
            fit_log.append({"round": fit_rounds, "total": round(total, 2), "rate": p.rate})

    _validate_clip_scenes(p.scenes)    # 2027-01-02 FLOW — 클립 씬 8.0초 하드 가드 · ffprobe 길이 ≥ 장면 길이

    print("[3/5] 프레임 렌더")
    render_frames(p, p.scenes, work, font_path, args.width, args.height, args.channel)

    print("[4/5] 영상 조립 · BGM " + ("있음" if (p.bgm and Path(p.bgm).exists()) else "없음"))
    _cm_on = bool(isinstance(p.card_motion, dict) and p.style != "comma"
                  and any(isinstance(sc.card_motion, dict) for sc in p.scenes))
    if _has_clip_scenes(p.scenes):
        build_video_clips(p, p.scenes, work, out, args.fps, p.bgm, p.bgm_volume, font_path,
                          args.width, args.height, motion=(args.motion and not args.no_motion))
    elif _cm_on:
        try:
            build_video_motion(p, p.scenes, work, out, args.fps, p.bgm, p.bgm_volume, font_path,
                               args.width, args.height)
        except Exception as _cm_err:      # noqa: BLE001 — v1.1 fail-open: 모션 경로 실패는 로그만 남기고 기존 정적 렌더로 폴백
            #   (자막 검증 실패는 die → SystemExit 라 여기서 안 잡힌다 — 의도적으로 막아야 하는 실패)
            print(f"[4/5] WARN 카드 모션 실패 → 기존 정적 렌더로 폴백: {type(_cm_err).__name__}: {str(_cm_err)[:200]}", file=sys.stderr)
            if out.exists():
                out.unlink()
            build_video(p, p.scenes, work, out, args.fps, p.bgm, p.bgm_volume,
                        motion=(args.motion and not args.no_motion), motion_zoom=p.motion_zoom,
                        transition=p.transition_sec)
    else:
        build_video(p, p.scenes, work, out, args.fps, p.bgm, p.bgm_volume,
                    motion=(args.motion and not args.no_motion), motion_zoom=p.motion_zoom,
                    transition=p.transition_sec)

    if args.lufs is not None:
        ff = need_tool("ffmpeg")
        norm = out.with_name(out.stem + "_norm.mp4")
        run([ff, "-y", "-v", "error", "-i", str(out), "-c:v", "copy",
             "-af", f"loudnorm=I={args.lufs}:TP=-1.5:LRA=10",
             "-c:a", "aac", "-b:a", "192k", *AUDIO_ARGS, *FASTSTART_ARGS, str(norm)], "라우드니스 정규화")
        os.replace(str(norm), str(out))

    if args.srt:
        write_srt(p.scenes, out.with_suffix(".srt"), comma=(p.style == "comma"))

    dur = ffprobe_duration(out)
    summary = {
        "ok": True, "title": p.title, "out": str(out.resolve()),
        "duration_sec": round(dur, 2), "resolution": f"{args.width}x{args.height}",
        "fps": (CLIP_FPS if _has_clip_scenes(p.scenes) else args.fps), "scenes": len(p.scenes), "voice": p.voice,
        "clip_scenes": sum(1 for sc in p.scenes if sc.clip),
        "rate_final": p.rate, "fit_rounds": fit_rounds, "fit_log": fit_log,
        "bgm": bool(p.bgm and Path(p.bgm).exists()),
        "images": sum(1 for sc in p.scenes if sc.image),
        "font": Path(font_path).name,
        "bytes": out.stat().st_size,
        "workdir": str(work) if args.keep else None,
        **ffprobe_video_info(out),
    }
    print("[5/5] 완료")
    print(json.dumps(summary, ensure_ascii=False))
    if not args.keep and not args.workdir:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
