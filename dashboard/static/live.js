/* Live blocks: fetch the block's HTML fragment every few seconds (2 to 5, set by the server) and swap it in.
   Paused while the tab is hidden; a failed fetch keeps the last data and marks the block as stale. A 401 means the
   sign-in ended (D-430): the page reloads, so the server shows the sign-in page. After a swap the block fires
   "cdp:live-swapped" (the 3D charts move their canvas into the new block). */
(function () {
  document.querySelectorAll("[data-live]").forEach(function (el) {
    var every = Math.max(2, Math.min(5, parseInt(el.getAttribute("data-interval"), 10) || 3)) * 1000;
    var last = el.innerHTML, stamp = document.querySelector("[data-updated]");

    function tick() {
      if (document.hidden) { return; }
      fetch(el.getAttribute("data-src") + window.location.search, { cache: "no-store", credentials: "same-origin" })
        .then(function (r) {
          if (r.status === 401) { window.location.reload(); throw new Error("signed out"); }
          if (!r.ok) { throw new Error("HTTP " + r.status); }
          if (stamp && r.headers.get("X-Rendered-At")) { stamp.textContent = r.headers.get("X-Rendered-At") + " UTC"; }
          return r.text();
        })
        .then(function (html) {
          el.removeAttribute("data-stale");
          if (html !== last) {
            el.innerHTML = html;
            last = html;
            el.dispatchEvent(new CustomEvent("cdp:live-swapped", { bubbles: true }));
          }
        })
        .catch(function () { el.setAttribute("data-stale", "true"); });
    }

    window.setInterval(tick, every);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { tick(); } });
  });

  /* Filters (D-431) apply when a choice changes; a typed number or date applies when the field is left with a new
     value (or on Enter), so a half-typed value is never sent. The Apply button works without this script. */
  document.querySelectorAll("form[data-autosubmit]").forEach(function (form) {
    function send() { if (typeof form.requestSubmit === "function") { form.requestSubmit(); } else { form.submit(); } }
    form.querySelectorAll("select").forEach(function (s) { s.addEventListener("change", send); });
    form.querySelectorAll("input[type=date], input[type=number]").forEach(function (s) {
      var before = s.value;
      s.addEventListener("focus", function () { before = s.value; });
      s.addEventListener("blur", function () { if (s.value !== before && (s.validity ? s.validity.valid : true)) { send(); } });
    });
  });
})();
