/*
 * Theme switcher.
 *
 * Loaded synchronously in <head> (no `defer`) on purpose:
 * the data-theme attribute must be set before the first paint, otherwise a visitor with a saved theme sees a flash of the default one.
 *
 * Two kinds of themes:
 *   - public:  listed in the picker for everyone (markup in base.html).
 *   - secret:  hidden until unlocked (see SECRET_THEMES).
 *              Unlocking is remembered per browser in localStorage, adds the theme to the picker, and is triggered from js/konami.js via window.AppTheme.unlock().
 * Reverting from a secret theme is just picking another one in the picker;
 * the secret theme stays listed once unlocked.
 *
 * Resolution order on page load: saved choice (if still allowed) -> OS preference (prefers-color-scheme) -> midnight.
 * localStorage can throw (private mode, blocked storage), so every access is wrapped;
 * the picker still works for the current page view without it.
 * Theme names must match the [data-theme="..."] blocks in css/themes.css.
 */
(function () {
  "use strict";

  var PUBLIC_THEMES = ["midnight", "console"];
  var SECRET_THEMES = { neon: "Neon" }; /* name -> label shown in the picker */
  var THEME_KEY = "theme";
  var UNLOCK_KEY = "unlockedThemes"; /* JSON array of secret theme names */

  function readStorage(key) {
    try {
      return localStorage.getItem(key);
    } catch (e) {
      return null;
    }
  }

  function writeStorage(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (e) {
      /* Storage unavailable: the choice just won't persist. */
    }
  }

  function unlockedThemes() {
    try {
      var list = JSON.parse(readStorage(UNLOCK_KEY) || "[]");
      return Array.isArray(list)
        ? list.filter(function (name) {
            return name in SECRET_THEMES;
          })
        : [];
    } catch (e) {
      return [];
    }
  }

  function isAllowed(theme) {
    return (
      PUBLIC_THEMES.indexOf(theme) !== -1 ||
      unlockedThemes().indexOf(theme) !== -1
    );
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

  function picker() {
    return document.getElementById("theme-picker");
  }

  function ensureOption(theme) {
    var select = picker();
    if (!select || select.querySelector('option[value="' + theme + '"]')) {
      return;
    }
    var option = document.createElement("option");
    option.value = theme;
    option.textContent = SECRET_THEMES[theme];
    select.appendChild(option);
  }

  var saved = readStorage(THEME_KEY);
  var current = saved && isAllowed(saved) ? saved : osPreference();
  apply(current);

  /* Switch theme from code (also used by the picker): applies, persists and keeps the picker in sync. */
  function select(theme) {
    if (!isAllowed(theme)) {
      return false;
    }
    current = theme;
    apply(theme);
    writeStorage(THEME_KEY, theme);
    var el = picker();
    if (el) {
      el.value = theme;
    }
    return true;
  }

  /* Unlock a secret theme and switch to it.
   * Returns true only the first time, so callers can show a one-off reward. */
  function unlock(theme) {
    if (!(theme in SECRET_THEMES)) {
      return false;
    }
    var isNew = unlockedThemes().indexOf(theme) === -1;
    if (isNew) {
      writeStorage(UNLOCK_KEY, JSON.stringify(unlockedThemes().concat(theme)));
    }
    ensureOption(theme);
    select(theme);
    return isNew;
  }

  window.AppTheme = { unlock: unlock, select: select };

  document.addEventListener("DOMContentLoaded", function () {
    var el = picker();
    if (!el) {
      return;
    }
    unlockedThemes().forEach(ensureOption);
    el.value = current;
    el.addEventListener("change", function () {
      select(el.value);
    });
  });
})();
