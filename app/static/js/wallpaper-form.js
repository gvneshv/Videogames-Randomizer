/*
 * The "Create my wallpaper" form on the settings page: sends the screen's real size, and says that it is working.
 *
 * Why the size: the wallpaper is made for the screen it will be shown on.
 * `screen.width` is in CSS pixels, so it is multiplied by the pixel ratio to get the real number of pixels;
 * the server bounds whatever it receives (app/wallpaper/engine.py: clamp_size).
 *
 * Why the message: the server builds the picture while the browser waits, normally a few seconds, at most about 45.
 * The button is disabled so a second press cannot start a second build, and the page itself is replaced by the answer.
 *
 * Without script the form still works: the size falls back to 1920x1080 and there is simply no message while it waits.
 */
(function () {
  "use strict";

  document
    .querySelectorAll("form[data-wallpaper-form]")
    .forEach(function (form) {
      var width = form.querySelector('input[name="width"]');
      var height = form.querySelector('input[name="height"]');
      var ratio = window.devicePixelRatio || 1;
      if (width && height && window.screen) {
        width.value = Math.round(window.screen.width * ratio);
        height.value = Math.round(window.screen.height * ratio);
      }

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
