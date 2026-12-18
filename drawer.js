/* =====================================================================
   공유 드로어 컴포넌트 (drawer.js)
   
   역할:
   - P3 작업 목록 드로어와 W1 주간 시간표 드로어 공통 컴포넌트
   - 오른쪽에서 슬라이드인, Esc/배경 클릭으로 닫기
   - 다크 모드 지원
   
   주요 함수:
   - openDrawer(title, content) — 드로어 열기
   - closeDrawer() — 드로어 닫기
   
   연결 지점:
   - schedule.js: openSlotDrawer()에서 호출
   - 향후 P3: 작업 목록 드로어에서도 사용
   ===================================================================== */

let drawerOpen = false;

export function openDrawer(title, content) {
  let overlay = document.getElementById('drawer-overlay');
  
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'drawer-overlay';
    overlay.className = 'drawer-overlay';
    
    const drawer = document.createElement('div');
    drawer.id = 'drawer';
    drawer.className = 'drawer';
    
    drawer.innerHTML = `
      <div class="drawer-header">
        <h2 class="drawer-title"></h2>
        <button class="drawer-close" aria-label="닫기">×</button>
      </div>
      <div class="drawer-body"></div>
    `;
    
    overlay.appendChild(drawer);
    document.body.appendChild(overlay);
    
    // 이벤트
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) closeDrawer();
    });
    
    drawer.querySelector('.drawer-close').addEventListener('click', closeDrawer);
    
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && drawerOpen) closeDrawer();
    });
  }
  
  const drawer = overlay.querySelector('#drawer');
  drawer.querySelector('.drawer-title').textContent = title;
  drawer.querySelector('.drawer-body').innerHTML = content;
  
  overlay.classList.add('open');
  drawerOpen = true;
}

export function closeDrawer() {
  const overlay = document.getElementById('drawer-overlay');
  if (overlay) {
    overlay.classList.remove('open');
  }
  drawerOpen = false;
}
