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
 * - All UI strings come from data-* attributes on the <section>, so text stays in the templates (translatable).
 */
(function () {
  "use strict";

  var section = document.querySelector(".library");
  var list = document.getElementById("library");
  var applyBtn = document.getElementById("apply-btn");
  var status = document.getElementById("apply-status");
  var poolCount = document.getElementById("pool-count");
  if (!section || !list || !applyBtn) {
    return;
  }

  var baseLabel = applyBtn.textContent.trim();
  var busy = false;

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

  /* Leaving with unapplied changes would silently discard them, so ask first. */
  window.addEventListener("beforeunload", function (event) {
    if (pendingBoxes().length) {
      event.preventDefault();
      event.returnValue =
        section.dataset.unsaved; /* Modern browsers show their own generic text. */
    }
  });

  /* Back/forward cache can restore the page with checkboxes already changed. */
  window.addEventListener("pageshow", refreshButton);
  refreshButton();
})();
