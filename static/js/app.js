/* SmartBike AI front-end helpers. Progressive enhancement: pages work without JS. */
(function () {
  "use strict";

  // ---- Theme toggle (the initial theme is set inline in <head> to avoid a flash) ----
  function storedTheme() {
    try { return localStorage.getItem("sb-theme"); } catch (e) { return null; }
  }
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-bs-theme", theme);
    document.querySelectorAll("[data-sb-theme-toggle]").forEach(function (btn) {
      btn.setAttribute("aria-label", theme === "dark" ? "Switch to light mode" : "Switch to dark mode");
      btn.setAttribute("title", btn.getAttribute("aria-label"));
    });
  }
  applyTheme(document.documentElement.getAttribute("data-bs-theme") || "light");

  document.addEventListener("click", function (event) {
    var btn = event.target.closest("[data-sb-theme-toggle]");
    if (!btn) return;
    var next = document.documentElement.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem("sb-theme", next); } catch (e) { /* private mode: theme just isn't remembered */ }
  });

  // Follow the OS setting while the visitor hasn't picked a theme.
  var media = window.matchMedia("(prefers-color-scheme: dark)");
  media.addEventListener("change", function (e) {
    if (!storedTheme()) applyTheme(e.matches ? "dark" : "light");
  });

  // ---- Show / hide password -------------------------------------------------
  document.querySelectorAll('input[type="password"]').forEach(function (input) {
    var wrapper = document.createElement("div");
    wrapper.className = "sb-password";
    input.parentNode.insertBefore(wrapper, input);
    wrapper.appendChild(input);

    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "sb-password-toggle";
    btn.setAttribute("aria-label", "Show password");
    btn.setAttribute("aria-pressed", "false");
    btn.innerHTML = '<i class="bi bi-eye" aria-hidden="true"></i>';
    wrapper.appendChild(btn);

    btn.addEventListener("click", function () {
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
      btn.setAttribute("aria-pressed", String(show));
      btn.innerHTML = '<i class="bi ' + (show ? "bi-eye-slash" : "bi-eye") + '" aria-hidden="true"></i>';
      input.focus();
    });
  });

  // ---- Prevent double submits ----------------------------------------------------
  document.querySelectorAll("form[data-sb-submit-once]").forEach(function (form) {
    form.addEventListener("submit", function () {
      var submit = form.querySelector('[type="submit"]');
      if (submit) {
        submit.disabled = true;
        submit.insertAdjacentHTML("afterbegin", '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>');
      }
    });
  });
})();
