# -*- coding: utf-8 -*-
"""mw_log_digest.py — worker.log 의 WARN/ERROR 만 하루·템플릿 단위로 묶어 public.worker_log_digest 에 올린다.

2026-12-30 OPT-2(2단계 최적화):
  worker.log 5,300줄/일 중 ERROR 0.5%·WARN 9% 만 남겨 하루 수십 행으로 요약한다.
  - mw_core.log() 가 WARN/ERROR 마다 record(level, message) 로 메모리에만 버퍼링한다(네트워크 0).
  - mw_ops.ops_loop 스레드가 5분마다 maybe_flush(db) 를 불러 1 SQL 로 upsert 한다.
  - 숫자·ID·hex 는 템플릿에서 마스킹해 같은 오류가 한 행(hits)으로 합쳐진다.
연결: mw_core.log → record · mw_ops.ops_loop → maybe_flush · ops_triage RPC → recent_errors
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
FLUSH_SECONDS = 300
MAX_TEMPLATES = 200   # 버퍼 템플릿 상한 — 넘으면 '(기타 다수)' 한 칸으로 합침(장기 장애 시 메모리 증가 방지)
_LEVELS = ("WARN", "ERROR")
_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_HEX_RE = re.compile(r"\b[0-9a-fA-F]{8,}\b")
_NUM_RE = re.compile(r"\d+")
_SPACE_RE = re.compile(r"\s+")

_lock = threading.Lock()
_buffer: dict = {}
_last_flush = 0.0


def template_of(message: str) -> str:
    """로그 메시지 → 템플릿(시각·UUID·hex·숫자 마스킹 · 공백 정리 · 160자)."""
    text = _TS_RE.sub("<ts>", str(message or ""))
    text = _UUID_RE.sub("<id>", text)
    text = _HEX_RE.sub("<hex>", text)
    text = _NUM_RE.sub("#", text)
    text = _SPACE_RE.sub(" ", text).strip()
    return text[:160] or "(empty)"


def record(level: str, message: str) -> None:
    """WARN/ERROR 한 줄을 버퍼에 쌓는다(INFO·DEBUG 는 무시)."""
    lv = str(level or "").upper()
    if lv not in _LEVELS:
        return
    now = datetime.now(KST).isoformat()
    day = now[:10]
    tpl = template_of(message)
    key = (day, lv, tpl)
    with _lock:
        row = _buffer.get(key)
        if row is None:
            if len(_buffer) >= MAX_TEMPLATES:
                key = (day, lv, "(기타 다수)")
                row = _buffer.get(key)
            if row is None:
                row = _buffer[key] = {"hits": 0, "first_at": now, "last_at": now, "sample": str(message or "")[:300]}
        row["hits"] += 1
        row["last_at"] = now
        if key[2] != "(기타 다수)":
            row["sample"] = str(message or "")[:300]


def pending() -> int:
    with _lock:
        return len(_buffer)


def _lit(value) -> str:
    if value is None:
        return "null"
    return "'" + str(value).replace("'", "''") + "'"


def flush(db, force: bool = False) -> int:
    """버퍼를 1 SQL 로 public.worker_log_digest 에 upsert 한다. 반환: 올린 행 수(실패·대기 0)."""
    global _last_flush
    now = time.time()
    if not force and now - _last_flush < FLUSH_SECONDS:
        return 0
    with _lock:
        if not _buffer:
            _last_flush = now
            return 0
        rows = []
        for (day, lv, tpl), v in _buffer.items():
            rows.append({"day": day, "level": lv, "template": tpl, "hits": int(v["hits"]),
                         "first_at": v["first_at"], "last_at": v["last_at"], "sample": v["sample"]})
        _buffer.clear()
    payload = json.dumps(rows, ensure_ascii=False)
    sql = (
        "insert into public.worker_log_digest (day, level, template, hits, first_at, last_at, sample, updated_at)\n"
        "select x.day, x.level, x.template, x.hits, x.first_at, x.last_at, x.sample, now()\n"
        "from jsonb_to_recordset(" + _lit(payload) + "::jsonb) as x("
        "day date, level text, template text, hits int, first_at timestamptz, last_at timestamptz, sample text)\n"
        "on conflict (day, level, template) do update set\n"
        "  hits = public.worker_log_digest.hits + excluded.hits,\n"
        "  last_at = greatest(public.worker_log_digest.last_at, excluded.last_at),\n"
        "  sample = excluded.sample, updated_at = now()"
    )
    try:
        db.q(sql)
        _last_flush = now
        return len(rows)
    except Exception:  # noqa: BLE001 — 다이제스트 실패는 로그를 막지 않는다(5분 뒤 다시 시도 — 15초마다 재시도하지 않는다)
        _last_flush = now   # 실패해도 시도 시각을 기록해 재시도 간격을 5분으로 유지한다
        with _lock:
            for r in rows:
                key = (r["day"], r["level"], r["template"])
                cur = _buffer.get(key)
                if cur is None:
                    _buffer[key] = {"hits": r["hits"], "first_at": r["first_at"],
                                    "last_at": r["last_at"], "sample": r["sample"]}
                else:
                    cur["hits"] += r["hits"]
                    cur["last_at"] = max(str(cur["last_at"]), str(r["last_at"]))
        return 0


def maybe_flush(db) -> int:
    """FLUSH_SECONDS 마다 한 번만 올린다(mw_ops.ops_loop 가 15초마다 호출)."""
    return flush(db, force=False)
