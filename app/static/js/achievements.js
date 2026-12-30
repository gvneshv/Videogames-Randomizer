/*
 * Achievements on the main page: the strip of earned badges, the small dialog behind each one and the "Achievement unlocked" toast.
 *
 * The server decides everything (app/achievements/service.py); this script only draws it:
 *   GET  /achievements        the earned badges, after the server has awarded whatever the counters now add up to
 *   POST /achievements/seen   the toast for these badges has been shown, do not show it again
 *   POST /achievements/konami the Konami code was entered here (js/konami.js; the browser is the only place that can see the keys)
 *
 * When it reads: on page load, and a moment after any successful write the page makes with fetch (a pick, a folder, Apply, ...).
 * Wrapping window.fetch once here is deliberate: every script that changes something would otherwise have to remember to ask,
 * and the one that forgets would be the bug.
 * Pages that submit a plain form reload and so read on load.
 * Not counted: the script's own calls, and the game card's content-flags lookups (they change nothing the counters see).
 *
 * The dialog pages through the steps a person has already reached (`history` in the server's answer, oldest first):
 * a badge reached in one go (a first visit with a big library) would otherwise hide its earlier steps for good.
 * Only reached steps are offered, never a locked one.
 * Several badges that arrive together become ONE toast with their names: a queue of one toast per badge could run for half a minute.
 *
 * Text lives in data-* attributes on #achievements and #achievement-dialog in templates/index.html, so it can be translated there.
 * Pictures are one-colour PNGs drawn as a CSS mask (css/achievements.css), so --icon is set with the CSSOM, which the page's CSP allows.
 *
 * Konami claim from a page where nobody is signed in: konami.js leaves a note in localStorage under PENDING_KEY and this script sends it at the next signed-in load.
 * window.Achievements is how konami.js finds out that this script is here (that is, that someone is signed in).
 */
(function () {
  "use strict";

  var ICON_PATH = "/static/icons/icons8/";
  var PENDING_KEY = "konamiPending";
  var REFRESH_DELAY_MS = 600;
  var TOAST_MS = 6000;
  var TOAST_MANY_MS = 8000; /* a list takes longer to read */

  var section = document.getElementById("achievements");
  var grid = document.getElementById("achievement-grid");
  var dialog = document.getElementById("achievement-dialog");
  var toast = document.getElementById("toast");
  if (!section || !grid || !dialog) {
    return;
  }
  var text = section.dataset;

  var items = [];
  var announced =
    {}; /* key + step already queued for a toast in this page view */
  var queue = [];
  var toastBusy = false;
  var refreshTimer = null;
  var loading = false;
  var loadAgain = false;
  var konamiNote =
    ""; /* the "neon theme unlocked" line to add to the Konami toast */

  function fill(template, values) {
    return template.replace(/\{(\w+)\}/g, function (match, name) {
      return name in values ? values[name] : match;
    });
  }

  function stepText(item) {
    return fill(text.step, { n: item.tier, total: item.tiers });
  }

  function makeTile(item, interactive) {
    var button = document.createElement(interactive ? "button" : "span");
    button.className = "achievement";
    button.dataset.level = item.level;
    var picture = document.createElement("span");
    picture.className = "achievement-icon";
    picture.setAttribute("aria-hidden", "true");
    picture.style.setProperty(
      "--icon",
      'url("' + ICON_PATH + item.icon + '.png")',
    );
    button.appendChild(picture);
    return button;
  }

  function label(item) {
    return item.tiers > 1 ? item.name + " (" + stepText(item) + ")" : item.name;
  }

  function render() {
    grid.textContent = "";
    items.forEach(function (item) {
      var entry = document.createElement("li");
      var tile = makeTile(item, true);
      tile.type = "button";
      tile.title = label(item);
      tile.setAttribute("aria-label", label(item));
      tile.dataset.key = item.key;
      tile.addEventListener("click", function () {
        openDialog(item);
      });
      entry.appendChild(tile);
      grid.appendChild(entry);
    });
    /* Nothing earned yet: no empty frame.
       A locked badge is not shown either, so the jokes stay a surprise. */
    section.hidden = items.length === 0;
  }

  /* The badge the dialog shows and which of its reached steps (an index into item.history; the last one is the current step). */
  var shown = null;
  var position = 0;

  function openDialog(item) {
    shown = item;
    position = item.history.length - 1;
    showStep();
    if (typeof dialog.showModal === "function" && !dialog.open) {
      dialog.showModal();
    }
  }

  function showStep() {
    var item = shown;
    var entry = item.history[position];
    var latest = position === item.history.length - 1;
    var tile = document.getElementById("achievement-dialog-tile");
    tile.textContent = "";
    tile.appendChild(makeTile(entry, false));
    document.getElementById("achievement-dialog-title").textContent =
      entry.name;
    document.getElementById("achievement-dialog-text").textContent = entry.text;

    var step = document.getElementById("achievement-dialog-step");
    step.hidden = item.tiers < 2;
    var stepLabel = stepText({ tier: entry.tier, tiers: item.tiers });
    step.textContent =
      latest && item.top ? stepLabel + ". " + text.top : stepLabel;

    var date = document.getElementById("achievement-dialog-date");
    var when = new Date(entry.earned_at);
    date.hidden = isNaN(when.getTime());
    if (!date.hidden) {
      date.textContent = fill(text.unlocked, {
        date: when.toLocaleString(undefined, {
          dateStyle: "medium",
          timeStyle: "short",
        }),
      });
    }

    /* Arrows only where there is somewhere to go.
       A button that goes away under the finger takes the focus with it, so the focus moves to Close. */
    setArrow("achievement-dialog-earlier", position > 0);
    setArrow("achievement-dialog-later", !latest);

    /* Progress toward the NEXT step only, and only on the current step: a one-step badge, the top step and an earlier step have none. */
    var next = document.getElementById("achievement-dialog-next");
    var bar = document.getElementById("achievement-dialog-bar");
    var progress = latest ? item.progress : null;
    next.hidden = bar.hidden = !progress;
    dialog.dataset.level = entry.level;
    bar.dataset.level = entry.level;
    if (progress) {
      var percent = Math.max(
        0,
        Math.min(100, Math.round((progress.current / progress.next_at) * 100)),
      );
      next.textContent = fill(text.next, {
        next: progress.next_at,
        unit: progress.unit,
        current: progress.current,
      });
      bar.setAttribute("aria-valuenow", String(progress.current));
      bar.setAttribute("aria-valuemax", String(progress.next_at));
      bar.firstElementChild.style.setProperty("--progress", percent + "%");
    }
  }

  function setArrow(id, available) {
    var arrow = document.getElementById(id);
    if (!available && document.activeElement === arrow) {
      document.getElementById("achievement-dialog-close").focus();
    }
    arrow.disabled = !available;
  }

  function go(direction) {
    var target = position + direction;
    if (shown && target >= 0 && target < shown.history.length) {
      position = target;
      showStep();
    }
  }

  document
    .getElementById("achievement-dialog-earlier")
    .addEventListener("click", function () {
      go(-1);
    });
  document
    .getElementById("achievement-dialog-later")
    .addEventListener("click", function () {
      go(1);
    });
  dialog.addEventListener("keydown", function (event) {
    if (event.key === "ArrowLeft") {
      go(-1);
    } else if (event.key === "ArrowRight") {
      go(1);
    }
  });

  document
    .getElementById("achievement-dialog-close")
    .addEventListener("click", function () {
      dialog.close();
    });

  /* Clicking the dimmed area closes the dialog, like Esc and the button do.
   * The press must start outside too, so that dragging a text selection out of the dialog does not close it (same rule as js/open-dialog.js). */
  var pressedOutside = false;
  function isOutside(event) {
    var box = dialog.getBoundingClientRect();
    return (
      event.clientX < box.left ||
      event.clientX > box.right ||
      event.clientY < box.top ||
      event.clientY > box.bottom
    );
  }
  dialog.addEventListener("pointerdown", function (event) {
    pressedOutside = event.target === dialog && isOutside(event);
  });
  dialog.addEventListener("click", function (event) {
    if (pressedOutside && event.target === dialog && isOutside(event)) {
      dialog.close();
    }
    pressedOutside = false;
  });

  /* ---- the toast: one at a time, in the order earned ---- */

  function showNextToast() {
    if (!toast || toastBusy || queue.length === 0) {
      return;
    }
    var batch = queue.shift();
    toastBusy = true;
    toast.textContent = "";
    var title = document.createElement("span");
    title.className = "toast-title";
    var name = document.createElement("strong");
    name.className = "toast-name";
    var body = document.createElement("span");
    body.className = "toast-text";
    if (batch.length === 1) {
      title.textContent = text.toastTitle;
      name.textContent = batch[0].name;
      body.textContent = batch[0].text;
    } else {
      title.textContent = text.toastManyTitle;
      name.textContent = fill(text.toastMany, { n: batch.length });
      body.textContent = batch
        .map(function (item) {
          return item.name;
        })
        .join(", ");
    }
    toast.append(title, name, body);
    if (konamiNote && batch.some(isKonami)) {
      var note = document.createElement("span");
      note.className = "toast-text";
      note.textContent = konamiNote;
      toast.appendChild(note);
      konamiNote = "";
    }
    toast.hidden = false;
    setTimeout(
      function () {
        toast.hidden = true;
        toastBusy = false;
        showNextToast();
      },
      batch.length > 1 ? TOAST_MANY_MS : TOAST_MS,
    );
  }

  function isKonami(item) {
    return item.key === "konami";
  }

  function announce(fresh) {
    var batch = [];
    fresh.forEach(function (item) {
      var id = item.key + ":" + item.tier;
      if (!announced[id]) {
        announced[id] = true;
        batch.push(item);
      }
    });
    if (batch.length === 0) {
      return;
    }
    /* One toast for everything that arrived together, not one after another. */
    queue.push(batch);
    showNextToast();
    /* Marked as seen as soon as the notice is queued, not when it has faded: a reload in between must not show it twice. */
    post("/achievements/seen", {
      keys: batch.map(function (item) {
        return item.key;
      }),
    });
  }

  /* ---- talking to the server ---- */

  function post(path, body) {
    return originalFetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    }).catch(function () {
      return null;
    });
  }

  async function load() {
    if (loading) {
      loadAgain = true;
      return;
    }
    loading = true;
    try {
      var response = await originalFetch("/achievements", {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      if (response.ok) {
        items = (await response.json()).achievements || [];
        render();
        /* The Konami achievement belongs to the account, the neon theme to the browser: after a cleared cache or on another device,
         * the account still has the achievement, so the theme is handed back (without switching to it). */
        if (window.AppTheme && items.some(isKonami)) {
          window.AppTheme.grant("neon");
        }
        announce(
          items.filter(function (item) {
            return item.new;
          }),
        );
      }
    } catch (error) {
      /* Offline or the server is busy: the strip simply keeps what it had. */
    }
    loading = false;
    if (loadAgain) {
      loadAgain = false;
      load();
    }
  }

  function loadSoon() {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(load, REFRESH_DELAY_MS);
  }

  var originalFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    var promise = originalFetch(input, init);
    try {
      var request = typeof input === "object" && input ? input : null;
      var method = String(
        (init && init.method) || (request && request.method) || "GET",
      ).toUpperCase();
      var url = new URL(request ? request.url : String(input), location.href);
      var skipped =
        url.pathname.indexOf("/achievements") === 0 ||
        /\/content-flags$/.test(url.pathname);
      if (method !== "GET" && url.origin === location.origin && !skipped) {
        promise.then(
          function (response) {
            if (response && response.ok) {
              loadSoon();
            }
          },
          function () {},
        );
      }
    } catch (error) {
      /* A request this wrapper cannot read is simply not watched. */
    }
    return promise;
  };

  function claimKonami(note) {
    konamiNote = note || "";
    return post("/achievements/konami").then(function (response) {
      if (response && response.ok) {
        load();
      } else {
        rememberKonami();
      }
    });
  }

  function rememberKonami() {
    try {
      localStorage.setItem(PENDING_KEY, "1");
    } catch (error) {
      /* Storage blocked: the claim is lost, which only costs a joke badge. */
    }
  }

  window.Achievements = { claimKonami: claimKonami };

  var pending = false;
  try {
    pending = localStorage.getItem(PENDING_KEY) === "1";
  } catch (error) {
    pending = false;
  }
  if (pending) {
    post("/achievements/konami").then(function (response) {
      if (response && response.ok) {
        try {
          localStorage.removeItem(PENDING_KEY);
        } catch (error) {
          /* Nothing to do: the next load asks again, and a second claim changes nothing. */
        }
      }
      load();
    });
  } else {
    load();
  }
})();
