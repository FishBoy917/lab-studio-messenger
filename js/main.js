/* =====================================================================
   main.js — 통합 관제실 엔트리포인트 (index.html이 이 파일 하나만 부른다)
   역할: 각 기능 모듈을 불러 리스너를 등록시키고, 주간 시간표 모듈 연결 + 1분 갱신 타이머를 건다.
   ===================================================================== */
import './core.js?v=40';
import './data.js?v=40';
import './office.js?v=40';
import './chat.js?v=40';
import './gems.js?v=40';
import './tabs.js?v=40';
import './dev.js?v=40';
import './traffic.js?v=40';
import './iot.js?v=40';
import './iot-controls.js?v=40';
import './iot-board.js?v=40';
import './schedule-bridge.js?v=40';
import { renderOffice } from './office.js';
import { $, state, minutesSince, shortWhen } from './core.js';
import './auth.js';

// 1분마다 '몇 분 전' 표시만 갱신한다(데이터 요청 없음).
setInterval(() => {
  if (state.session && !$("app").classList.contains("hidden")) {
    renderOffice();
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

