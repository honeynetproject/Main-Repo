/* Light, Dark or System. Loaded in the head before the stylesheet so the page never flashes the wrong theme.
   The choice lives in localStorage under "cdp-theme" ("light" or "dark"; absent means System). */
(function () {
  var KEY = "cdp-theme", root = document.documentElement;

  function read() {
    try {
      var v = window.localStorage.getItem(KEY);
      return v === "light" || v === "dark" ? v : "system";
    } catch (e) { return "system"; }
  }

  function apply(v) { root.setAttribute("data-theme", v); }

  function mark(v) {
    document.querySelectorAll("[data-theme-choice]").forEach(function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-theme-choice") === v ? "true" : "false");
    });
  }

  apply(read());
  document.addEventListener("DOMContentLoaded", function () {
    mark(read());
    document.querySelectorAll("[data-theme-choice]").forEach(function (b) {
      b.addEventListener("click", function () {
        var v = b.getAttribute("data-theme-choice");
        try {
          if (v === "system") { window.localStorage.removeItem(KEY); } else { window.localStorage.setItem(KEY, v); }
        } catch (e) { /* storage blocked: the choice applies to this page only */ }
        apply(v);
        mark(v);
      });
    });
    window.addEventListener("storage", function (e) {   // another tab changed it
      if (e.key === KEY) { var v = read(); apply(v); mark(v); }
    });
  });
})();
