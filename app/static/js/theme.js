/*
 * Theme switcher.
 *
 * Loaded synchronously in <head> (no `defer`) on purpose:
 * the data-theme attribute must be set before the first paint, otherwise a visitor with a saved theme sees a flash of the default one.
 *
 * Two kinds of themes:
 *   - public:  midnight (dark) and console (light), switched with the switch in the header (base.html).
 *              The switch's label and knob position are drawn by CSS from the data-theme attribute, so this file only has to flip the attribute.
 *   - secret:  hidden until unlocked (see SECRET_THEMES).
 *              Unlocking is remembered per browser in localStorage and is triggered from js/konami.js via window.AppTheme.unlock().
 *              With three themes an on/off switch no longer makes sense, so the switch is replaced by a dropdown that lists all unlocked themes.
 * grant() is the quiet version of unlock(): it only adds the theme to the list.
 * js/achievements.js uses it for a signed-in person who holds the Konami achievement but whose browser forgot the theme (cleared site data, another browser),
 * so the dropdown offers it again without switching their theme under them.
 * Reverting from a secret theme is just picking another one in the dropdown;
 * the secret theme stays listed once unlocked.
 *
 * Resolution order on page load: saved choice (if still allowed) -> OS preference (prefers-color-scheme) -> midnight.
 * localStorage can throw (private mode, blocked storage), so every access is wrapped; the controls still work for the current page view without it.
 * Theme names must match the [data-theme="..."] blocks in css/themes.css.
 */
(function () {
  "use strict";

  var PUBLIC_THEMES = ["midnight", "console"];
  /* name -> label shown in the dropdown.
   * Same wording as the switch and the two public options in base.html: "<Name> mode". */
  var SECRET_THEMES = {
    neon: "Neon mode",
  };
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

  function el(id) {
    return document.getElementById(id);
  }

  var saved = readStorage(THEME_KEY);
  var current = saved && isAllowed(saved) ? saved : osPreference();
  document.documentElement.setAttribute("data-theme", current);

  function ensureOption(theme) {
    var dropdown = el("theme-picker");
    if (!dropdown || dropdown.querySelector('option[value="' + theme + '"]')) {
      return;
    }
    var option = document.createElement("option");
    option.value = theme;
    /* The page sends the label in the visitor's language (data-label-<name> on the dropdown, base.html). */
    option.textContent =
      dropdown.getAttribute("data-label-" + theme) || SECRET_THEMES[theme];
    dropdown.appendChild(option);
  }

  /* Bring the header controls in line with the current state: switch while only public themes exist, dropdown afterwards. */
  function syncControls() {
    var toggle = el("theme-toggle");
    var dropdownLabel = el("theme-picker-label");
    var dropdown = el("theme-picker");
    if (!toggle || !dropdownLabel || !dropdown) {
      return;
    }

    var hasSecret = unlockedThemes().length > 0;
    unlockedThemes().forEach(ensureOption);
    toggle.hidden = hasSecret;
    dropdownLabel.hidden = !hasSecret;
    dropdown.value = current;
  }

  /* Switch theme from code (also used by the controls): applies, persists and keeps the controls in sync. */
  function select(theme) {
    if (!isAllowed(theme)) {
      return false;
    }
    current = theme;
    document.documentElement.setAttribute("data-theme", theme);
    writeStorage(THEME_KEY, theme);
    syncControls();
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
    select(theme);
    return isNew;
  }

  /* Make a secret theme available again without choosing it (see the header comment). */
  function grant(theme) {
    if (!(theme in SECRET_THEMES)) {
      return false;
    }
    if (unlockedThemes().indexOf(theme) === -1) {
      writeStorage(UNLOCK_KEY, JSON.stringify(unlockedThemes().concat(theme)));
      syncControls();
      return true;
    }
    return false;
  }

  window.AppTheme = { unlock: unlock, select: select, grant: grant };

  document.addEventListener("DOMContentLoaded", function () {
    syncControls();
    var toggle = el("theme-toggle");
    var dropdown = el("theme-picker");
    if (toggle) {
      toggle.addEventListener("click", function () {
        select(current === "midnight" ? "console" : "midnight");
      });
    }
    if (dropdown) {
      dropdown.addEventListener("change", function () {
        select(dropdown.value);
      });
    }
  });
})();
