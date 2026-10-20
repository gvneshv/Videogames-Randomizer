/*
 * Opens a server-rendered <dialog data-auto-open> as a modal as soon as the page has loaded.
 *
 * Why this exists: a dialog can only be modal (centered, page dimmed, focus trapped) when opened with showModal(), which needs a line of script.
 * The server renders such dialogs with the `open` attribute so they are still visible without script; here we close that plain version and reopen it properly.
 * Used for messages the server decides to show on page load (e.g. "No games fetched yet"); dialogs opened by user actions (library.js) do not need it.
 */
(function () {
  "use strict";

  var dialog = document.querySelector("dialog[data-auto-open]");
  if (!dialog || typeof dialog.showModal !== "function") {
    return; /* Very old browsers: the plain `open` rendering stays. */
  }
  dialog.close();
  dialog.showModal();
})();
