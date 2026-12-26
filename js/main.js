/* =====================================================================
   main.js — 통합 관제실 엔트리포인트 (index.html이 이 파일 하나만 부른다)
   역할: 각 기능 모듈을 불러 리스너를 등록시키고, 주간 시간표 모듈 연결 + 1분 갱신 타이머를 건다.
   ===================================================================== */
import './core.js';
import { initLiveBadge, refreshSystemMode } from './data.js?v=68';
import './office.js?v=1';
import './chat.js?v=1';
import './gems.js?v=1';
import './tabs.js?v=21';
import './dev.js?v=2';
import './traffic.js?v=4';
import './iot.js?v=4';
import './iot-controls.js?v=4';
import './iot-board.js?v=4';
import './schedule-bridge.js?v=16';
import { renderOffice } from './office.js?v=1';
import { $, state, minutesSince, shortWhen } from './core.js';
import './auth.js?v=4';
import './notify.js?v=3';

// 최상단 3상태 배지(운영 중 · 개발 중 · 연결 끊김) 클릭/툴팁 리스너
initLiveBadge();

// 1분마다 '몇 분 전' 표시만 갱신한다(데이터 요청 없음).
// 단, 최상단 배지의 현재 모드·하트비트는 1행 조회(가벼운 확인)로 갱신한다.
setInterval(() => {
  if (document.hidden) return;    // 2026-12-25 Egress: 백그라운드 탭은 1분 확인도 건너뛴다
  if (state.session && !$("app").classList.contains("hidden")) {
    renderOffice();
    refreshSystemMode();
    if (state.tab === "iot") {
      // '몇 분 전'만 다시 계산해 상단 메타를 갱신한다(데이터 요청 없음).
      const mins = minutesSince(state.iot?.payload?.captured_at);
      if (Number.isFinite(mins)) {
        const updated = shortWhen(state.iot?.payload?.captured_at).replace("오늘 ", "");
        $("iot-headmeta").textContent = `${updated} 갱신 · ${mins < 1 ? "방금" : `${Math.round(mins)}분 전`} · VM 3분 주기`;
      }
    }
  }
}, 60000);
