// 헤더 우측 다크/라이트 전환 버튼 — 선택은 localStorage('ls-theme')에 남는다.
(function () {
  var KEY = "ls-theme";
  var root = document.documentElement;
  var btn = document.getElementById("theme-toggle");
  var ico = document.getElementById("theme-ico");
  var lbl = document.getElementById("theme-lbl");
  var meta = document.querySelector('meta[name="theme-color"]');
  if (!btn) return;

  function paint() {
    var dark = root.getAttribute("data-theme") === "dark";
    ico.textContent = dark ? "☀️" : "🌙";
    lbl.textContent = dark ? "라이트" : "다크";
    var label = dark ? "라이트 모드로 전환" : "다크 모드로 전환";
    btn.setAttribute("aria-label", label);
    btn.setAttribute("title", label);
    btn.setAttribute("aria-pressed", dark ? "true" : "false");
    if (meta) meta.setAttribute("content", dark ? "#0a1120" : "#0c1424");
  }
  function apply(dark, remember) {
    root.setAttribute("data-theme", dark ? "dark" : "light");
    if (remember) { try { localStorage.setItem(KEY, dark ? "dark" : "light"); } catch (e) {} }
    paint();
  }
  btn.addEventListener("click", function () {
    apply(root.getAttribute("data-theme") !== "dark", true);
  });
  // 저장된 선택이 없을 때만 시스템 다크 모드 변경을 따라간다.
  try {
    if (!localStorage.getItem(KEY) && window.matchMedia) {
      var mq = window.matchMedia("(prefers-color-scheme: dark)");
      var onChange = function (e) {
        var saved = null;
        try { saved = localStorage.getItem(KEY); } catch (err) {}
        if (!saved) apply(e.matches, false);
      };
      if (mq.addEventListener) mq.addEventListener("change", onChange);
      else if (mq.addListener) mq.addListener(onChange);
    }
  } catch (e) {}
  paint();
})();
