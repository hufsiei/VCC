// 홈 화면 앱(PWA, 작업 57): 서비스워커 등록만 한다. 캐시 규칙은 screens/sw.js.
// 등록에 실패해도(지원 안 하는 브라우저·http 주소) 화면은 그대로 쓴다.
if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register(new URL("./sw.js", import.meta.url)).catch((err) => console.warn("서비스워커 등록 실패", err));
  });
}
