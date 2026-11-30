// 뒤로가기(11/30, 민지) — 화면의 ←와 브라우저·휴대폰 기본 뒤로가기가 똑같이 「바로 직전에 보던 화면」으로 가게 한다(디자인 규칙 5-2)
//   학생 화면 네 곳(인터BOO·해봤노트·닮은선배·내 보관함)이 같이 쓴다. info.js가 불러오므로 index.html은 고치지 않는다.
//   common/에 둘 만한 코드지만 common은 미리 담당이라, 네 화면이 이미 함께 쓰는 info 폴더에 둔다(bell.js와 같은 이유).
//
//   1) cameFromApp(): 앞 화면이 우리 서비스의 다른 화면인가 — 그렇다면 ←는 history.back()(직전 화면, 탭·필터·대화 그대로)
//   2) 스크롤 기억: 화면을 떠날 때 주소별 스크롤 위치를 sessionStorage에 적어 두고, 뒤로가기로 돌아왔는데 브라우저가
//      화면을 처음부터 다시 그렸으면(메모리 부족 등) 데이터가 그려진 뒤 그 위치로 되돌린다.
//      브라우저가 화면을 통째로 기억해 두었다면(bfcache) 스크롤은 브라우저가 그대로 둔다.
//   3) 통째로 기억된 화면으로 돌아왔을 때: 로그아웃한 탭이면 로그인 화면으로(앞 사용자 화면이 보이지 않게),
//      아니면 "vcc:restored" 이벤트를 보내 화면이 숫자·상태만 다시 불러오게 한다.

import { currentUser } from "../../common/data.js";

// --- 1) 앞 화면이 우리 서비스 안인가 ---
// 로그인 화면에서 넘어온 것은 「앞 화면」으로 치지 않는다(로그인 화면으로 되돌아가면 안 됨).
// 새 탭으로 열려 기록이 하나뿐이면 돌아갈 곳이 없다.
export function cameFromApp() {
  if (history.length < 2 || !document.referrer) return false;
  try {
    const from = new URL(document.referrer);
    return from.origin === location.origin && from.pathname.includes("/screens/") && !from.pathname.includes("/login/");
  } catch {
    return false;
  }
}

// --- 2) 스크롤 기억 ---
const SCROLL_KEY = "vccScroll";
const MAX_KEEP = 30; // 주소 30개까지만 기억(오래된 것부터 버림)
const RESTORE_MS = 4000; // 데이터가 늦게 와도 이 시간까지는 기다린다

function readScroll() {
  try { return JSON.parse(sessionStorage.getItem(SCROLL_KEY)) || {}; } catch { return {}; }
}
function saveScroll() {
  const map = readScroll();
  delete map[location.href];
  map[location.href] = Math.round(window.scrollY);
  const keys = Object.keys(map);
  for (const k of keys.slice(0, Math.max(0, keys.length - MAX_KEEP))) delete map[k];
  try { sessionStorage.setItem(SCROLL_KEY, JSON.stringify(map)); } catch { /* 저장 못 해도 화면은 그대로 */ }
}

function isBackForward() {
  const nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
  return Boolean(nav && nav.type === "back_forward");
}

// 데이터가 그려져 화면이 충분히 길어지면 한 번 그 위치로. 사용자가 먼저 화면을 움직이면 그만둔다.
function restoreScroll() {
  const y = readScroll()[location.href];
  if (!y) return;
  const started = Date.now();
  let stopped = false;
  const stop = () => { stopped = true; };
  for (const type of ["wheel", "touchstart", "keydown", "mousedown"]) window.addEventListener(type, stop, { once: true, passive: true });
  const tick = () => {
    if (stopped) return;
    const room = document.documentElement.scrollHeight - window.innerHeight;
    if (room >= y) {
      window.scrollTo(0, y);
      // 화면 코드가 그린 직후 맨 위로 올리는 경우가 있어 한 번 더 확인
      setTimeout(() => { if (!stopped && Math.abs(window.scrollY - y) > 4) window.scrollTo(0, y); }, 150);
      return;
    }
    if (Date.now() - started < RESTORE_MS) setTimeout(tick, 100);
  };
  setTimeout(tick, 0);
}

window.addEventListener("pagehide", saveScroll);
if (isBackForward()) restoreScroll();

// --- 3) 통째로 기억된 화면으로 돌아왔을 때 ---
window.addEventListener("pageshow", (e) => {
  if (!e.persisted) return;
  if (!currentUser()) {
    location.replace("../login/");
    return;
  }
  window.dispatchEvent(new Event("vcc:restored"));
});
