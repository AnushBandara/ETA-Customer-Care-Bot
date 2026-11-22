/* Light or dark. Follows the computer unless the person picks one with the button in the
   header; the choice stays in this browser only. Loaded in <head> so the page never flashes
   the wrong colours. No inline script, so the CSP (script-src 'self') needs no exception. */
(function () {
  var KEY = "eta-theme";
  var root = document.documentElement;

  function saved() {
    try { return localStorage.getItem(KEY); } catch (e) { return null; }
  }
  var choice = saved();
  if (choice === "light" || choice === "dark") root.setAttribute("data-theme", choice);

  function showing() {
    return root.getAttribute("data-theme") ||
      (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  }

  // The account menu is a <details>: a click anywhere else closes it.
  document.addEventListener("click", function (event) {
    document.querySelectorAll("details.menu[open]").forEach(function (menu) {
      if (!menu.contains(event.target)) menu.removeAttribute("open");
    });
  });

  // Phones: the menu button slides the sidebar in; the shade, Escape, or a link closes it.
  function setNav(open) {
    var opener = document.getElementById("nav-open");
    var scrim = document.getElementById("nav-scrim");
    if (!opener || !scrim) return;
    document.body.classList.toggle("nav-open", open);
    opener.setAttribute("aria-expanded", open ? "true" : "false");
    scrim.hidden = !open;
  }
  document.addEventListener("click", function (event) {
    if (event.target.closest("#nav-open")) setNav(!document.body.classList.contains("nav-open"));
    else if (event.target.closest("#nav-scrim, .sidebar nav a")) setNav(false);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && document.body.classList.contains("nav-open")) {
      setNav(false);
      document.getElementById("nav-open").focus();
    }
  });

  // A select marked data-autosubmit sends its form when changed; the button stays for
  // keyboards and for browsers without script.
  document.addEventListener("change", function (event) {
    if (event.target.matches("select[data-autosubmit]")) event.target.form.requestSubmit();
  });

  document.addEventListener("DOMContentLoaded", function () {
    var button = document.getElementById("theme-toggle");
    if (!button) return;
    function sync() {
      var dark = showing() === "dark";
      button.setAttribute("aria-pressed", dark ? "true" : "false");
      button.setAttribute("title", dark ? "Switch to the light theme" : "Switch to the dark theme");
    }
    button.addEventListener("click", function () {
      var next = showing() === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem(KEY, next); } catch (e) { /* private mode: works until reload */ }
      sync();
    });
    sync();
  });
})();
