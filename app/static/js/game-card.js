/*
 * The game card: a pop-up that opens when a game's NAME is clicked, in the library and in the wishlist.
 * (templates/index.html: the `game-name` spans and the `game-card-dialog`; css: `.game-name` and `.card-links` in library.css.)
 *
 * Two kinds of content:
 * - from the page itself, shown at once: the name, one line about where the game stands (library: in the random pool / unticked / completed, from the SAVED tick;
 *   wishlist: whether it is a candidate for "Next I'm buying", and its store price when the server gave one), and links to pages ABOUT the game on other sites.
 *   The links are only links: nothing is loaded from those sites, and a visit starts only when the person follows one.
 *   Their addresses are built from the appid here (STORE_PAGES), so a name never ends up inside an address.
 * - from the server, filled in when it answers: GET /games/{appid}/details (app/routers/game_details.py) gives the cover, platforms, Steam Deck and ProtonDB ratings,
 *   the description, the screenshots and the tags.
 *   Until then the card says it is loading; if the request fails it says so and keeps everything else.
 *   Images are accepted only from Valve's two image hosts (IMAGE_HOSTS, the same two the Content-Security-Policy allows in app/security.py),
 *   so a changed answer cannot point the page elsewhere.
 *   The description is put in as text (after decoding the HTML entities Steam leaves in it), never as markup.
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
  var cover = document.getElementById("game-card-cover");
  var badges = document.getElementById("game-card-badges");
  var released = document.getElementById("game-card-released");
  var note = document.getElementById("game-card-note");
  var description = document.getElementById("game-card-description");
  var shots = document.getElementById("game-card-shots");
  var shot = document.getElementById("game-card-shot");
  var shotPrev = document.getElementById("game-card-shot-prev");
  var shotNext = document.getElementById("game-card-shot-next");
  var tags = document.getElementById("game-card-tags");

  /* Where images may come from: exactly the two hosts the Content-Security-Policy allows. */
  var IMAGE_HOSTS = [
    "https://cdn.cloudflare.steamstatic.com/",
    "https://shared.akamai.steamstatic.com/",
  ];
  /* Which request answers the card now.
   * Closing and opening another game bumps it, so a slow answer for the previous game is ignored. */
  var generation = 0;
  var shotUrls = [];
  var shotIndex = 0;

  function allowedImage(url) {
    return (
      typeof url === "string" &&
      IMAGE_HOSTS.some(function (host) {
        return url.indexOf(host) === 0;
      })
    );
  }

  /* Steam's descriptions can carry entities such as &quot;.
   * A parsed (inert) document turns them into characters; the result is still only ever used as text. */
  function decodeEntities(value) {
    return new DOMParser().parseFromString(value, "text/html").documentElement
      .textContent;
  }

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
    resetDetails();
    dialog.showModal();
    if (/^\d+$/.test(appid)) {
      loadDetails(appid);
    }
  }

  function badge(label, state) {
    var item = document.createElement("li");
    item.className = "gc-badge";
    item.dataset.state =
      state; /* good / ok / bad / unknown: the colour is the stylesheet's business, the words carry the meaning */
    item.textContent = label;
    badges.appendChild(item);
  }

  function resetDetails() {
    generation += 1;
    cover.hidden = true;
    cover.removeAttribute("src");
    badges.replaceChildren();
    released.hidden = true;
    description.hidden = true;
    description.textContent = "";
    shots.hidden = true;
    shotUrls = [];
    shot.removeAttribute("src");
    tags.replaceChildren();
    showNote(text.loading);
  }

  function showNote(message) {
    note.hidden = !message;
    note.textContent = message || "";
  }

  /* The words the server sends, each with the data-* attribute that holds its visible text and the badge state (the colour is the stylesheet's business). */
  var DECKS = {
    verified: { label: "deckVerified", state: "good" },
    playable: { label: "deckPlayable", state: "ok" },
    unsupported: { label: "deckUnsupported", state: "bad" },
    unknown: { label: "deckUnknown", state: "unknown" },
  };
  var PROTON_TIERS = {
    platinum: { label: "protonPlatinum", state: "good" },
    gold: { label: "protonGold", state: "good" },
    silver: { label: "protonSilver", state: "ok" },
    bronze: { label: "protonBronze", state: "ok" },
    borked: { label: "protonBorked", state: "bad" },
    pending: { label: "protonPending", state: "unknown" },
  };

  function fillBadges(data) {
    var platforms = data.platforms || {};
    badge(
      platforms.linux ? text.badgeLinux : text.badgeNoLinux,
      platforms.linux ? "good" : "unknown",
    );
    badge(
      platforms.mac ? text.badgeMac : text.badgeNoMac,
      platforms.mac ? "good" : "unknown",
    );
    /* An unexpected word (or none) reads as "no data", never as a rating we invented. */
    var deck =
      typeof data.deck === "string" &&
      Object.prototype.hasOwnProperty.call(DECKS, data.deck)
        ? DECKS[data.deck]
        : null;
    badge(
      fill(text.badgeDeck, { rating: deck ? text[deck.label] : text.deckNone }),
      deck ? deck.state : "unknown",
    );
    var tier =
      typeof data.protondb === "string" &&
      Object.prototype.hasOwnProperty.call(PROTON_TIERS, data.protondb)
        ? PROTON_TIERS[data.protondb]
        : null;
    badge(
      fill(text.badgeProton, {
        rating: tier ? text[tier.label] : text.protonNone,
      }),
      tier ? tier.state : "unknown",
    );
  }

  function showShot() {
    shot.src = shotUrls[shotIndex];
    shot.alt = fill(text.shotLabel, {
      n: String(shotIndex + 1),
      total: String(shotUrls.length),
    });
    var several = shotUrls.length > 1;
    shotPrev.hidden = !several;
    shotNext.hidden = !several;
  }

  function fillDetails(data) {
    showNote("");
    if (allowedImage(data.cover)) {
      cover.src = data.cover;
      cover.hidden = false;
    }
    fillBadges(data);
    if (typeof data.release_year === "number") {
      released.textContent = fill(text.released, {
        year: String(data.release_year),
      });
      released.hidden = false;
    }
    description.textContent =
      typeof data.description === "string" && data.description
        ? decodeEntities(data.description)
        : text.noDescription;
    description.hidden = false;
    shotUrls = (Array.isArray(data.screenshots) ? data.screenshots : []).filter(
      allowedImage,
    );
    if (shotUrls.length) {
      shotIndex = 0;
      shots.hidden = false;
      showShot();
    }
    (Array.isArray(data.tags) ? data.tags : []).forEach(function (name) {
      if (typeof name === "string") {
        var item = document.createElement("li");
        item.textContent = name;
        tags.appendChild(item);
      }
    });
  }

  function loadDetails(appid) {
    var mine = generation;
    fetch("/games/" + appid + "/details", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    })
      .then(function (response) {
        if (!response.ok) {
          throw response.status;
        }
        return response.json();
      })
      .then(function (data) {
        if (mine === generation) {
          fillDetails(data);
        }
      })
      .catch(function (failure) {
        if (mine === generation) {
          showNote(failure === 503 ? text.unavailable : text.failed);
        }
      });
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

  shotPrev.setAttribute("aria-label", text.shotPrev);
  shotNext.setAttribute("aria-label", text.shotNext);
  shotPrev.addEventListener("click", function () {
    shotIndex = (shotIndex + shotUrls.length - 1) % shotUrls.length;
    showShot();
  });
  shotNext.addEventListener("click", function () {
    shotIndex = (shotIndex + 1) % shotUrls.length;
    showShot();
  });

  closeBtn.addEventListener("click", function () {
    dialog.close();
  });
  /* Whatever closes the card (button, Escape), an answer still on its way is for a card nobody is looking at. */
  dialog.addEventListener("close", function () {
    generation += 1;
  });
})();
