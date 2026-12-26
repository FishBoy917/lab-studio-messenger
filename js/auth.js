/* =====================================================================
   auth.js — 로그인 · 매직링크 · 로그아웃 · 세션 상태 반영
   연결: core.js(supabase) · data.js(subscribe/refreshAll) · tabs.js(setTab) · iot-controls.js(loadIotCommands)
   ===================================================================== */
import { $, state, supabase, initialHash } from './core.js';
import { setLive, subscribe, refreshAll } from './data.js?v=68';
import { setTab } from './tabs.js?v=21';
import { loadIotCommands } from './iot-controls.js?v=4';
import { startNotify, stopNotify } from './notify.js?v=3';

/* ---------- 로그인 ---------- */
const EMAIL_COOLDOWN_SEC = 60;
let cooldownTimer = null;

function showLoginError(msg = "") { $("login-error").textContent = msg; }
function showLoginNotice(msg = "") { $("login-notice").textContent = msg; }

// Supabase 응답을 대표님이 바로 알아볼 수 있는 말로 바꾼다.
function describeAuthError(error) {
  const raw = String(error?.message ?? "").trim();
  const low = raw.toLowerCase();
  const code = String(error?.code || error?.error_code || "");
  const wait = raw.match(/after (\d+) seconds?/i);

  if (code === "over_email_send_rate_limit" || low.includes("email rate limit exceeded")) {
    return "메일 발송 한도를 넘었어요. 무료 기본 메일은 한 시간에 2통까지만 보낼 수 있습니다. " +
      "이미 받은 ‘Your sign-in link’ 메일의 링크를 누르면 바로 로그인되고, 새 링크가 필요하면 1시간 뒤에 다시 보내 주세요. 비밀번호로 로그인해도 됩니다.";
  }
  if (low.includes("for security purposes")) {
    return `방금 한 번 보냈습니다. ${wait ? wait[1] + "초" : "잠시"} 뒤에 다시 눌러 주세요.`;
  }
  if (low.includes("invalid login credentials") || code === "invalid_credentials") {
    return "이메일이나 비밀번호가 맞지 않습니다. 비밀번호 없이 ‘매직링크 보내기’로도 로그인할 수 있습니다.";
  }
  if (low.includes("not allowed") || code === "user_not_found" || low.includes("user not found")) {
    return "등록되지 않은 대표 이메일입니다. 주소를 정확히 입력해 주세요.";
  }
  if (low.includes("failed to fetch") || low.includes("networkerror")) {
    return "서버에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.";
  }
  return raw ? `로그인에 실패했습니다: ${raw}` : "로그인에 실패했습니다. 잠시 뒤 다시 시도해 주세요.";
}

function startCooldown() {
  const btn = $("magic");
  let left = EMAIL_COOLDOWN_SEC;
  btn.disabled = true;
  btn.textContent = `매직링크 보내기 (${left}초)`;
  clearInterval(cooldownTimer);
  cooldownTimer = setInterval(() => {
    left -= 1;
    if (left <= 0) {
      clearInterval(cooldownTimer);
      btn.disabled = false;
      btn.textContent = "매직링크 보내기";
      return;
    }
    btn.textContent = `매직링크 보내기 (${left}초)`;
  }, 1000);
}

// 매직링크를 열었지만 만료·사용됨·취소로 끝난 경우를 알려 준다.
function showLinkResult() {
  if (!initialHash || initialHash.length < 2) return;
  const p = new URLSearchParams(initialHash.replace(/^#/, ""));
  const code = p.get("error_code");
  if (!code) return;
  showLoginError(code === "otp_expired"
    ? "매직링크가 만료되었거나 이미 사용된 링크입니다. ‘매직링크 보내기’로 새 링크를 받아 주세요."
    : describeAuthError({ message: p.get("error_description") || code, code }));
  history.replaceState(null, "", window.location.pathname + window.location.search);
}

function setSignedIn(session) {
  state.session = session;
  const on = Boolean(session);
  $("login").classList.toggle("hidden", on);
  $("app").classList.toggle("hidden", !on);
  if (!on) {
    if (state.channel) { supabase.removeChannel(state.channel); state.channel = null; }
    stopNotify();
    window.pipelineProgress?.stop?.();
    setLive("off", "로그아웃");
    return;
  }
  $("account").textContent = session.user.email;
  if (!state.channel) subscribe();
  if (window.IotSpeakerLocal) window.IotSpeakerLocal.init({ supabase });
  // 탭 밖의 해시(옛 #affiliate·#office 링크 등)는 기본 탭(트래픽)으로 열고 주소도 바꾼다(2026-12-26 TOP4 — 사무실 탭 숨김).
  setTab(initialHash.replace(/^#/, "") || "traffic");
  refreshAll();
  loadIotCommands();
  startNotify();
}

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  showLoginError(""); showLoginNotice("");
  const email = $("email").value.trim();
  const password = $("password").value;
  if (!password) { showLoginError("비밀번호를 입력하거나 ‘매직링크 보내기’를 눌러 주세요."); return; }
  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) showLoginError(describeAuthError(error));
});

$("magic").addEventListener("click", async () => {
  showLoginError(""); showLoginNotice("");
  const email = $("email").value.trim();
  if (!email) { showLoginError("대표 이메일을 입력해 주세요."); return; }
  if ($("magic").disabled) return;
  $("magic").disabled = true;
  const { error } = await supabase.auth.signInWithOtp({
    email,
    options: { shouldCreateUser: false, emailRedirectTo: window.location.origin + window.location.pathname }
  });
  if (error) {
    $("magic").disabled = false;
    const wait = describeAuthError(error);
    showLoginError(wait);
    if (/^방금 한 번 보냈습니다/.test(wait)) startCooldown();
    return;
  }
  startCooldown();
  showLoginNotice(`${email} 으로 매직링크를 보냈습니다. 메일함(스팸함 포함)에서 ‘Sign in’ 링크를 눌러 주세요. 링크는 1시간 뒤 만료됩니다.`);
});

$("logout").addEventListener("click", async () => {
  await supabase.auth.signOut();
});


supabase.auth.onAuthStateChange((_event, session) => {
  setTimeout(() => setSignedIn(session), 0);
});

const { data: sessionData } = await supabase.auth.getSession();
setSignedIn(sessionData?.session ?? null);
if (!sessionData?.session) showLinkResult();
