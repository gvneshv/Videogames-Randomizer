/*
 * The "Create my wallpaper" form on the settings page: says that it is working.
 *
 * The server builds the picture while the browser waits, normally a few seconds, at most about 45.
 * The button is disabled so a second press cannot start a second build, and the page itself is replaced by the answer.
 * (The wallpaper is always 4K, so the form sends no size; see WALLPAPER_SIZE in app/routers/wallpaper.py.)
 *
 * Without script the form still works; there is simply no message while it waits.
 */
(function () {
  "use strict";

  document
    .querySelectorAll("form[data-wallpaper-form]")
    .forEach(function (form) {
      form.addEventListener("submit", function () {
        var button = form.querySelector('button[type="submit"]');
        var status = form.querySelector("[data-wallpaper-status]");
        if (button) {
          button.disabled = true;
        }
        if (status) {
          status.hidden = false;
        }
      });
    });
})();
