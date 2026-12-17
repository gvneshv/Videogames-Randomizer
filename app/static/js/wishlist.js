/*
 * What the buttons on the index page do: the two "pick" buttons ("Pick a game for me" for the library, "Next I'm buying" for the wishlist),
 * the wishlist panel's ticks and its "Bought" buttons (templates/index.html, routers/pages.py, routers/wishlist.py).
 * "Fetch my games" is not here: it is a plain form that fetches the library and the wishlist together (routers/library.py) and reloads the page.
 *
 * What this script does, and does not:
 * - The wishlist panel is rendered by the server (so it lists the games before any script runs):
 *   this script only changes it after something the person did, a tick or "Bought".
 * - The sort buttons only reorder the rows already on the page (no request).
 *   One sort at a time, each press of the active button turns it round,
 *   games without a value (a price, a sale, a date) stay at the bottom both ways, and nothing is remembered.
 *   Until the person presses a sort button the list is shown by the "Sale" button's order (biggest discount first)
 *   whenever any game is on sale (and alphabetically when none is),
 *   which is also applied again once fresh prices arrive, so a sale that was not known at page load still brings its games to the top.
 * - When the server marked the list as holding old prices (data-prices-stale), the script asks for fresh ones once (POST /wishlist/prices)
 *   and updates the price and sale of each row in place.
 *   It is silent either way: if it fails, the old prices stay.
 * - Ticks save BY THEMSELVES: changes are collected for a short moment and sent as one request (POST /wishlist/ticks), so ten quick clicks are one request,
 *   not ten (the endpoint has a per-minute limit).
 *   There is no Apply and no "unsaved" state to guard, unlike the library.
 *   A request that fails puts the boxes it carried back to what they were, and says so in a dialog.
 * - Every message is the one dialog #action-dialog: a title and a sentence, from the data-* attributes of the main panel (#main-actions) and of the wishlist panel
 *   (all text stays in the template, and the two sets of names never overlap), with {placeholders} filled in here.
 *   A pick shows a "Pick again" button, and an answer of "nothing fetched yet" shows a "Fetch my games" button.
 *   Names always go in as text (textContent), never as markup: a game's name is data from Steam.
 * - "Pick a game for me" picks from what the SERVER holds as ticked,
 *   so with unapplied ticks in the library it asks the person to press Apply first instead of picking a game they have just unticked.
 *   While the Folders panel is on screen it picks only from the folders that are open (each shows "active"):
 *   their ids are sent, and the server keeps the games that are in any of them (and still ticked and not completed).
 *   With the library panel on screen, or no folder open, it picks from the whole library as before.
 * - "Bought" asks the server to look at the library again.
 *   The answer is `bought: true` (the row goes away, and the page is reloaded so the new games show in the library list, unless the library has unapplied ticks:
 *   reloading would lose them, so the dialog says to press Apply first),
 *   or `bought: false` (nothing changes, and the dialog says to double-check on Steam, because a purchase can take a moment to appear).
 * - The server's answers are matched by their `detail` code (the same words as in routers/pages.py and routers/wishlist.py), and anything unknown is the generic error.
 */
(function () {
  "use strict";

  var panel = document.getElementById("wishlist-panel");
  var actions = document.getElementById("main-actions");
  var list = document.getElementById("wishlist");
  var dialog = document.getElementById("action-dialog");
  var libraryPickBtn = document.getElementById("library-pick");
  var pickBtn = document.getElementById("wishlist-pick");
  var countEl = document.getElementById("wishlist-count");
  var statusEl = document.getElementById("wishlist-status");
  var never = document.getElementById("wishlist-never");
  var none = document.getElementById("wishlist-none");
  var search = document.getElementById("wishlist-search");
  var noMatches = document.getElementById("wishlist-no-matches");
  var sortBar = document.getElementById("wishlist-sort");
  if (!panel || !actions || !list || !dialog || !libraryPickBtn || !pickBtn) {
    return;
  }
  var text = Object.assign({}, actions.dataset, panel.dataset);
  var dialogTitle = document.getElementById("action-dialog-title");
  var dialogText = document.getElementById("action-dialog-text");
  var againBtn = document.getElementById("action-dialog-again");
  var fetchForm = document.getElementById("action-dialog-fetch");
  var busy = false;
  var reloadOnClose = false;
  /* What "Pick again" does, for the dialog that is open (null when it has no such button). */
  var again = null;
  /* How long ticks are collected before they are sent. */
  var TICK_DELAY_MS = 600;
  /* appid -> the state to save (true = ticked). */
  var pendingTicks = new Map();
  var tickTimer = null;

  function fill(template, values) {
    return template.replace(/\{(\w+)\}/g, function (whole, key) {
      return Object.prototype.hasOwnProperty.call(values, key)
        ? String(values[key])
        : whole;
    });
  }

  function setStatus(message) {
    statusEl.textContent = message;
  }

  /* After "Got it" (or after the alert, in a browser without <dialog>): reload the page if a "Bought" asked for it. */
  function afterDialog() {
    if (reloadOnClose) {
      reloadOnClose = false;
      window.location.reload();
    }
  }

  /* One dialog for everything.
   * `options.again` is a function that picks once more (it shows "Pick again"), `options.fetch` shows "Fetch my games".
   * A browser without <dialog> gets a plain alert, and no extra buttons: the page's own buttons are right there. */
  function say(title, message, options) {
    options = options || {};
    dialogTitle.textContent = title;
    dialogText.textContent = message;
    again = options.again || null;
    againBtn.hidden = !again;
    fetchForm.hidden = !options.fetch;
    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      window.alert(title + "\n\n" + message);
      afterDialog();
    }
  }

  dialog.addEventListener("close", afterDialog);

  /* The button is in the dialog, so the dialog is closed first and the pick starts from a clean page. */
  againBtn.addEventListener("click", function () {
    var pickAgain = again;
    dialog.close();
    if (pickAgain) {
      pickAgain();
    }
  });

  function rowFor(appid) {
    return list.querySelector('li[data-appid="' + appid + '"]');
  }

  function nameOf(li) {
    var span = li.querySelector(".wishlist-name");
    return span ? span.textContent : "";
  }

  /* The search box only HIDES rows whose name does not contain what was typed (case-insensitive);
   * the count, the ticks and "Next I'm buying" keep working on the whole wishlist, exactly like the library's search.
   * It runs again after every change of the list, so a row removed by "Bought" cannot leave a stale "no matches". */
  function applySearch() {
    if (!search || !noMatches) {
      return;
    }
    var query = search.value.trim().toLocaleLowerCase();
    var rows = list.querySelectorAll("li[data-appid]");
    var shown = 0;
    rows.forEach(function (li) {
      var match =
        !query || nameOf(li).toLocaleLowerCase().indexOf(query) !== -1;
      li.hidden = !match;
      shown += match ? 1 : 0;
    });
    /* The field sits in a .search-box (with its clear button): the box is what hides. */
    search.closest(".search-box").hidden = rows.length === 0;
    noMatches.hidden = rows.length === 0 || shown > 0;
  }
  if (search) {
    search.addEventListener("input", applySearch);
  }

  /* ---- sorting ---- */

  var sortButtons = sortBar
    ? Array.prototype.slice.call(sortBar.querySelectorAll("button[data-sort]"))
    : [];

  /* True once the person has pressed a sort button: from then on the default below never touches the order. */
  var sortChosen = false;

  /* The number a row is sorted by, or null when it has none (no price, no running sale, no date). */
  function sortValue(li, key) {
    if (key === "name") {
      return Number(li.dataset.order);
    }
    return li.dataset[key] ? Number(li.dataset[key]) : null;
  }

  /* Reorders the rows.
   * Equal values, and the rows with no value (always last), stay alphabetical. */
  function sortRows(key, direction) {
    var sign = direction === "desc" ? -1 : 1;
    Array.from(list.querySelectorAll("li[data-appid]"))
      .sort(function (a, b) {
        var x = sortValue(a, key);
        var y = sortValue(b, key);
        if (x === null || y === null) {
          if (x !== y) {
            return x === null ? 1 : -1;
          }
        } else if (x !== y) {
          return sign * (x - y);
        }
        return Number(a.dataset.order) - Number(b.dataset.order);
      })
      .forEach(function (li) {
        list.appendChild(li);
      });
    list.scrollTop = 0;
  }

  /* The bar shows while there are rows; a button with nothing to sort by is disabled and says why.
   * It runs after every change of the list, because "Bought" can take away the only priced or discounted game. */
  function refreshSortButtons() {
    if (!sortBar) {
      return;
    }
    var rows = Array.from(list.querySelectorAll("li[data-appid]"));
    sortBar.hidden = rows.length === 0;
    sortButtons.forEach(function (button) {
      var key = button.dataset.sort;
      var usable = rows.some(function (li) {
        return sortValue(li, key) !== null;
      });
      var direction = button.dataset.direction;
      button.disabled = !usable;
      button.setAttribute("aria-pressed", String(usable && !!direction));
      var label = !usable
        ? button.dataset.unavailable || ""
        : direction === "desc"
          ? button.dataset.labelDesc
          : direction
            ? button.dataset.labelAsc
            : "";
      if (label) {
        button.title = label;
      } else {
        button.removeAttribute("title");
      }
    });
  }

  /* The order the list starts in: the biggest discount first, when some game is on sale.
   * Without a sale there is nothing to rank, so the server's alphabetical order stays. */
  function applyDefaultSort() {
    if (sortChosen) {
      return;
    }
    var button = sortButtons.filter(function (b) {
      return b.dataset.sort === "off";
    })[0];
    var onSale =
      button &&
      Array.from(list.querySelectorAll("li[data-appid]")).some(function (li) {
        return sortValue(li, "off") !== null;
      });
    if (!onSale) {
      return;
    }
    sortButtons.forEach(function (other) {
      delete other.dataset.direction;
    });
    button.dataset.direction = button.dataset.first;
    var scrolled = list.scrollTop;
    sortRows("off", button.dataset.direction);
    list.scrollTop = scrolled;
    refreshSortButtons();
  }

  if (sortBar) {
    sortBar.addEventListener("click", function (event) {
      var button = event.target.closest("button[data-sort]");
      if (!button || button.disabled) {
        return;
      }
      sortChosen = true;
      var current = button.dataset.direction;
      var direction = !current
        ? button.dataset.first
        : current === "asc"
          ? "desc"
          : "asc";
      sortButtons.forEach(function (other) {
        delete other.dataset.direction;
      });
      button.dataset.direction = direction;
      sortRows(button.dataset.sort, direction);
      refreshSortButtons();
    });
  }

  /* "N on your wishlist, M ticked", and the right empty state. */
  function refreshSummary(fetched) {
    var rows = list.querySelectorAll("li[data-appid]");
    var ticked = list.querySelectorAll("input[type=checkbox]:checked").length;
    /* The two numbers of the sentence roll like the library's counters when js/motion.js is there. */
    var summary = rows.length
      ? fill(text.countFormat, {
          total: rows.length,
          ticked: String(ticked).padStart(String(rows.length).length, "0"),
        })
      : "";
    if (window.Motion && summary) {
      window.Motion.odometer(countEl, summary);
    } else {
      countEl._odo =
        null; /* forget the rolled digits: the next number starts from a fresh render */
      countEl.textContent = summary;
    }
    list.hidden = rows.length === 0;
    refreshSortButtons();
    applySearch();
    if (fetched !== undefined) {
      never.hidden = fetched || rows.length > 0;
      none.hidden = !fetched || rows.length > 0;
    } else {
      never.hidden = never.hidden || rows.length > 0;
      none.hidden = none.hidden || rows.length > 0;
    }
  }

  /* ---- talking to the server ---- */

  /* POST (or GET) JSON.
   * Resolves to {status, body}; a network failure resolves to {status: 0}. */
  async function call(method, url, payload) {
    try {
      var response = await fetch(url, {
        method: method,
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: payload === undefined ? undefined : JSON.stringify(payload),
      });
      var body = null;
      try {
        body = await response.json();
      } catch (err) {
        body = null;
      }
      return { status: response.status, body: body };
    } catch (err) {
      return { status: 0, body: null };
    }
  }

  function minutes(body) {
    return Math.max(1, Math.ceil(((body && body.retry_after) || 60) / 60));
  }

  /* The dialog for a failed request: by the server's code where it has one, else by the status. */
  function sayFailure(result) {
    var code =
      result.body && typeof result.body.detail === "string"
        ? result.body.detail
        : "";
    if (result.status === 401) {
      say(text.titleError, text.expired);
    } else if (code === "busy") {
      say(text.titleBusy, text.busy);
    } else if (code === "steam_unavailable") {
      say(text.titleUnavailable, text.steamUnavailable);
    } else if (result.status === 429) {
      say(text.titleError, text.rateLimited);
    } else {
      say(text.titleError, text.error);
    }
  }

  function setBusy(on) {
    busy = on;
    libraryPickBtn.disabled = on;
    pickBtn.disabled = on;
    list.querySelectorAll(".row-bought").forEach(function (button) {
      button.disabled = on;
    });
  }

  /* Offers a pick to the game card (static/js/game-card.js), which shows the picked game with its cover, ratings and screenshots.
   * True when the card took it (it cancels the event), false when there is no card and the plain dialog must say it. */
  function showInCard(mode, appid, name, pickAgain) {
    return !document.dispatchEvent(
      new CustomEvent("gamecard:pick", {
        cancelable: true,
        detail: { mode: mode, appid: appid, name: name, again: pickAgain },
      }),
    );
  }

  async function pickNext() {
    if (busy) {
      return;
    }
    await sendPendingTicks(); /* the pick must see the ticks the person is looking at */
    setBusy(true);
    var result = await call("POST", "/wishlist/pick");
    if (result.status === 200 && result.body) {
      var priced =
        result.body.price !== null && result.body.price !== undefined;
      if (!showInCard("buy", result.body.appid, result.body.name, pickNext)) {
        say(
          text.titlePick,
          fill(priced ? text.pickResultPriced : text.pickResult, {
            name: result.body.name,
            price: result.body.price,
          }),
          { again: pickNext },
        );
      }
    } else if (result.body && result.body.detail === "none_ticked") {
      say(text.titlePickNone, text.noneTicked);
    } else if (result.body && result.body.detail === "wishlist_empty") {
      say(text.titlePickEmpty, text.wishlistEmpty, { fetch: true });
    } else {
      sayFailure(result);
    }
    setBusy(false);
  }

  /* The Apply button of the library, if this page has one: enabled means "unapplied ticks". */
  function libraryHasUnappliedTicks() {
    var apply = document.getElementById("apply-btn");
    return !!apply && !apply.disabled;
  }

  /* The folders "Pick a game for me" is limited to: the open ones, but only while the Folders panel is the one on screen.
   * (With the library panel showing, the person is looking at the whole library, and an open folder is not a choice they are making.)
   * The rows are folders.js's; the server does the filtering and checks that every id is the person's. */
  function activeFolderIds() {
    var body = document.getElementById("folders-body");
    if (!body || body.hidden) {
      return [];
    }
    return Array.prototype.map.call(
      body.querySelectorAll("#folder-list > li.is-open[data-folder-id]"),
      function (row) {
        return Number(row.dataset.folderId);
      },
    );
  }

  /* "Pick a game for me": one game from the library, or from the open folders, shown in the dialog. */
  async function pickLibrary() {
    if (busy) {
      return;
    }
    if (libraryHasUnappliedTicks()) {
      say(text.titleApplyFirst, text.applyFirst);
      return;
    }
    setBusy(true);
    var folderIds = activeFolderIds();
    var result = await call(
      "POST",
      "/randomize",
      folderIds.length ? { folder_ids: folderIds } : undefined,
    );
    if (result.status === 200 && result.body && result.body.name) {
      if (
        !showInCard("play", result.body.appid, result.body.name, pickLibrary)
      ) {
        say(text.titlePlaying, result.body.name, { again: pickLibrary });
      }
    } else if (
      result.status === 409 &&
      result.body &&
      result.body.detail === "locked_in"
    ) {
      /* "Lock me in": the person promised to finish these games first.
       * Names go in as text, like every game name. */
      say(
        text.titleLockedIn,
        fill(text.lockedIn, { game: (result.body.games || []).join('", "') }),
      );
    } else if (result.body && result.body.detail === "none_included") {
      say(text.titleNoneIncluded, text.noneIncluded);
    } else if (result.body && result.body.detail === "folder_none_included") {
      say(text.titleNoneIncluded, text.noneInFolders);
    } else if (result.body && result.body.detail === "folder_not_found") {
      /* A folder that was open is gone (deleted in another tab).
       * folders.js reads its folders again when the panel is shown, so ask it to by a custom event. */
      document.dispatchEvent(new CustomEvent("folders:stale"));
      say(text.titleError, text.folderGone);
    } else if (result.body && result.body.detail === "no_games") {
      say(text.titleNoGames, text.noGames, { fetch: true });
    } else {
      sayFailure(result);
    }
    setBusy(false);
  }

  async function bought(button) {
    if (busy) {
      return;
    }
    var appid = Number(button.dataset.boughtAppid);
    var li = button.closest("li");
    if (!appid || !li) {
      return;
    }
    var name = nameOf(li);
    setBusy(true);
    setStatus(text.checking);
    var result = await call("POST", "/wishlist/bought", { appid: appid });
    setStatus("");
    if (result.status === 200 && result.body && result.body.bought) {
      /* The row plays the short sequence of a bought game (js/motion.js) before it goes; the buttons stay disabled meanwhile (setBusy). */
      if (window.Motion) {
        await window.Motion.completeSequence(li, "bought");
      }
      li.remove();
      refreshSummary();
      var message = fill(text.bought, { name: name });
      if (result.body.hidden) {
        message += " " + fill(text.boughtHid, { count: result.body.hidden });
      }
      var pending = libraryHasUnappliedTicks();
      message += " " + (pending ? text.boughtApply : text.boughtReload);
      reloadOnClose = !pending;
      say(text.titleBought, message);
    } else if (result.status === 200 && result.body) {
      /* Steam says it is not bought yet: the row tilts and goes red for a moment, then the dialog explains. */
      if (window.Motion) {
        await window.Motion.refuse(li);
      }
      say(text.titleNotYet, fill(text.notYet, { name: name }));
    } else if (result.body && result.body.detail === "not_found") {
      /* Not on the wishlist any more (it was fetched again in another tab, say): the row is stale, so drop it. */
      li.remove();
      refreshSummary();
      say(text.titleError, text.notFound);
    } else if (result.body && result.body.detail === "cooldown") {
      say(
        text.titleBoughtCooldown,
        fill(text.boughtCooldown, {
          name: name,
          minutes: minutes(result.body),
        }),
      );
    } else {
      sayFailure(result);
    }
    setBusy(false);
  }

  /* ---- prices ---- */

  /* Gives the row's `.wishlist-price` / `.wishlist-sale` element the text, adding it from the <template> or removing it as needed,
   * so a refreshed row looks exactly like one the server rendered (and game-card.js reads it the same way).
   * Returns the element, or null. */
  function pricePart(li, kind, content) {
    var element = li.querySelector(".wishlist-" + kind);
    if (!content) {
      if (element) {
        element.remove();
      }
      return null;
    }
    if (!element) {
      var template = document.getElementById("wishlist-part-template");
      element = template.content.firstElementChild.cloneNode(true);
      element.className = "wishlist-" + kind;
      /* Order in the row: name, sale, price, "Bought". */
      li.insertBefore(
        element,
        (kind === "sale" && li.querySelector(".wishlist-price")) ||
          li.querySelector(".row-bought"),
      );
    }
    element.textContent = content;
    return element;
  }

  function showPrice(li, game) {
    var sale = pricePart(li, "sale", game.sale);
    var price = pricePart(li, "price", game.price);
    if (sale) {
      sale.title = game.sale_title;
      sale.dataset.original = game.sale_original;
      sale.dataset.ends = game.sale_ends || "";
    }
    if (price) {
      price.classList.toggle("on-sale", !!sale);
    }
    li.dataset.cents = game.cents === null ? "" : String(game.cents);
    li.dataset.off = game.off ? String(game.off) : "";
  }

  async function refreshPrices() {
    var result = await call("POST", "/wishlist/prices");
    if (result.status !== 200 || !result.body) {
      return;
    }
    result.body.games.forEach(function (game) {
      var li = rowFor(game.appid);
      if (li) {
        showPrice(li, game);
      }
    });
    /* A sort by price or sale made meanwhile was made on the old numbers: apply it again, without moving the list under the person. */
    var active = sortButtons.filter(function (button) {
      return button.dataset.direction;
    })[0];
    if (active) {
      var scrolled = list.scrollTop;
      sortRows(active.dataset.sort, active.dataset.direction);
      list.scrollTop = scrolled;
    }
    applyDefaultSort();
    refreshSortButtons();
  }

  /* ---- ticks ---- */

  /* Send what has been collected.
   * Resolves when the request is done, so a pick can wait for it. */
  async function sendPendingTicks() {
    if (tickTimer !== null) {
      window.clearTimeout(tickTimer);
      tickTimer = null;
    }
    if (pendingTicks.size === 0) {
      return;
    }
    var sent = pendingTicks;
    pendingTicks = new Map();
    var tick = [];
    var untick = [];
    sent.forEach(function (state, appid) {
      (state ? tick : untick).push(appid);
    });
    var result = await call("POST", "/wishlist/ticks", {
      tick: tick,
      untick: untick,
    });
    if (result.status === 200) {
      /* What the boxes show is now what the server holds. */
      sent.forEach(function (state, appid) {
        var li = rowFor(appid);
        var box = li && li.querySelector("input[type=checkbox]");
        if (box) {
          box.defaultChecked = state;
        }
      });
      return;
    }
    /* Put the boxes back, unless the person has changed them again since (then those changes are queued and the box stays as they left it). */
    sent.forEach(function (state, appid) {
      if (pendingTicks.has(appid)) {
        return;
      }
      var li = rowFor(appid);
      var box = li && li.querySelector("input[type=checkbox]");
      if (box) {
        box.checked = box.defaultChecked;
      }
    });
    refreshSummary();
    if (result.status === 401) {
      say(text.titleError, text.expired);
    } else if (result.status === 429) {
      say(text.titleError, text.rateLimited);
    } else {
      say(text.titleError, text.tickError);
    }
  }

  list.addEventListener("change", function (event) {
    var box = event.target;
    if (!box || box.type !== "checkbox") {
      return;
    }
    pendingTicks.set(Number(box.value), box.checked);
    refreshSummary();
    if (tickTimer !== null) {
      window.clearTimeout(tickTimer);
    }
    tickTimer = window.setTimeout(sendPendingTicks, TICK_DELAY_MS);
  });

  list.addEventListener("click", function (event) {
    var target = event.target;
    var button =
      target && target.closest ? target.closest(".row-bought") : null;
    if (button) {
      bought(button);
    }
  });

  libraryPickBtn.addEventListener("click", pickLibrary);
  pickBtn.addEventListener("click", pickNext);

  /* Ticks still waiting for their moment when the person leaves: send them now (best effort; a page being closed cannot be waited for). */
  window.addEventListener("pagehide", function () {
    if (pendingTicks.size === 0) {
      return;
    }
    var tick = [];
    var untick = [];
    pendingTicks.forEach(function (state, appid) {
      (state ? tick : untick).push(appid);
    });
    try {
      fetch("/wishlist/ticks", {
        method: "POST",
        credentials: "same-origin",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tick: tick, untick: untick }),
      });
    } catch (err) {
      /* Nothing more can be done. */
    }
  });
  refreshSummary();
  applyDefaultSort();
  if (list.dataset.pricesStale !== undefined) {
    refreshPrices();
  }
})();
