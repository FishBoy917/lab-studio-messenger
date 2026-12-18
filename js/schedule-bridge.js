/* =====================================================================
   schedule-bridge.js — 주간 시간표 모듈(schedule.js)을 window.scheduleModule 로 연결
   (원래 index.html 인라인 module 스크립트가 하던 역할)
   ===================================================================== */
import { initSchedule, renderSchedule, markDone, markSkipped } from '../schedule.js';
window.scheduleModule = { initSchedule, renderSchedule, markDone, markSkipped };
