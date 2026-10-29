/*
 * Click the account ID to copy it.
 * For two seconds the ID is replaced by the word from data-copied, its letters spread across the ID's width.
 *
 * The ID is a <button> (templates/index.html), so Enter and Space copy it too, and a screen reader announces it as a button.
 * The flash itself is decoration (aria-hidden); what a screen reader hears comes from the hidden live region #account-id-status.
 * If copying is impossible, the note under the ID is swapped for the sentence in data-copy-failed instead, and the ID is left selected.
 * The wording is in data-* attributes on the button, so it stays in the template.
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
  var flash = document.getElementById("account-id-flash");
  var status = document.getElementById("account-id-status");
  var note = document.getElementById("account-id-note");
  if (!button || !flash || !status || !note) {
    return;
  }

  var SHOW_MS = 2000;
  var wrap = button.parentElement;
  var noteText = note.textContent;
  var timer = null;

  function reset() {
    wrap.classList.remove("is-copied");
    flash.textContent = "";
    note.textContent = noteText;
    status.textContent = "";
  }

  /* One <span> per letter, so the stylesheet can spread them out and pop them in one after another (--i is the letter's position). */
  function spell(word) {
    flash.textContent = "";
    Array.prototype.forEach.call(word, function (letter, index) {
      var span = document.createElement("span");
      span.textContent = letter;
      span.style.setProperty("--i", index);
      flash.appendChild(span);
    });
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
    clearTimeout(timer); /* A second click restarts the two seconds. */
    reset();
    if (copied) {
      var selection = window.getSelection();
      if (selection) {
        selection.removeAllRanges(); /* No highlight left on the hidden ID. */
      }
      spell(button.dataset.copied);
      wrap.classList.add("is-copied");
      status.textContent = button.dataset.copied;
    } else {
      selectId();
      note.textContent = button.dataset.copyFailed;
      status.textContent = button.dataset.copyFailed;
    }
    timer = setTimeout(reset, SHOW_MS);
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
