/*
 * Library checklist: lets the user tick/untick many games, then saves ALL pending changes in one request when "Apply" is pressed.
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
 * - Search only HIDES rows (li.hidden); it never changes ticks.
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
  var poolCount = document.getElementById("pool-count");
  if (
    !section ||
    !list ||
    !applyBtn ||
    !selectAllBtn ||
    !selectNoneBtn ||
    !search
  ) {
    return;
  }

  var baseLabel = applyBtn.textContent.trim();
  var selectAllLabel = selectAllBtn.textContent.trim();
  var selectNoneLabel = selectNoneBtn.textContent.trim();
  var busy = false;

  /* Rows and their lowercased names, computed once: filtering then needs no DOM reads, which keeps typing smooth with thousands of games. */
  var rows = Array.prototype.map.call(list.children, function (li) {
    return {
      li: li,
      box: li.querySelector("input[type=checkbox]"),
      text: li.textContent.trim().toLocaleLowerCase(),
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

  function setStatus(text, isError) {
    status.textContent = text;
    status.classList.toggle("is-error", Boolean(isError));
  }

  function refreshButton() {
    var count = pendingBoxes().length;
    applyBtn.textContent = count ? baseLabel + " (" + count + ")" : baseLabel;
    applyBtn.disabled = busy || count === 0;

    /* While a search is active the bulk buttons show how many rows they will affect. */
    var shown = visibleRows().length;
    selectAllBtn.textContent = query
      ? selectAllLabel + " (" + shown + ")"
      : selectAllLabel;
    selectNoneBtn.textContent = query
      ? selectNoneLabel + " (" + shown + ")"
      : selectNoneLabel;
    selectAllBtn.disabled = selectNoneBtn.disabled = shown === 0;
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
    setStatus("", false);
    refreshButton();
  }

  async function apply() {
    var changed = pendingBoxes();
    if (!changed.length || busy) {
      return;
    }

    busy = true;
    setStatus(section.dataset.saving, false);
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
        setStatus(
          response.status === 401
            ? section.dataset.expired
            : section.dataset.error,
          true,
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
      setStatus(section.dataset.saved, false);
    } catch (err) {
      setStatus(
        section.dataset.error,
        true,
      ); /* Network failure: changes stay pending so the user can retry. */
    } finally {
      busy = false;
      refreshButton();
    }
  }

  list.addEventListener("change", function () {
    setStatus("", false);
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

  /* Leaving with unapplied changes would silently discard them, so ask first. */
  window.addEventListener("beforeunload", function (event) {
    if (pendingBoxes().length) {
      event.preventDefault();
      event.returnValue =
        section.dataset.unsaved; /* Modern browsers show their own generic text. */
    }
  });

  /* Back/forward cache can restore the page with checkboxes already changed. */
  window.addEventListener(
    "pageshow",
    applyFilter,
  ); /* Also re-applies any search text the browser restored. */
  applyFilter();
})();
