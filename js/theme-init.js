// 첫 페인트 전에 테마를 정해 흰 화면이 번쩍이지 않게 한다.
(function () {
  var KEY = "ls-theme", saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  var dark = saved ? saved === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
  var m = document.querySelector('meta[name="theme-color"]');
  if (m) m.setAttribute("content", dark ? "#0a1120" : "#0c1424");
})();
