/*
 * Theme switcher.
 *
 * Loaded synchronously in <head> (no `defer`) on purpose:
 * the data-theme attribute must be set before the first paint, otherwise a visitor with a saved theme sees a flash of the default one.
 *
 * Resolution order: saved choice (localStorage) -> OS preference (prefers-color-scheme) -> midnight.
 * localStorage can throw (private mode, blocked storage), so every access is wrapped; the picker still works for the current page view without it.
 * The theme names must match the [data-theme="..."] blocks in css/themes.css and the <option> values in base.html.
 */
(function () {
  "use strict";

  var THEMES = ["midnight", "console", "neon"];
  var STORAGE_KEY = "theme";

  function readSaved() {
    try {
      var saved = localStorage.getItem(STORAGE_KEY);
      return THEMES.indexOf(saved) !== -1 ? saved : null;
    } catch (e) {
      return null;
    }
  }

  function saveChoice(theme) {
    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch (e) {
      /* Storage unavailable: the choice just won't persist. */
    }
  }

  function osPreference() {
    var wantsLight =
      window.matchMedia &&
      window.matchMedia("(prefers-color-scheme: light)").matches;
    return wantsLight ? "console" : "midnight";
  }

  function apply(theme) {
    document.documentElement.setAttribute("data-theme", theme);
  }

  var current = readSaved() || osPreference();
  apply(current);

  document.addEventListener("DOMContentLoaded", function () {
    var picker = document.getElementById("theme-picker");
    if (!picker) {
      return;
    }
    picker.value = current;
    picker.addEventListener("change", function () {
      if (THEMES.indexOf(picker.value) === -1) {
        return;
      }
      current = picker.value;
      apply(current);
      saveChoice(current);
    });
  });
})();
