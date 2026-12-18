// Lab Studio — MP4 검수 로직 (순수 함수)
// 2026-12-18 — P2 MP4 검수 화면용. DOM 조작 없이 상태 판정만 한다.

// 검수 상태 정의
const REVIEW_STATUS = {
  PENDING: "pending",     // 미결재
  APPROVED: "approved",   // 승인
  HOLD: "hold",           // 보류
  REVISE: "revise",       // 수정
  UPLOADED: "uploaded"    // 업로드 완료
};

// 상태별 표시 라벨
const REVIEW_LABEL = {
  pending: "미결재",
  approved: "승인",
  hold: "보류",
  revise: "수정",
  uploaded: "업로드 완료"
};

/**
 * MP4 영상 업로드 가능 여부를 판정한다.
 * @param {object} review - Supabase video_reviews 테이블에서 읽은 행.
 * @param {string | null} fileHash - 현재 업로드하려는 파일의 SHA256 해시.
 * @returns {{ok: boolean, reason: string}} 업로드 가능 여부와 사유.
 */
function canUpload(review, fileHash) {
  // 1. 승인 상태가 아니면 업로드 불가
  if (!review || review.status !== REVIEW_STATUS.APPROVED) {
    return { ok: false, reason: "승인되지 않음" };
  }
  // 2. 승인자·시각 정보가 없으면 불가
  if (!review.reviewed_by) {
    return { ok: false, reason: "승인자 없음" };
  }
  if (!review.reviewed_at) {
    return { ok: false, reason: "승인 시각 없음" };
  }
  // 3. 승인 뒤 파일이 바뀌었으면 불가 (해시가 없거나, 둘 중 하나라도 없으면 검증 생략)
  if (!review.file_hash || !fileHash || fileHash !== review.file_hash) {
    return { ok: false, reason: "승인 뒤 파일이 바뀜" };
  }
  // 4. 이미 업로드된 영상이면 불가
  if (review.uploaded_video_id) {
    return { ok: false, reason: "이미 업로드됨" };
  }
  // 모든 검증 통과
  return { ok: true, reason: "업로드 가능" };
}

/**
 * 상태 코드를 사람이 읽기 좋은 라벨로 변환한다.
 * @param {string} status - REVIEW_STATUS 값.
 * @returns {string} 상태 라벨.
 */
function statusLabel(status) {
  return REVIEW_LABEL[status] || "알 수 없음";
}

/**
 * 특정 액션에 따른 다음 상태를 계산한다.
 * @param {string} status - 현재 상태.
 * @param {string} action - 사용자 액션 ('approve', 'hold', 'revise').
 * @returns {string} 다음 상태.
 */
function nextStatus(status, action) {
  if (action === "approve") return REVIEW_STATUS.APPROVED;
  if (action === "hold") return REVIEW_STATUS.HOLD;
  if (action === "revise") return REVIEW_STATUS.REVISE;
  // 그 외 액션이나 알 수 없는 액션은 현재 상태 유지
  return status;
}

// 전역으로 노출 (app.js 등에서 참조)
window.Mp4ReviewGate = {
  REVIEW_STATUS,
  REVIEW_LABEL,
  canUpload,
  statusLabel,
  nextStatus
};
