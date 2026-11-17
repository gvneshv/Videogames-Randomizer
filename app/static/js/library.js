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
 *   the row stays, struck through, and leaves the random pool without losing its tick (completed wins over the tick on the server).
 *   It is not a pending change either, and it does not touch the checkbox.
 * - "Hide" (the button at the end of a row) is NOT a pending change:
 *   it saves at once (POST /games/hidden) and removes the row, because nothing is deleted and the game can be brought back in the settings.
 *   The row leaves `rows` too, so the counters and "Select all" never see it again.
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
  var rows = Array.prototype.map.call(list.children, function (li) {
    return {
      li: li,
      box: li.querySelector("input[type=checkbox]"),
      /* The label only: the row's Hide button also has text, and searching "hide" must not match every game. */
      text: li.querySelector("label").textContent.trim().toLocaleLowerCase(),
    };
  });
  var query = "";

  function visibleRows() {
    return rows.filter(function (row) {
      return !row.li.hidden;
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
    var shown = visibleRows().length;
    selectAllBtn.textContent = query
      ? selectAllLabel + " (" + shown + ")"
      : selectAllLabel;
    selectNoneBtn.textContent = query
      ? selectNoneLabel + " (" + shown + ")"
      : selectNoneLabel;
    selectAllBtn.disabled = selectNoneBtn.disabled = shown === 0;

    /* Count over ALL rows, not just the ones a search currently shows. */
    var selected = rows.filter(function (row) {
      return row.box.checked;
    }).length;
    selectedCount.textContent = section.dataset.selectedFormat
      .replace("{selected}", selected)
      .replace("{total}", rows.length);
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
    refreshButton();
  }

  function setVisible(checked) {
    visibleRows().forEach(function (row) {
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
        poolCount.textContent = data.pool_size;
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
        poolCount.textContent = data.pool_size;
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
        var focusTarget = neighbour && neighbour.li.querySelector(".row-hide");
        (focusTarget || search).focus();
        if (gameCount) {
          gameCount.textContent = data.library_size;
        }
        setMessage("saved", section.dataset.hidden);
      },
    );
  }

  /* Toggle "completed": the row stays, struck through, and the pool counter drops or rises.
   * The tick is untouched on purpose. */
  function toggleCompleted(button) {
    var appid = Number(button.dataset.completeAppid);
    if (!appid) {
      return;
    }
    var done = button.getAttribute("aria-pressed") !== "true";
    rowAction(
      "/games/completed",
      done ? { complete: [appid] } : { uncomplete: [appid] },
      section.dataset.completedError,
      function () {
        button.setAttribute("aria-pressed", done ? "true" : "false");
        button.closest("li").classList.toggle("completed", done);
        setMessage(
          "saved",
          done
            ? section.dataset.completedSaved
            : section.dataset.uncompletedSaved,
        );
      },
    );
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
    if (form.closest && form.closest("dialog")) {
      return;
    } /* The dialog's own "Got it" form. */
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
