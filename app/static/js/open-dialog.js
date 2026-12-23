/*
 * Opens a closed <dialog> from a button, as a real modal (centered, page dimmed, focus inside, Esc closes it).
 *
 * Markup: <button type="button" data-opens-dialog="some-id">, and a <dialog id="some-id"> somewhere on the page.
 * Used by the settings page for the list of active sessions and the list of hidden games (templates/settings.html).
 * Those two lists also close when the dimmed area around them is clicked (Esc and their own button work as before).
 *
 * The address can also ask for a dialog: for a <dialog class="dialog-wide"> the hash is its id without the "-dialog" ending,
 * so `/settings#sessions` opens `sessions-dialog`.
 * The server uses this to bring the person back to the open list after signing a device out (or un-hiding a game), so that several can be done in a row.
 * Closing the dialog removes the hash, so a reload does not open it again.
 *
 * Server-decided messages (a `?notice=` redirect) are a different pattern: see auto-open-dialog.js.
 * Without script the buttons do nothing and the dialog stays closed; nothing else on the page depends on it.
 */
(function () {
  "use strict";

  function open(dialog) {
    if (dialog && typeof dialog.showModal === "function" && !dialog.open) {
      dialog.showModal();
    }
  }

  document.querySelectorAll("[data-opens-dialog]").forEach(function (button) {
    button.addEventListener("click", function () {
      open(document.getElementById(button.getAttribute("data-opens-dialog")));
    });
  });

  /* True when the point is on the dimmed backdrop: a modal <dialog> receives clicks on its backdrop as clicks on itself,
   * so the target alone cannot tell the backdrop from its padding. */
  function isOutside(dialog, event) {
    var box = dialog.getBoundingClientRect();
    return (
      event.clientX < box.left ||
      event.clientX > box.right ||
      event.clientY < box.top ||
      event.clientY > box.bottom
    );
  }

  document.querySelectorAll("dialog.dialog-wide").forEach(function (dialog) {
    var name = dialog.id.replace(/-dialog$/, "");
    /* Clicking the dimmed area closes the list, like Esc does.
     * The press must START outside as well: selecting text inside and releasing the mouse outside would otherwise close it (that click lands on the dialog too). */
    var pressedOutside = false;
    dialog.addEventListener("pointerdown", function (event) {
      pressedOutside = event.target === dialog && isOutside(dialog, event);
    });
    dialog.addEventListener("click", function (event) {
      if (
        pressedOutside &&
        event.target === dialog &&
        isOutside(dialog, event)
      ) {
        dialog.close();
      }
      pressedOutside = false;
    });
    dialog.addEventListener("close", function () {
      if (window.location.hash === "#" + name) {
        window.history.replaceState(
          null,
          "",
          window.location.pathname + window.location.search,
        );
      }
    });
    if (window.location.hash === "#" + name) {
      open(dialog);
    }
  });
})();
