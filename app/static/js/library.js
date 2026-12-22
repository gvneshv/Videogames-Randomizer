/*
 * Library checklist: lets the user tick/untick many games, then saves ALL pending changes in one request when "Apply" is pressed.
 *
 * Two different numbers are shown, on purpose: the live "N of M selected" readout (every ticked game, saved or not) and,
 * in the status line, "Unsaved changes" while ticks differ from what is saved.
 * The Apply button itself carries no number.
 * The status line is for progress only (saving, saved, unsaved); anything that went wrong is a dialog, like every other message on the site.
 *
 * Design notes for contributors:
 * - "Pending" is derived from the DOM, not tracked in a separate structure:
 *   a checkbox is pending when `checked !== defaultChecked`.
 *   `defaultChecked` mirrors the `checked` HTML attribute rendered by the server, i.e. the last state we know is saved.
 *   After a successful save we set defaultChecked = checked.
 *   This can't drift out of sync with what the user sees.
 * - Checkboxes carry autocomplete="off" in the template so Firefox doesn't restore stale ticked states on reload/back,
 *   which would make the page disagree with the database.
 * - Only the checkboxes included in a request are marked saved when it succeeds,
 *   so a click made while the request is in flight stays pending instead of being silently lost.
 * - All UI strings come from data-* attributes on the container (and static text lives in the template), so text stays in the templates (translatable).
 * - Leaving the page with unapplied ticks:
 *   in-page navigation (form submits, link clicks) is intercepted and our own dialog is shown instead (the page stays exactly as it is).
 *   The browser's native beforeunload prompt can't be customized, so it remains only as a fallback for exits we can't intercept:
 *   closing the tab, reloading, typing a new address.
 * - "Completed" (a toggle button on a row) saves at once too (POST /games/completed):
 *   the row is struck through, moves below the "Completed" divider and leaves the random pool without losing its tick (completed wins over the tick on the server).
 *   It is not a pending change either.
 *   The checkbox is disabled and drawn empty while the game is completed (its saved tick is kept),
 *   so "N of M selected" counts only games that can really be picked, and "Select all" / "Deselect all" never touch a completed row.
 * - The rows are kept in the same order the server renders them: games in play, the divider, then completed games,
 *   each block by data-rank (the game's place in the whole alphabetical list, decided by the server because its sort is Python's casefold(),
 *   which a JavaScript comparison would not reproduce for every title).
 *   A toggled row is re-inserted by that number.
 * - "Hide" (the button at the end of a row) is NOT a pending change:
 *   it saves at once (POST /games/hidden) and removes the row, because nothing is deleted and the game can be brought back in the settings.
 *   The row leaves `rows` too, so the counters and "Select all" never see it again.
 *   It also announces itself with a "library:hidden" event, which folders.js uses to keep its counts right.
 * - Search only HIDES rows (li.hidden); it never changes ticks.
 *   (The word "hidden" there is the DOM attribute; the feature above is stored as user_games.hidden.)
 *   Pending changes therefore include hidden rows, and "Select all" / "Deselect all" act on the rows currently shown,
 *   so a filtered "Deselect all" can't silently wipe the whole library.
 */
(function () {
  "use strict";

  var section = document.querySelector(".library");
  var list = document.getElementById("library");
  var applyBtn = document.getElementById("apply-btn");
  var selectAllBtn = document.getElementById("select-all");
  var selectNoneBtn = document.getElementById("select-none");
  var search = document.getElementById("library-search");
  var noMatches = document.getElementById("no-matches");
  var status = document.getElementById("apply-status");
  var selectedCount = document.getElementById("selected-count");
  var poolCount = document.getElementById("pool-count");
  if (
    !section ||
    !list ||
    !applyBtn ||
    !selectAllBtn ||
    !selectNoneBtn ||
    !search ||
    !selectedCount
  ) {
    return;
  }

  var selectAllLabel = selectAllBtn.textContent.trim();
  var selectNoneLabel = selectNoneBtn.textContent.trim();
  var busy = false;
  var message = {
    kind: "",
    text: "",
  }; /* kind: "saving" | "saved" | "" */

  /* Rows and their lowercased names, computed once: filtering then needs no DOM reads, which keeps typing smooth with thousands of games. */
  var divider = document.getElementById("completed-divider");
  var jumpBtn = document.getElementById("jump-completed");
  var rows = Array.prototype.map.call(
    list.querySelectorAll("li[data-rank]"),
    function (li) {
      return {
        li: li,
        rank: Number(li.dataset.rank),
        done: li.classList.contains("completed"),
        locked: li.classList.contains("locked-in"),
        box: li.querySelector("input[type=checkbox]"),
        /* The label only: the row's Hide button also has text, and searching "hide" must not match every game. */
        text: li.querySelector("label").textContent.trim().toLocaleLowerCase(),
      };
    },
  );
  var query = "";

  /* A count written with as many digits as its total has, "007 of 148", so the number keeps one width while it grows or shrinks
   * (no jump when 99 becomes 100, and a narrow "1" sits in a column of its own like every other digit). */
  function padded(value, total) {
    return String(value).padStart(String(total).length, "0");
  }

  /* A number on the page changes: its digits roll when js/motion.js is there, else the text is simply replaced. */
  function showCount(element, value) {
    if (window.Motion) {
      window.Motion.odometer(element, value);
    } else {
      element.textContent = value;
    }
  }

  /* The size the pool badge is padded to: the game count shown next to it (it is not the number of rows, which hides nothing but also has no hidden games). */
  function poolTotal() {
    var counter = document.getElementById("game-count");
    /* Once the counter has rolled (Motion.odometer), its textContent also holds every digit strip, thousands of characters; only the hidden copy is the number. */
    var shown =
      counter && (counter.querySelector(".visually-hidden") || counter);
    return shown && shown.textContent.trim()
      ? shown.textContent.trim()
      : rows.length;
  }

  function visibleRows() {
    return rows.filter(function (row) {
      return !row.li.hidden;
    });
  }

  /* A game that is completed, or locked in ("Lock me in"), is out of the random pool whatever its tick says. */
  function outOfPool(row) {
    return row.done || row.locked;
  }

  /* The rows "Select all" / "Deselect all" act on: shown, and in the pool's reach (not completed, not locked in). */
  function bulkRows() {
    return visibleRows().filter(function (row) {
      return !outOfPool(row);
    });
  }

  /* The nearest row that is on screen next to rows[index] (search may hide the direct neighbour), or null. */
  function nearestShown(index) {
    for (var step = 1; step < rows.length; step += 1) {
      var after = rows[index + step];
      if (after && !after.li.hidden) {
        return after;
      }
      var before = rows[index - step];
      if (before && !before.li.hidden) {
        return before;
      }
    }
    return null;
  }

  /* The divider only makes sense above at least one completed row that is shown (a search can hide them all). */
  function renderDivider() {
    if (divider) {
      divider.hidden = !rows.some(function (row) {
        return row.done && !row.li.hidden;
      });
      if (jumpBtn) {
        jumpBtn.hidden = divider.hidden;
        refreshJump();
      }
    }
  }

  /* The jump button is a two-way switch: it goes where most of the list is NOT.
   * Looking at more completed rows than open ones, it offers "Jump to top"; otherwise "Jump to Completed".
   * "Looking at" means the rows that are inside the list's own box right now (search-hidden rows do not count).
   * `jumpsToTop` is what the click does, so the label and the action can never disagree. */
  var jumpsToTop = false;
  function refreshJump() {
    if (!jumpBtn || jumpBtn.hidden) {
      return;
    }
    var box = list.getBoundingClientRect();
    var done = 0;
    var open = 0;
    rows.forEach(function (row) {
      if (row.li.hidden) {
        return;
      }
      var at = row.li.getBoundingClientRect();
      if (at.bottom <= box.top || at.top >= box.bottom) {
        return;
      }
      if (row.done) {
        done += 1;
      } else {
        open += 1;
      }
    });
    jumpsToTop = done > open;
    jumpBtn.textContent =
      jumpBtn.dataset[jumpsToTop ? "labelTop" : "labelCompleted"];
  }
  var jumpFrame = 0;
  list.addEventListener("scroll", function () {
    if (!jumpFrame) {
      jumpFrame = window.requestAnimationFrame(function () {
        jumpFrame = 0;
        refreshJump();
      });
    }
  });

  /* The jump button's click: "Jump to Completed" scrolls the list so that the divider is at its top,
  "Jump to top" scrolls to the start (smoothly, unless less motion was asked for).
   * Only the list scrolls, never the page: the divider's place is measured against the list's own box. */
  function jumpToCompleted() {
    if (!divider || divider.hidden) {
      return;
    }
    var gap = jumpsToTop
      ? -list.scrollTop
      : divider.getBoundingClientRect().top - list.getBoundingClientRect().top;
    var calm =
      window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    list.scrollTo({
      top: list.scrollTop + gap,
      behavior: calm ? "auto" : "smooth",
    });
  }

  function pendingBoxes() {
    var boxes = list.querySelectorAll("input[type=checkbox]");
    return Array.prototype.filter.call(boxes, function (box) {
      return box.checked !== box.defaultChecked;
    });
  }

  /* One place decides what the status line says, from the current state:
   * "Saving…" wins, then "Unsaved changes" while anything is pending, then the last "Saved". */
  function renderStatus() {
    var text = "";
    if (message.kind === "saving") {
      text = message.text;
    } else if (pendingBoxes().length) {
      text = section.dataset.pending;
    } else if (message.kind === "saved") {
      text = message.text;
    }
    status.textContent = text;
  }

  function setMessage(kind, text) {
    message = { kind: kind, text: text || "" };
    renderStatus();
  }

  function refreshButton() {
    applyBtn.disabled = busy || pendingBoxes().length === 0;

    /* While a search is active the bulk buttons show how many rows they will affect. */
    var shown = bulkRows().length;
    selectAllBtn.textContent = query
      ? selectAllLabel + " (" + shown + ")"
      : selectAllLabel;
    selectNoneBtn.textContent = query
      ? selectNoneLabel + " (" + shown + ")"
      : selectNoneLabel;
    selectAllBtn.disabled = selectNoneBtn.disabled = shown === 0;

    /* Count over ALL rows, not just the ones a search currently shows.
     * A completed game keeps its saved tick but is not in the pool, so it is not "selected". */
    var selected = rows.filter(function (row) {
      return row.box.checked && !outOfPool(row);
    }).length;
    showCount(
      selectedCount,
      section.dataset.selectedFormat
        .replace("{selected}", padded(selected, rows.length))
        .replace("{total}", rows.length),
    );
    renderStatus();
  }

  function applyFilter() {
    query = search.value.trim().toLocaleLowerCase();
    var shown = 0;
    rows.forEach(function (row) {
      var match = !query || row.text.indexOf(query) !== -1;
      row.li.hidden = !match;
      if (match) {
        shown += 1;
      }
    });
    if (noMatches) {
      noMatches.hidden = shown > 0;
    }
    renderDivider();
    refreshButton();
  }

  function setVisible(checked) {
    bulkRows().forEach(function (row) {
      /* A completed game's tick is out of reach (its box is disabled): bulk buttons leave it as saved. */
      row.box.checked = checked;
    });
    setMessage("", "");
    refreshButton();
  }

  async function apply() {
    var changed = pendingBoxes();
    if (!changed.length || busy) {
      return;
    }

    busy = true;
    setMessage("saving", section.dataset.saving);
    refreshButton();

    var payload = {
      include: changed
        .filter(function (b) {
          return b.checked;
        })
        .map(function (b) {
          return Number(b.value);
        }),
      exclude: changed
        .filter(function (b) {
          return !b.checked;
        })
        .map(function (b) {
          return Number(b.value);
        }),
    };

    try {
      var response = await fetch("/games/inclusion", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!response.ok) {
        /* 401: the login ran out. 429: too many presses (see app/ratelimit.py).
         * Anything else: the server refused or failed. */
        setMessage("", "");
        showSaveError(
          response.status === 401
            ? section.dataset.expired
            : response.status === 429
              ? section.dataset.rateLimited
              : section.dataset.error,
        );
        return;
      }
      var data = await response.json();
      changed.forEach(function (box) {
        box.defaultChecked = box.checked;
      });
      if (poolCount) {
        showCount(poolCount, padded(data.pool_size, poolTotal()));
      }
      setMessage("saved", section.dataset.saved);
    } catch (err) {
      /* Network failure: changes stay pending so the user can retry. */
      setMessage("", "");
      showSaveError(section.dataset.error);
    } finally {
      busy = false;
      refreshButton();
    }
  }

  var gameCount = document.getElementById("game-count");

  /* One row's instant action (Hide, Completed): POST first, touch the page only once the server has said yes, so the list never shows a lie.
     Both go through here so they share the busy flag, the error dialog and the counters.
     `onDone(data)` updates the row. */
  async function rowAction(url, body, errorText, onDone) {
    if (busy) {
      return;
    }
    busy = true;
    setMessage("saving", section.dataset.saving);
    refreshButton();
    try {
      var response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!response.ok) {
        setMessage("", "");
        showSaveError(
          response.status === 401
            ? section.dataset.expired
            : response.status === 429
              ? section.dataset.rateLimited
              : errorText,
        );
        return;
      }
      var data = await response.json();
      if (poolCount) {
        showCount(poolCount, padded(data.pool_size, poolTotal()));
      }
      onDone(data);
    } catch (err) {
      setMessage("", "");
      showSaveError(errorText);
    } finally {
      busy = false;
      refreshButton();
    }
  }

  /* Hide one game: its row leaves the list (and `rows`, so the counters and "Select all" never see it again). */
  function hideGame(button) {
    var appid = Number(button.dataset.hideAppid);
    var index = rows.findIndex(function (row) {
      return row.li === button.closest("li");
    });
    if (!appid || index === -1) {
      return;
    }
    rowAction(
      "/games/hidden",
      { hide: [appid] },
      section.dataset.hideError,
      function (data) {
        var row = rows[index];
        /* Keep the keyboard where it was: the next row's Hide button, else the previous one's, else the search box. */
        var neighbour = rows[index + 1] || rows[index - 1];
        rows.splice(index, 1);
        row.li.remove();
        renderDivider();
        var focusTarget = neighbour && neighbour.li.querySelector(".row-hide");
        (focusTarget || search).focus();
        if (gameCount) {
          gameCount.textContent = data.library_size;
        }
        /* A locked game that was hidden is a broken promise: the lock is gone, the tally goes up. */
        setTally(undefined, data.broken);
        /* folders.js listens: the folder counts and the "+" of each folder depend on how many games the library shows. */
        document.dispatchEvent(
          new CustomEvent("library:hidden", { detail: { appid: appid } }),
        );
        setMessage("saved", section.dataset.hidden);
      },
    );
  }

  /* Toggle "completed": the row moves to the other block (below the divider, or back up), and the pool counter drops or rises.
   * The saved tick is untouched on purpose, but its box is disabled and drawn empty while the game is completed (see the header note).
   * Nothing is resized or restyled on the way, so the list does not jump: the row simply leaves one place and lands in another. */
  function toggleCompleted(button) {
    var appid = Number(button.dataset.completeAppid);
    var index = rows.findIndex(function (row) {
      return row.li === button.closest("li");
    });
    if (!appid || index === -1) {
      return;
    }
    var done = button.getAttribute("aria-pressed") !== "true";
    rowAction(
      "/games/completed",
      done ? { complete: [appid] } : { uncomplete: [appid] },
      section.dataset.completedError,
      function (data) {
        /* The server has said yes.
         * A game that was just completed first plays the short sequence (js/motion.js: the row's content squeezes away,
         * a word of empty letters appears, a fill runs around it, the row vanishes), and only then moves to the completed block.
         * Nothing else on the page waits for it, and the row is found again by its element: the list may have changed meanwhile. */
        var li = button.closest("li");
        var settle = function () {
          var at = rows.findIndex(function (candidate) {
            return candidate.li === li;
          });
          if (at === -1) {
            return;
          }
          var row = rows[at];
          /* Removing a node from the page drops the keyboard focus, so pass it on before moving:
           * to the row that takes this one's place, else to the button itself. */
          var neighbour = nearestShown(at);
          row.done = done;
          row.li.classList.toggle("completed", done);
          row.box.disabled = done || row.locked;
          /* Completing the game the person was locked in with ends the lock and counts as a kept promise. */
          if (done && data.released && data.released.indexOf(appid) !== -1) {
            setLock(appid, false, data.kept, undefined);
          }
          button.setAttribute("aria-pressed", done ? "true" : "false");
          placeRow(row);
          renderDivider();
          var focusTarget =
            neighbour && neighbour.li.querySelector(".row-complete");
          (focusTarget || button).focus();
          setMessage(
            "saved",
            done
              ? section.dataset.completedSaved
              : section.dataset.uncompletedSaved,
          );
        };
        if (done && window.Motion) {
          window.Motion.completeSequence(li, "completed").then(settle);
        } else {
          settle();
        }
      },
    );
  }

  /* "Lock me in": a game the person promised to finish.
   * Its row carries the class `locked-in` (a lock and a highlight, css/library.css) and sits first in its block, so it is the first thing in the list;
   * when the lock ends it goes back to its place by rank.
   * `kept` and `broken` (when the server sent one) are the new tally. */
  var promises = document.getElementById("promises");
  function setLock(appid, locked, kept, broken) {
    var row = rows.find(function (candidate) {
      return Number(candidate.box.value) === appid;
    });
    if (row) {
      row.locked = locked;
      row.li.classList.toggle("locked-in", locked);
      /* Like a completed row: the tick is kept but cannot be changed, and it does not count while the lock holds. */
      row.box.disabled = locked || row.done;
      refreshButton();
      placeRow(row);
      renderDivider();
    }
    setTally(kept, broken);
  }
  /* The tally under the list ("Promises kept: 1. Broken: 0."): each argument is the server's new total, or undefined to leave that number alone.
   * Hiding a locked game also lands here (the server counts it as broken), so this is not only for `library:lock`. */
  function setTally(kept, broken) {
    if (!promises) {
      return;
    }
    if (typeof kept === "number") {
      promises.dataset.kept = String(kept);
    }
    if (typeof broken === "number") {
      promises.dataset.broken = String(broken);
    }
    promises.textContent = promises.dataset.format
      .replace("{kept}", promises.dataset.kept)
      .replace("{broken}", promises.dataset.broken);
    promises.hidden =
      promises.dataset.kept === "0" && promises.dataset.broken === "0";
  }
  document.addEventListener("library:lock", function (event) {
    var detail = event.detail || {};
    setLock(detail.appid, !!detail.locked, undefined, detail.broken);
  });

  /* Put a row where the server would have rendered it: games in play first (the locked one first of them), the divider, then completed games, each block by rank.
   * `rows` is re-sorted the same way, so "the next row" always means the next one in the page. */
  function placeRow(row) {
    rows.sort(function (a, b) {
      return (
        Number(a.done) - Number(b.done) ||
        Number(b.locked) - Number(a.locked) ||
        a.rank - b.rank
      );
    });
    var after = rows[rows.indexOf(row) + 1];
    var anchor =
      after && after.done === row.done ? after.li : row.done ? null : divider;
    list.insertBefore(row.li, anchor);
  }

  list.addEventListener("click", function (event) {
    var target = event.target.closest ? event.target : null;
    var hide = target && target.closest(".row-hide");
    var complete = target && target.closest(".row-complete");
    if (hide) {
      hideGame(hide);
    } else if (complete) {
      toggleCompleted(complete);
    }
  });

  list.addEventListener("change", function () {
    setMessage("", "");
    refreshButton();
  });
  applyBtn.addEventListener("click", apply);
  if (jumpBtn) {
    jumpBtn.addEventListener("click", jumpToCompleted);
  }
  search.addEventListener("input", applyFilter);
  selectAllBtn.addEventListener("click", function () {
    setVisible(true);
  });
  selectNoneBtn.addEventListener("click", function () {
    setVisible(false);
  });

  /* Leaving with unapplied changes would silently discard them. */
  var dialog = document.getElementById("unsaved-dialog");
  var errorDialog = document.getElementById("save-error-dialog");
  var errorText = document.getElementById("save-error-text");

  /* Apply failed: say so in a dialog (the same pattern as every other message), and leave the ticks pending so nothing is lost. */
  function showSaveError(text) {
    if (
      errorDialog &&
      errorText &&
      typeof errorDialog.showModal === "function"
    ) {
      errorText.textContent = text;
      errorDialog.showModal();
    } else {
      window.alert(text); /* Very old browsers without <dialog>. */
    }
  }

  function showUnsavedDialog() {
    if (dialog && typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      window.alert(
        section.dataset.unsaved,
      ); /* Very old browsers without <dialog>. */
    }
  }

  /* After "Got it", put focus on Apply: it is the obvious next step. */
  [dialog, errorDialog].forEach(function (d) {
    if (d) {
      d.addEventListener("close", function () {
        applyBtn.focus();
      });
    }
  });

  /* If anything is unapplied, cancel the navigation and explain instead.
   * Returns true when it did. */
  function blockIfUnsaved(event) {
    if (!pendingBoxes().length) {
      return false;
    }
    event.preventDefault();
    showUnsavedDialog();
    return true;
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (form.getAttribute("method") === "dialog") {
      return;
    } /* A dialog's own "Got it" form closes it and goes nowhere. A form that does something, even inside a dialog, is still guarded. */
    blockIfUnsaved(event);
  });

  document.addEventListener("click", function (event) {
    /* Only plain left-clicks navigate this tab;
     * ctrl/cmd/shift-click and middle-click open elsewhere and lose nothing. */
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    var link = event.target.closest ? event.target.closest("a[href]") : null;
    if (
      !link ||
      link.target === "_blank" ||
      link.getAttribute("href").charAt(0) === "#"
    ) {
      return;
    }
    blockIfUnsaved(event);
  });

  /* Fallback for exits we can't intercept (close tab, reload, new address).
   * The browser shows its own generic text here. */
  window.addEventListener("beforeunload", function (event) {
    if (pendingBoxes().length) {
      event.preventDefault();
      event.returnValue = section.dataset.unsaved;
    }
  });

  /* Back/forward cache can restore the page with checkboxes already changed. */
  window.addEventListener(
    "pageshow",
    applyFilter,
  ); /* Also re-applies any search text the browser restored. */
  applyFilter();
})();
