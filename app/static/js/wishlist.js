/*
 * The wishlist panel and its two buttons ("Fetch wishlist", "Next I'm buying"), next to the library (templates/index.html, routers/wishlist.py).
 *
 * What this script does, and does not:
 * - The panel is rendered by the server; this script only changes it after something the person did:
 *   a fetch (the list is read again from GET /wishlist and rebuilt), a tick, "Bought", "Next I'm buying".
 * - Ticks save BY THEMSELVES: changes are collected for a short moment and sent as one request (POST /wishlist/ticks), so ten quick clicks are one request,
 *   not ten (the endpoint has a per-minute limit).
 *   There is no Apply and no "unsaved" state to guard, unlike the library.
 *   A request that fails puts the boxes it carried back to what they were, and says so in a dialog.
 * - Every message is the one dialog #wishlist-dialog: a title and a sentence, both from the panel's data-* attributes (all text stays in the template),
 *   with {placeholders} filled in here.
 *   Names always go in as text (textContent), never as markup: a game's name is data from Steam.
 * - "Bought" asks the server to look at the library again.
 *   The answer is `bought: true` (the row goes away, and the page is reloaded so the new games show in the library list, unless the library has unapplied ticks:
 *   reloading would lose them, so the dialog says to press Apply first),
 *   or `bought: false` (nothing changes; the dialog says to double-check on Steam, because a purchase can take a moment to appear).
 * - The server's answers are matched by their `detail` code (the same words as in routers/wishlist.py); anything unknown is the generic error.
 *
 * The rows this script builds must stay the same as the ones templates/index.html renders (the wishlist_row macro).
 */
(function () {
  "use strict";

  var panel = document.getElementById("wishlist-panel");
  var list = document.getElementById("wishlist");
  var dialog = document.getElementById("wishlist-dialog");
  var fetchBtn = document.getElementById("wishlist-fetch");
  var pickBtn = document.getElementById("wishlist-pick");
  var countEl = document.getElementById("wishlist-count");
  var statusEl = document.getElementById("wishlist-status");
  var never = document.getElementById("wishlist-never");
  var none = document.getElementById("wishlist-none");
  if (!panel || !list || !dialog || !fetchBtn || !pickBtn) {
    return;
  }
  var text = panel.dataset;
  var dialogTitle = document.getElementById("wishlist-dialog-title");
  var dialogText = document.getElementById("wishlist-dialog-text");
  var busy = false;
  var reloadOnClose = false;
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
   * A browser without <dialog> gets a plain alert. */
  function say(title, message) {
    dialogTitle.textContent = title;
    dialogText.textContent = message;
    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      window.alert(title + "\n\n" + message);
      afterDialog();
    }
  }

  dialog.addEventListener("close", afterDialog);

  function rowFor(appid) {
    return list.querySelector('li[data-appid="' + appid + '"]');
  }

  function nameOf(li) {
    var span = li.querySelector(".wishlist-name");
    return span ? span.textContent : "";
  }

  /* "N on your wishlist, M ticked", and the right empty state. */
  function refreshSummary(fetched) {
    var rows = list.querySelectorAll("li[data-appid]");
    var ticked = list.querySelectorAll("input[type=checkbox]:checked").length;
    countEl.textContent = rows.length
      ? fill(text.countFormat, { total: rows.length, ticked: ticked })
      : "";
    list.hidden = rows.length === 0;
    if (fetched !== undefined) {
      never.hidden = fetched || rows.length > 0;
      none.hidden = !fetched || rows.length > 0;
    } else {
      never.hidden = never.hidden || rows.length > 0;
      none.hidden = none.hidden || rows.length > 0;
    }
  }

  /* The same row the server renders (the wishlist_row macro in index.html). */
  function buildRow(game) {
    var li = document.createElement("li");
    li.dataset.appid = String(game.appid);
    var label = document.createElement("label");
    var box = document.createElement("input");
    box.type = "checkbox";
    box.value = String(game.appid);
    box.setAttribute("autocomplete", "off");
    box.checked = game.ticked;
    box.defaultChecked = game.ticked;
    var name = document.createElement("span");
    name.className = "wishlist-name";
    name.textContent = game.name;
    label.appendChild(box);
    label.appendChild(name);
    li.appendChild(label);
    if (game.price) {
      var price = document.createElement("span");
      price.className = "wishlist-price";
      price.textContent = game.price;
      li.appendChild(price);
    }
    var bought = document.createElement("button");
    bought.type = "button";
    bought.className = "row-bought";
    bought.dataset.boughtAppid = String(game.appid);
    bought.title = list.dataset.boughtTitle || "I bought this game";
    bought.appendChild(
      document.createTextNode(list.dataset.boughtLabel || "Bought"),
    );
    var hidden = document.createElement("span");
    hidden.className = "visually-hidden";
    hidden.textContent = " " + game.name;
    bought.appendChild(hidden);
    li.appendChild(bought);
    return li;
  }

  function showGames(data) {
    var rows = data.games.map(buildRow);
    list.replaceChildren.apply(list, rows);
    refreshSummary(data.fetched_at !== null);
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
  function sayFailure(result, name) {
    var code =
      result.body && typeof result.body.detail === "string"
        ? result.body.detail
        : "";
    if (result.status === 401) {
      say(text.titleError, text.expired);
    } else if (code === "cooldown") {
      say(
        text.titleCooldown,
        fill(text.cooldown, { minutes: minutes(result.body) }),
      );
    } else if (code === "busy") {
      say(text.titleBusy, text.busy);
    } else if (code === "steam_unavailable") {
      say(text.titleUnavailable, text.steamUnavailable);
    } else if (code === "wishlist_unreadable") {
      say(text.titleUnreadable, text.wishlistUnreadable);
    } else if (result.status === 429) {
      say(text.titleError, text.rateLimited);
    } else {
      say(text.titleError, text.error);
    }
  }

  function setBusy(on) {
    busy = on;
    fetchBtn.disabled = on;
    pickBtn.disabled = on;
    list.querySelectorAll(".row-bought").forEach(function (button) {
      button.disabled = on;
    });
  }

  async function reloadList() {
    var result = await call("GET", "/wishlist");
    if (result.status === 200 && result.body) {
      showGames(result.body);
      return result.body;
    }
    return null;
  }

  async function fetchWishlist() {
    if (busy) {
      return;
    }
    await sendPendingTicks(); /* the server copy must hold the person's latest ticks before a fetch rewrites the list around them */
    setBusy(true);
    setStatus(text.fetching);
    var result = await call("POST", "/wishlist/fetch");
    if (result.status === 200 && result.body) {
      var data = await reloadList();
      setStatus(data ? text.updated : "");
      if (result.body.truncated) {
        say(
          text.titleTruncated,
          fill(text.truncated, { max: data ? data.max : result.body.count }),
        );
      }
    } else {
      setStatus("");
      sayFailure(result);
    }
    setBusy(false);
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
      say(
        text.titlePick,
        fill(priced ? text.pickResultPriced : text.pickResult, {
          name: result.body.name,
          price: result.body.price,
        }),
      );
    } else if (result.body && result.body.detail === "none_ticked") {
      say(text.titlePickNone, text.noneTicked);
    } else if (result.body && result.body.detail === "wishlist_empty") {
      say(text.titlePickEmpty, text.wishlistEmpty);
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
    setStatus(text.fetching);
    var result = await call("POST", "/wishlist/bought", { appid: appid });
    setStatus("");
    if (result.status === 200 && result.body && result.body.bought) {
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
      say(text.titleNotYet, fill(text.notYet, { name: name }));
    } else if (result.body && result.body.detail === "not_found") {
      await reloadList();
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

  /* ---- ticks ---- */

  /* Send what has been collected.
   * Resolves when the request is done, so a fetch or a pick can wait for it. */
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

  fetchBtn.addEventListener("click", fetchWishlist);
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
})();
