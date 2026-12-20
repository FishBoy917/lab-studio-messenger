/* =====================================================================
   text-utils.js — 기계어/해시를 쉬운 말로 정리하는 도구
   역할: 직원 말풍선(cleanBotText) · 지시 제목(easyTitle) 정리
   연결: office.js(말풍선) · chat.js(지시 제목) · tabs.js(KPI 목록)
   ===================================================================== */

// 내부 도우미: AI 모델 이름이 든 괄호 제거 (최대 3회 반복)
function stripModelParens(s) {
  if (!s) return s;
  for (let i = 0; i < 3; i++) {
    s = s.replace(/\s*\([^()]*\)/g, m => 
      /gemini|opencode|groq|aider|프리랜서/i.test(m) ? "" : m);
  }
  return s;
}

// 직원 말풍선용 텍스트 정리
export function cleanBotText(text) {
  if (!text) return text;
  let s = String(text);
  s = stripModelParens(s);
  // 해시 패턴 제거
  s = s.replace(/#\s*[0-9a-f]{6,10}\b/gi, ' ')
       .replace(/커밋\s*[0-9a-f]{6,10}\b/gi, ' ')
       .replace(/\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,8}\b/gi, ' ');
  // 기호 정리
  s = s.replace(/\s+/g, ' ').replace(/^[\s—–·-]+|[\s—–·-]+$/g, '').replace(/\s*[—–]\s*(?=\(|$)/g, ' ').trim();
  return s || text; // 모두 지워졌으면 원본 반환
}

// 지시 제목용 텍스트 정리
export function easyTitle(title) {
  if (!title) return title;
  let s = String(title);
  
  // [태그] 처리
  const tagMap = {
    '코드검수': '코드 검수',
    '긴급개발': '긴급 개발', 
    '영상제작': '영상 제작',
    '긴급영상제작': '긴급 영상 제작',
    '쇼핑쇼츠': '상품 쇼츠',
    '소싱보완': '소싱 보완'
  };
  s = s.replace(/^\[([^\]]+)\]\s*/, (_, tag) => {
    const easy = tagMap[tag] || tag;
    return easy + ' · ';
  });

  s = stripModelParens(s)
     .replace(/\(커밋\s+[0-9a-f]{6,10}\)/gi, '')
     .replace(/#\s*[0-9a-f]{6,10}\b/gi, ' ')
     .replace(/\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,8}\b/gi, ' ')
     .replace(/\s*재작업\s*/g, ' ');

  // 기호 정리
  s = s.replace(/[·—]+\s*/g, ' · ').replace(/\s+/g, ' ').replace(/(\s*·\s*)+/g, ' · ').trim();
  return s || title; // 모두 지워졌으면 원본 반환
}
