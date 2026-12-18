/* 예전 경로 호환용 — 2026-12-18 W1: 구현은 js/week.js 로 옮겼다.
   (브라우저 캐시에 옛 js/schedule-bridge.js 가 남아 있던 최대 10분 동안에도 깨지지 않도록 남긴 한 줄 위임) */
export { initSchedule, renderSchedule, markDone, markSkipped } from './js/week.js';
