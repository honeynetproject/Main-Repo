/* Live blocks: fetch the block's HTML fragment every few seconds (2 to 5, set by the server) and swap it in.
   Paused while the tab is hidden; a failed fetch keeps the last data and marks the block as stale. */
(function () {
  document.querySelectorAll("[data-live]").forEach(function (el) {
    var every = Math.max(2, Math.min(5, parseInt(el.getAttribute("data-interval"), 10) || 3)) * 1000;
    var last = el.innerHTML, stamp = document.querySelector("[data-updated]");

    function tick() {
      if (document.hidden) { return; }
      fetch(el.getAttribute("data-src") + window.location.search, { cache: "no-store", credentials: "same-origin" })
        .then(function (r) {
          if (!r.ok) { throw new Error("HTTP " + r.status); }
          if (stamp && r.headers.get("X-Rendered-At")) { stamp.textContent = r.headers.get("X-Rendered-At") + " UTC"; }
          return r.text();
        })
        .then(function (html) {
          el.removeAttribute("data-stale");
          if (html !== last) { el.innerHTML = html; last = html; }
        })
        .catch(function () { el.setAttribute("data-stale", "true"); });
    }

    window.setInterval(tick, every);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { tick(); } });
  });

  document.querySelectorAll("form[data-autosubmit] select").forEach(function (s) {
    s.addEventListener("change", function () { s.form.submit(); });
  });
})();
