/*
 * Click the account ID to copy it; a short message appears over it for two seconds.
 *
 * The ID is a <button> (templates/index.html), so Enter and Space copy it too, and a screen reader announces it as a button.
 * The message goes into #account-id-tip, which is a status region: it is empty most of the time and the text is what gets announced.
 * The two messages (copied / could not copy) are data-* attributes on the button, so the wording stays in the template.
 *
 * How copying works, in order of preference:
 * 1. navigator.clipboard.writeText: only exists on pages served over HTTPS (or localhost), which production always is.
 * 2. document.execCommand("copy") on the selected text: the old way, still the only one that works on a plain-http test address.
 * 3. Neither worked: leave the ID selected, so Ctrl+C / long-press copies it, and say so.
 * Nothing is sent anywhere: the ID never leaves the page except into the clipboard the person asked for.
 */
(function () {
  "use strict";

  var button = document.getElementById("account-id");
  var tip = document.getElementById("account-id-tip");
  if (!button || !tip) {
    return;
  }

  var TIP_MS = 2000;
  var timer = null;

  function say(text) {
    tip.textContent = text;
    clearTimeout(
      timer,
    ); /* A second click restarts the two seconds instead of cutting the new message short. */
    timer = setTimeout(function () {
      tip.textContent = "";
    }, TIP_MS);
  }

  function selectId() {
    var range = document.createRange();
    range.selectNodeContents(button);
    var selection = window.getSelection();
    if (selection) {
      selection.removeAllRanges();
      selection.addRange(range);
    }
  }

  function copyBySelection() {
    selectId();
    try {
      return document.execCommand("copy");
    } catch (error) {
      return false;
    }
  }

  function finish(copied) {
    if (!copied) {
      selectId();
    }
    say(copied ? button.dataset.copied : button.dataset.copyFailed);
  }

  button.addEventListener("click", function () {
    var text = button.textContent.trim();
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(
        function () {
          finish(true);
        },
        function () {
          finish(copyBySelection());
        },
      );
    } else {
      finish(copyBySelection());
    }
  });
})();
