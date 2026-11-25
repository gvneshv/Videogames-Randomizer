/*
 * The width of the library column: a handle on its right edge that can be dragged, or moved with the keyboard.
 * (templates/index.html, css: `.col-resizer` in folders.css and the grid rule in app.css, docs/ARCHITECTURE.md section 8.)
 *
 * How it works:
 * - The width is one CSS custom property, `--library-width`, on <html>.
 *   app.css puts it into the grid: `clamp(22.5rem, var(--library-width, min(32vw, 30rem)), min(40rem, 40vw))`.
 *   With no value the column keeps the width the page always had (32vw, at most 30rem), and removing the property is what "reset" does.
 * - The limits are the ones in that CSS rule (the CSS is the one that really enforces them, so a wrong number here can never break the layout):
 *   at least 22.5rem (the narrowest at which a library row still fits, see app.css), at most 40rem and never more than 40vw.
 *   The wishlist column is at most 22vw, so the centre keeps at least about a third of the screen.
 * - The chosen width is remembered in localStorage (`libraryWidth`, in pixels, listed in the privacy policy's table of browser storage).
 *   It is written when a drag ends or a key is pressed, not on every pointer move.
 *   A stored width is applied as soon as this script runs: the script is loaded in the <head>, without `defer`,
 *   like theme.js, so the page does not paint at the old width and then jump.
 *   Only the handle has to wait for the page (DOMContentLoaded).
 *   localStorage can throw (private mode, blocked storage), so every access is wrapped; the handle then still works for the current page view.
 *
 * Using it:
 * - Drag with a mouse, a finger or a pen (pointer events with capture, so the drag follows the pointer even over the other panels).
 * - Keyboard (the handle is a focusable "separator", the pattern for a splitter): Left and Right change the width by 16px, with Shift by 64px,
 *   Home and End go to the narrowest and the widest, Enter resets.
 *   A double click resets too.
 * - The handle is only shown while the columns are side by side (the CSS hides it when they stack), and then nothing here is applied.
 */
(function () {
  "use strict";

  var STORAGE_KEY = "libraryWidth";
  var WIDTH_VAR = "--library-width";
  var STEP = 16;
  var BIG_STEP = 64;
  var root = document.documentElement;

  /* The limits in pixels, the same numbers as the CSS rule (22.5rem; 40rem and 40vw, whichever is smaller). */
  function limits() {
    var rem = parseFloat(window.getComputedStyle(root).fontSize) || 16;
    var min = 22.5 * rem;
    return {
      min: min,
      max: Math.max(min, Math.min(40 * rem, 0.4 * window.innerWidth)),
    };
  }

  function clamp(width) {
    var range = limits();
    return Math.min(range.max, Math.max(range.min, width));
  }

  function readStored() {
    try {
      var value = Number(window.localStorage.getItem(STORAGE_KEY));
      return Number.isFinite(value) && value > 0 ? value : null;
    } catch (err) {
      return null;
    }
  }

  function store(width) {
    try {
      window.localStorage.setItem(STORAGE_KEY, String(Math.round(width)));
    } catch (err) {
      /* Not remembered; the width still holds for this page view. */
    }
  }

  function forget() {
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch (err) {
      /* Nothing to forget. */
    }
  }

  function apply(width) {
    root.style.setProperty(WIDTH_VAR, Math.round(width) + "px");
  }

  var saved = readStored();
  if (saved !== null) {
    apply(clamp(saved));
  }

  function wire() {
    var handle = document.getElementById("column-resizer");
    var column = handle ? handle.closest(".side-column") : null;
    if (!handle || !column) {
      return;
    }

    /* What the column is really drawn at: the CSS has the last word, so the readout is measured, never assumed. */
    function currentWidth() {
      return column.getBoundingClientRect().width;
    }

    function refreshReadout() {
      var range = limits();
      handle.setAttribute("aria-valuemin", String(Math.round(range.min)));
      handle.setAttribute("aria-valuemax", String(Math.round(range.max)));
      handle.setAttribute("aria-valuenow", String(Math.round(currentWidth())));
    }

    function setWidth(width, remember) {
      var next = clamp(width);
      apply(next);
      if (remember) {
        store(next);
      }
      refreshReadout();
    }

    function reset() {
      root.style.removeProperty(WIDTH_VAR);
      forget();
      refreshReadout();
    }

    var dragging =
      null; /* {left, grab}: where the column starts, and how far inside the handle the pointer took hold. */

    handle.addEventListener("pointerdown", function (event) {
      if (event.button !== 0) {
        return;
      }
      var rect = column.getBoundingClientRect();
      dragging = { left: rect.left, grab: event.clientX - rect.right };
      handle.setPointerCapture(event.pointerId);
      root.classList.add("is-resizing");
      event.preventDefault(); /* No text selection, no image drag. */
    });

    handle.addEventListener("pointermove", function (event) {
      if (dragging) {
        setWidth(event.clientX - dragging.grab - dragging.left, false);
      }
    });

    function finishDrag() {
      if (!dragging) {
        return;
      }
      dragging = null;
      root.classList.remove("is-resizing");
      store(clamp(currentWidth()));
    }

    handle.addEventListener("pointerup", finishDrag);
    handle.addEventListener("pointercancel", finishDrag);

    handle.addEventListener("keydown", function (event) {
      var step = event.shiftKey ? BIG_STEP : STEP;
      var range = limits();
      if (event.key === "ArrowLeft") {
        setWidth(currentWidth() - step, true);
      } else if (event.key === "ArrowRight") {
        setWidth(currentWidth() + step, true);
      } else if (event.key === "Home") {
        setWidth(range.min, true);
      } else if (event.key === "End") {
        setWidth(range.max, true);
      } else if (event.key === "Enter") {
        reset();
      } else {
        return;
      }
      event.preventDefault();
    });

    handle.addEventListener("dblclick", reset);
    window.addEventListener("resize", refreshReadout);
    refreshReadout();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", wire);
  } else {
    wire();
  }
})();
