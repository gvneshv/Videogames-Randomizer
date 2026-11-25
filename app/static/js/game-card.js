/*
 * The game card: a pop-up that opens when a game's NAME is clicked, in the library and in the wishlist.
 * (templates/index.html: the `game-name` spans and the `game-card-dialog`; css: `.game-name` and `.card-links` in library.css.)
 *
 * What it shows is only what the page already holds, so opening it costs no request:
 * - the name, and one line about where the game stands (library: in the random pool / unticked / completed, from the SAVED tick;
 *   wishlist: whether it is a candidate for "Next I'm buying", and its store price when the server gave one),
 * - links to pages ABOUT the game on other sites.
 *   They are only links: nothing is loaded from those sites, and a visit starts only when the person follows one.
 *   The addresses are built from the appid here (STORE_PAGES), so a name never ends up inside an address.
 * Every string the person reads comes from `data-*` attributes on the dialog (the project keeps all text in the template).
 * A name is always put in with textContent, never as markup.
 *
 * Clicking the name does not tick the game (the name sits inside the row's <label>, so the click is cancelled here);
 * clicking anywhere else on the row still does.
 * The name is a button for the keyboard (role, tabindex, Enter and Space).
 * Works without further setup for any `.game-name` on the page; without script the name is plain text and the row behaves as before.
 */
(function () {
  "use strict";

  var dialog = document.getElementById("game-card-dialog");
  if (!dialog) {
    return;
  }
  var text = dialog.dataset;
  var title = document.getElementById("game-card-title");
  var status = document.getElementById("game-card-status");
  var price = document.getElementById("game-card-price");
  var links = document.getElementById("game-card-links");
  var closeBtn = document.getElementById("game-card-close");

  /* Pages about a game, by appid. `label` names the data-* attribute that holds the visible text.
   * The PCGamingWiki address is its "find by Steam appid" redirect (not checked from here, see docs/ARCHITECTURE.md). */
  var STORE_PAGES = [
    { label: "linkStore", url: "https://store.steampowered.com/app/{appid}/" },
    { label: "linkSteamdb", url: "https://steamdb.info/app/{appid}/" },
    {
      label: "linkPcgw",
      url: "https://www.pcgamingwiki.com/api/appid.php?appid={appid}",
    },
    { label: "linkProtondb", url: "https://www.protondb.com/app/{appid}" },
  ];

  function fill(template, values) {
    return template.replace(/\{(\w+)\}/g, function (whole, key) {
      return key in values ? values[key] : whole;
    });
  }

  /* One line about the game, from the row that was clicked. */
  function describe(li) {
    var box = li.querySelector("input[type=checkbox]");
    if (li.closest("#wishlist-panel")) {
      return box && box.checked ? text.wishlistTicked : text.wishlistUnticked;
    }
    if (li.classList.contains("completed")) {
      return text.statusCompleted;
    }
    /* The saved tick (`defaultChecked`), not an unapplied one: that is what the random pick uses. */
    return box && box.defaultChecked ? text.statusPool : text.statusUnticked;
  }

  function open(nameEl) {
    var li = nameEl.closest("li");
    if (!li) {
      return;
    }
    var box = li.querySelector("input[type=checkbox]");
    var appid = li.dataset.appid || (box ? box.value : "");
    title.textContent = nameEl.textContent.trim();
    status.textContent = describe(li);
    var priceEl = li.querySelector(".wishlist-price");
    price.hidden = !li.closest("#wishlist-panel");
    price.textContent = priceEl
      ? fill(text.price, { price: priceEl.textContent.trim() })
      : text.noPrice;
    links.replaceChildren();
    if (/^\d+$/.test(appid)) {
      STORE_PAGES.forEach(function (page) {
        var item = document.createElement("li");
        var anchor = document.createElement("a");
        anchor.href = fill(page.url, { appid: appid });
        anchor.textContent = text[page.label];
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        item.appendChild(anchor);
        links.appendChild(item);
      });
    }
    dialog.showModal();
  }

  document.addEventListener("click", function (event) {
    var target =
      event.target instanceof Element
        ? event.target.closest(".game-name")
        : null;
    if (target) {
      event.preventDefault(); /* The name is inside the row's <label>: without this the click would also toggle the tick. */
      open(target);
    }
  });

  document.addEventListener("keydown", function (event) {
    if (
      (event.key === "Enter" || event.key === " ") &&
      event.target instanceof Element &&
      event.target.classList.contains("game-name")
    ) {
      event.preventDefault();
      open(event.target);
    }
  });

  closeBtn.addEventListener("click", function () {
    dialog.close();
  });
})();
