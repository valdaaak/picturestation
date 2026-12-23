// Picturestation project site: install tabs and copy buttons. Without JavaScript all panels show.
(function () {
  document.documentElement.classList.remove("no-js");
  var root = document.documentElement;
  var words = [root.getAttribute("data-copy") || "Copy", root.getAttribute("data-copied") || "Copied"];

  // the language menu: a picked language is remembered, so / no longer follows the browser's language
  var langs = document.querySelector(".langs");
  if (langs) {
    langs.querySelectorAll("a[hreflang]").forEach(function (a) {
      a.addEventListener("click", function () {
        try { localStorage.setItem("ps-lang", a.getAttribute("href").replace(/\//g, "") || "en"); } catch (e) {}
      });
    });
    document.addEventListener("click", function (e) { if (!langs.contains(e.target)) langs.open = false; });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && langs.open) { langs.open = false; langs.querySelector("summary").focus(); }
    });
  }

  var tabs = Array.prototype.slice.call(document.querySelectorAll('.tabs [role="tab"]'));
  function select(tab, focus) {
    tabs.forEach(function (t) {
      var on = t === tab;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    });
    if (focus) tab.focus();
  }
  tabs.forEach(function (t, i) {
    t.addEventListener("click", function () { select(t); });
    t.addEventListener("keydown", function (e) {
      var n = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      if (n) { e.preventDefault(); select(tabs[(i + n + tabs.length) % tabs.length], true); }
    });
  });

  document.querySelectorAll(".code").forEach(function (box) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "copy";
    btn.textContent = words[0];
    btn.addEventListener("click", function () {
      var text = box.querySelector("pre").innerText.replace(/\n$/, "");
      navigator.clipboard.writeText(text).then(function () {
        btn.textContent = words[1];
        btn.classList.add("done");
        setTimeout(function () { btn.textContent = words[0]; btn.classList.remove("done"); }, 1800);
      });
    });
    box.appendChild(btn);
  });
})();
