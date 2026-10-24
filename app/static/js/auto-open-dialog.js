/*
 * Opens a server-rendered <dialog data-auto-open> as a modal as soon as the page has loaded.
 *
 * Why this exists: a dialog can only be modal (centered, page dimmed, focus trapped) when opened with showModal(), which needs a line of script.
 * The server renders such dialogs with the `open` attribute so they are still visible without script; here we close that plain version and reopen it properly.
 * Used for every message the server decides to show on page load (see templates/_dialogs.html); dialogs opened by user actions (library.js) do not need it.
 *
 * A message that arrived as `?notice=...` (a redirect after "Fetch my games" or a failed login) is removed from the address once the person has dismissed it,
 * so reloading the page does not show the same message again.
 * Without script the address keeps the parameter, which only means a reload repeats the message.
 */
(function () {
  "use strict";

  var dialog = document.querySelector("dialog[data-auto-open]");
  if (!dialog || typeof dialog.showModal !== "function") {
    return; /* Very old browsers: the plain `open` rendering stays. */
  }

  dialog.addEventListener("close", function () {
    var url = new URL(window.location.href);
    if (!url.searchParams.has("notice")) {
      return;
    }
    url.searchParams.delete("notice");
    url.searchParams.delete(
      "wait",
    ); /* Only ever sent together with a notice. */
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
  });

  dialog.close();
  dialog.showModal();
})();
