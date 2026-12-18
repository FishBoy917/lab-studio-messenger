const REVIEW_STATUS = { PENDING: "pending", APPROVED: "approved", HOLD: "hold", REVISE: "revise", UPLOADED: "uploaded" };
const REVIEW_LABEL = { pending: "미결재", approved: "승인", hold: "보류", revise: "수정", uploaded: "업로드 완료" };

function canUpload(review, fileHash) {
  if (!review || review.status !== REVIEW_STATUS.APPROVED) {
    return { ok: false, reason: "승인되지 않음" };
  }
  if (!review.reviewed_by) {
    return { ok: false, reason: "승인자 없음" };
  }
  if (!review.reviewed_at) {
    return { ok: false, reason: "승인 시각 없음" };
  }
  if (fileHash && review.file_hash && fileHash !== review.file_hash) {
    return { ok: false, reason: "승인 뒤 파일이 바뀜" };
  }
  if (review.uploaded_video_id) {
    return { ok: false, reason: "이미 업로드됨" };
  }
  return { ok: true, reason: "업로드 가능" };
}

function statusLabel(status) {
  return REVIEW_LABEL[status] || "알 수 없음";
}

function nextStatus(status, action) {
  if (action === "approve") return REVIEW_STATUS.APPROVED;
  if (action === "hold") return REVIEW_STATUS.HOLD;
  if (action === "revise") return REVIEW_STATUS.REVISE;
  return status;
}

window.Mp4ReviewGate = { REVIEW_STATUS, REVIEW_LABEL, canUpload, statusLabel, nextStatus };
