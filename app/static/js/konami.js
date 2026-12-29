/*
 * Easter egg:
 * the Konami code (up up down down left right left right B A) unlocks the secret "neon" theme and earns the "Legends Never Die" achievement.
 * See theme.js for what unlocking does and how to revert.
 *
 * Two cases, told apart by window.Achievements, which js/achievements.js defines only on a page where someone is signed in:
 *   signed in:  the claim goes to the server through it, and the achievement toast (with a line about the theme) is drawn there.
 *   signed out: nobody can own a badge, so a note is left in localStorage (PENDING_KEY, the same key achievements.js reads) to be claimed at the next signed-in page,
 *               and a plain toast says the theme is unlocked.
 *
 * Desktop keyboards only (there is no touch equivalent yet).
 * Text/UI strings live in data-* attributes on #toast in base.html so they stay in the templates and can be translated there.
 */
(function () {
  "use strict";

  var SEQUENCE = [
    "arrowup",
    "arrowup",
    "arrowdown",
    "arrowdown",
    "arrowleft",
    "arrowright",
    "arrowleft",
    "arrowright",
    "b",
    "a",
  ];
  var TOAST_MS = 6000;
  var PENDING_KEY = "konamiPending";
  var toast = document.getElementById("toast");
  var recent = []; /* The last SEQUENCE.length keys pressed. */
  var hideTimer = null;

  function showToast() {
    if (!toast) {
      return;
    }
    var data = toast.dataset;
    toast.textContent = "";
    var title = document.createElement("span");
    title.className = "toast-title";
    title.textContent = data.konamiTitle;
    var name = document.createElement("strong");
    name.className = "toast-name";
    name.textContent = data.konamiName;
    var text = document.createElement("span");
    text.className = "toast-text";
    text.textContent = data.konamiText;
    toast.append(title, name, text);

    toast.hidden = false;
    clearTimeout(hideTimer);
    hideTimer = setTimeout(function () {
      toast.hidden = true;
    }, TOAST_MS);
  }

  document.addEventListener("keydown", function (event) {
    /* Don't treat typing in a text field (e.g. the library search) as part of the code. */
    var tag = event.target && event.target.tagName;
    var type = event.target && event.target.type;
    if (
      tag === "TEXTAREA" ||
      (tag === "INPUT" && (type === "text" || type === "search"))
    ) {
      return;
    }

    /* Compare a sliding window instead of tracking a position:
     * a fumbled extra key (say, a third "up") must not break an attempt that is otherwise correct. */
    recent.push(event.key.toLowerCase());
    if (recent.length > SEQUENCE.length) {
      recent.shift();
    }

    if (recent.join() === SEQUENCE.join()) {
      recent = [];
      var unlocked = Boolean(window.AppTheme && window.AppTheme.unlock("neon"));
      if (window.Achievements) {
        /* Only a first unlock mentions the theme; the badge itself is shown once, whenever the server says it is new. */
        window.Achievements.claimKonami(
          unlocked ? toast.dataset.konamiText : "",
        );
        return;
      }
      try {
        localStorage.setItem(PENDING_KEY, "1");
      } catch (error) {
        /* Storage blocked: the badge claim is lost, the theme still unlocks. */
      }
      if (unlocked) {
        showToast();
      }
    }
  });
})();
