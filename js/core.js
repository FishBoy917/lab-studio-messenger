/* =====================================================================
   core.js — Supabase 클라이언트 · 공통 상태 · 공통 유틸
   연결: index.html → js/main.js → 모든 모듈이 여기를 import 한다.
   ===================================================================== */
import { createClient } from "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm";

// 매직링크를 눌러 돌아왔을 때의 결과는 supabase 클라이언트가 주소에서 지워 버리므로 먼저 담아 둔다.
export const initialHash = window.location.hash;

const SUPABASE_URL = "https://odqxvjmllpmpbqgrdeyv.supabase.co";
const SUPABASE_KEY = "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk";

export const supabase = createClient(SUPABASE_URL, SUPABASE_KEY, {
  auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true }
});

export { cleanBotText, easyTitle } from './text-utils.js';
export const $ = (id) => document.getElementById(id);
export const statusLabels = {
  pending: "대기", in_progress: "진행 중", completed: "완료",
  on_hold: "보류", rejected: "반려"
};

// 직원 자리 — DB(agents)에 없는 경우에도 자리는 보이게 한다.
export const AGENT_META = {
  ruda: { name: "루다", role: "비서실장", color: "#2b5bd7" },
  rogi: { name: "로기", role: "전산팀 · 스크립트/DB", color: "#0f766e" },
  cody: { name: "코디&프리랜서", role: "전산팀 · 프론트/대형파일 (임시 프리랜서)", color: "#0369a1" },
  moa: { name: "모아", role: "채널관리 · 소싱", color: "#7c3aed" },
  tori: { name: "토리", role: "인프라 · IoT 대리", color: "#c2410c" },
  mark: { name: "마크", role: "영상 검수 · Gemini", color: "#0e7490" },
  grok: { name: "그록", role: "보조 · 해외 트렌드", color: "#334155" }
};

export const state = {
  session: null,
  tasks: [],
  messages: [],
  deliveries: [],
  office: [],
  dayStats: null,
  iot: null,
  carry: 0,             // 오늘 이전에 등록돼 아직 대기·진행인 업무 수(전광판 보조 표기용)
  traffic: null,
  trafficList: [],
  trafficSelected: null,
  counts: null,           // 제휴 등록 상품 수 · SNS 자동 게시 기록 (get_channel_counts)
  iotCommands: [],        // 최근 원격 제어 8건
  seasonals: null,        // 계절 가전 자동화 스위치 4종 (iot_seasonal_switches)
  seasonBusy: false,
  iotSendBusy: false,
  iotVolume: 45,          // 빅스비 볼륨 슬라이더 값
  activeId: null,       // null = 전체 채널
  agentFilter: null,    // 사무실 카드 클릭 필터 (agent_key)
  channel: null,
  seq: 0,
  refreshTimer: null,
  tab: "traffic",          // 2026-12-26 TOP4 — 사무실 탭 숨김 · 기본 첫 화면은 트래픽 탭
  dev: { items: [], loaded: false, updated: null, error: null, status: "all", scope: "all" }
};

/* ---------- 공통 유틸 ---------- */
// 오늘(KST) 0시를 UTC ISO 문자열로 — 서버 get_day_stats 와 같은 하루 경계(자정~현재)를 쓴다.
export function kstDayStartIso() {
  const kst = new Date(Date.now() + 9 * 3600 * 1000);
  const start = new Date(Date.UTC(kst.getUTCFullYear(), kst.getUTCMonth(), kst.getUTCDate()) - 9 * 3600 * 1000);
  return start.toISOString();
}

export function onEl(id, event, handler) {
  const el = $(id);
  if (el) el.addEventListener(event, handler);
  return el;
}

export function minutesSince(iso) {
  if (!iso) return Infinity;
  return (Date.now() - new Date(iso).getTime()) / 60000;
}

export function shortWhen(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const time = d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
  if (sameDay) return `오늘 ${time}`;
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return `어제 ${time}`;
  return d.toLocaleDateString("ko-KR", { month: "numeric", day: "numeric" }) + " " + time;
}

export function summarize(text, max = 52) {
  const s = String(text || "").replace(/\s+/g, " ").trim();
  if (!s) return "";
  if (s.length <= max) return s;
  const cut = s.slice(0, max);
  const at = Math.max(cut.lastIndexOf(" "), cut.lastIndexOf("."), cut.lastIndexOf(","), cut.lastIndexOf("·"));
  const base = at > max * 0.6 ? cut.slice(0, at) : cut;
  return base.replace(/[.,·]+$/, "") + "…";
}

export function normName(v) {
  return String(v || "").replace(/\s+/g, "").toLowerCase();
}

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
