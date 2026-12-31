/*
 * The game card: a pop-up that opens when a game's NAME is clicked, in the library and in the wishlist.
 * (templates/index.html: the `game-name` spans, the `game-card-dialog` and the `game-card-lightbox`;
 * css: `.game-name`, `.card-links` and the `.gc-*` rules in library.css.)
 *
 * Two kinds of content:
 * - from the page itself, shown at once: the name, one line about where the game stands (library: in the random pool / unticked / completed, from the SAVED tick;
 *   wishlist: whether it is a candidate for "Next I'm buying", and its store price when the server gave one), and links to pages ABOUT the game on other sites.
 *   The links are only links: nothing is loaded from those sites, and a visit starts only when the person follows one.
 *   Their addresses are built from the appid here (STORE_PAGES), so a name never ends up inside an address.
 * - from the server, filled in when it answers: GET /games/{appid}/details (app/routers/game_details.py) gives the cover, platforms, Steam Deck and ProtonDB ratings,
 *   the facts under the title (developer, publisher, reviews, DLC, Metacritic, age rating;
 *   the DLC row opens a pop-up listing the add-ons, and an add-on's row links to its base game), the description, the screenshots and the tags.
 *   Until then the card says it is loading; if the request fails it says so and keeps everything else.
 *   Images are accepted only from Valve's two image hosts (IMAGE_HOSTS, the same two the Content-Security-Policy allows in app/security.py),
 *   so a changed answer cannot point the page elsewhere.
 *   The description is put in as text (after decoding the HTML entities Steam leaves in it), never as markup.
 * Every string the person reads comes from `data-*` attributes on the dialog (the project keeps all text in the template).
 * A name is always put in with textContent, never as markup.
 *
 * Speed.
 * The cover does not wait for the details: its address follows from the appid (COVER_URL, kept equal to the server's by a test),
 * so the browser starts fetching it the moment the card opens, one round trip earlier than if it waited for the answer.
 * The answer itself is kept for the life of the page (`answers`), so opening the same game again is instant.
 * Screenshots are shown as a strip of small copies (THUMB_SIZE) that load lazily; the full-size image is fetched only for the larger view.
 *
 * The three platform badges are icons (drawn in the sprite at the top of the dialog, templates/_icons.html: platform_sprite).
 * Colour is never the only signal: a tick or a pair of scales marks "yes" and "partly", a slash marks "no", a greyed icon marks "no data",
 * and every badge has its words as a tooltip and as hidden text for screen readers.
 *
 * Content warnings (spiders, snakes, and other creatures) come from DoesTheDogDie.com through OUR server (app/routers/content_flags.py), never from the browser,
 * and only when the person presses the button inside the field: opening a card asks them nothing.
 * The details answer says whether the feature exists at all (`content_flags.enabled`, false without a key on the server: the field stays hidden)
 * and carries a stored answer if somebody pressed the button in the last 30 days.
 * While the server asks, the button is replaced by a loader
 * (a row of random characters running left to right; still, not animated, for people who asked for less motion).
 * The badges use the same marks as the platform ones: a tick for "reported by users", scales for "disputed", a slash for "reported absent", a greyed icon for "no data".
 * The third badge, "other", is a button: it opens a pop-up with a badge for each of the other creatures.
 * It is user-made data: the words never say "safe" or "confirmed", and the credit line under the field (templates/index.html) names the source.
 *
 * The card also opens by itself on a random pick ("Pick a game for me", "Next I'm buying", wishlist.js): the script announces the pick with a cancelable
 * `gamecard:pick` event (appid, name, mode "play" or "buy", and `again`, the function that picks once more).
 * This script cancels the event to say "I have shown it", and then wishlist.js does not open its plain dialog;
 * with no card on the page (or no <dialog> support) nobody cancels it and the plain dialog is used as before.
 * A card opened by a pick says why at the top ("You're playing..." / "Next I'm buying") and has a "Pick again" button.
 *
 * Loading screen: until the card has everything it shows on its own (the answer, the cover, the first screenshots), falling characters cover the whole card,
 * buttons included (js/matrix-rain.js; the `is-loading` class also holds the border light still, it starts going round when the card is ready).
 * Esc still closes it.
 * The content-warnings field is not waited for: it has its own loader and its own button.
 * A timer (GATE_TIMEOUT_MS) opens the card anyway, so a picture that never arrives cannot keep the person out.
 *
 * "Hide" (library games only) hides the game as the row's own Hide button does (this script presses it, so the list, the counters and folders.js stay right).
 * On a card that a pick opened, the hidden game is replaced at once by a new pick.
 * A locked-in game needs a second press, because hiding it breaks the promise.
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
  var pickNote = document.getElementById("game-card-pick");
  var againBtn = document.getElementById("game-card-again");
  var lockBtn = document.getElementById("game-card-lock");
  var hideBtn = document.getElementById("game-card-hide");
  var loading = document.getElementById("game-card-loading");
  var rainCanvas = document.getElementById("game-card-rain");
  var lockNote = document.getElementById("game-card-lock-note");
  var cover = document.getElementById("game-card-cover");
  var coverEmpty = document.getElementById("game-card-cover-empty");
  var badges = document.getElementById("game-card-badges");
  var legend = document.getElementById("game-card-legend");
  var released = document.getElementById("game-card-released");
  var infoList = document.getElementById("game-card-info");
  var playerBadges = document.getElementById("game-card-players");
  var note = document.getElementById("game-card-note");
  var description = document.getElementById("game-card-description");
  var shots = document.getElementById("game-card-shots");
  var strip = document.getElementById("game-card-strip");
  var stripPrev = document.getElementById("game-card-strip-prev");
  var stripNext = document.getElementById("game-card-strip-next");
  var tags = document.getElementById("game-card-tags");
  var phobia = document.getElementById("game-card-phobia");
  var phobiaCheck = document.getElementById("game-card-phobia-check");
  var phobiaLoader = document.getElementById("game-card-phobia-loader");
  var phobiaBadges = document.getElementById("game-card-phobia-badges");
  var phobiaLegend = document.getElementById("game-card-phobia-legend");
  var phobiaNote = document.getElementById("game-card-phobia-note");
  var creatureDialog = document.getElementById("game-card-creatures");
  var creatureList = document.getElementById("game-card-creatures-list");
  var creatureClose = document.getElementById("game-card-creatures-close");
  var dlcDialog = document.getElementById("game-card-dlc");
  var dlcList = document.getElementById("game-card-dlc-list");
  var dlcMore = document.getElementById("game-card-dlc-more");
  var dlcClose = document.getElementById("game-card-dlc-close");
  var creatureLegend = document.getElementById("game-card-creatures-legend");
  /* The game's page on DoesTheDogDie.com, or null when the answer has no item (not found there, or not checked yet): a link is shown only when its page exists. */
  var dddUrl = null;
  var lightbox = document.getElementById("game-card-lightbox");
  var lightboxImg = document.getElementById("game-card-lightbox-img");
  var lightboxCount = document.getElementById("game-card-lightbox-count");
  var lightboxPrev = document.getElementById("game-card-lightbox-prev");
  var lightboxNext = document.getElementById("game-card-lightbox-next");
  var lightboxClose = document.getElementById("game-card-lightbox-close");

  /* Where images may come from: exactly the two hosts the Content-Security-Policy allows. */
  var IMAGE_HOSTS = [
    "https://cdn.cloudflare.steamstatic.com/",
    "https://shared.akamai.steamstatic.com/",
  ];
  /* The two covers to try, best first: the tall library image, then the wide store header (a few games have no library image: Steam answers 404).
   * The same addresses the server sends (app/routers/game_details.py: COVER_URL and HEADER_URL); tests/api/test_folders_page.py keeps the two in step. */
  var COVER_URL =
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900.jpg";
  var HEADER_URL =
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg";
  /* Steam keeps a small copy of a screenshot beside the full one (`ss_x.jpg` -> `ss_x.600x338.jpg`).
   * That is how Steam's own store page does it, but it has not been checked for the host we use, so a thumbnail that fails falls back to the full image. */
  var THUMB_SIZE = ".600x338";
  /* Which request answers the card now.
   * Closing and opening another game bumps it, so a slow answer for the previous game is ignored. */
  var generation = 0;
  var appidShown = "";
  /* What "Pick again" does while a card that a pick opened is on screen (null for a card opened by a click on a name). */
  var pickAgain = null;
  /* The answers received so far, by appid: reopening a game does not ask again. */
  var answers = {};
  /* The cover address that worked for each game so far, tried first next time (games with a hash-named folder would otherwise fail the fixed address again). */
  var coverWorked = {};
  var coverQueue = [];
  var coverSeen = [];
  var shotUrls = [];
  var shotIndex = 0;
  var SVG_NS = "http://www.w3.org/2000/svg";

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
    {
      site: "store",
      label: "linkStore",
      url: "https://store.steampowered.com/app/{appid}/",
    },
    {
      site: "steamdb",
      label: "linkSteamdb",
      url: "https://steamdb.info/app/{appid}/",
    },
    {
      site: "pcgw",
      label: "linkPcgw",
      url: "https://www.pcgamingwiki.com/api/appid.php?appid={appid}",
    },
    {
      site: "protondb",
      label: "linkProtondb",
      url: "https://www.protondb.com/app/{appid}",
    },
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
    if (li.classList.contains("locked-in")) {
      return text.statusLocked;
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
    show(
      li,
      li.dataset.appid || (box ? box.value : ""),
      nameEl.textContent.trim(),
      null,
    );
  }

  /* ---- "Lock me in" ----
   * The button is there for a library game that is not completed.
   * Pressing it locks the person in with the game (POST /games/{appid}/lock);
   * on a locked game it reads "Break my promise" and needs a second press (DELETE), so a slip of the finger does not give a promise up.
   * The page's own state is the row (class `locked-in`, kept by library.js): this script asks the server, then tells the library by `library:lock`. */
  var lockRow = null;
  var lockAppid = "";
  var lockSure = false;

  var lockedSign = document.getElementById("game-card-locked");
  var lockedSignText = document.getElementById("game-card-locked-text");

  /* The sign under the title and the status line follow the row, whichever way the lock changed. */
  function refreshLockSign() {
    var locked = !!lockRow && lockRow.classList.contains("locked-in");
    lockedSign.hidden = !locked;
    lockedSignText.textContent = locked ? text.lockedSign : "";
    if (lockRow) {
      status.textContent = describe(lockRow);
    }
  }

  /* "Hide" is for a game in the library list (the wishlist has no hiding). */
  var hideSure = false;
  function refreshHide() {
    var eligible = !!lockRow && !!lockRow.closest("#library");
    hideBtn.hidden = !eligible;
    hideBtn.textContent =
      eligible && lockRow.classList.contains("locked-in") && hideSure
        ? text.hideBreakSure
        : text.hide;
  }

  function refreshLock() {
    refreshLockSign();
    refreshHide();
    var eligible =
      lockRow &&
      lockRow.closest("#library") &&
      !lockRow.classList.contains("completed");
    lockBtn.hidden = !eligible;
    if (!eligible) {
      return;
    }
    lockBtn.textContent = lockRow.classList.contains("locked-in")
      ? lockSure
        ? text.lockBreakSure
        : text.lockBreak
      : text.lockIn;
  }

  function lockMessage(message) {
    lockNote.textContent = message;
    lockNote.hidden = !message;
  }

  var HIDE_WAIT_MS = 4000;
  hideBtn.addEventListener("click", function () {
    if (!lockRow || hideBtn.disabled) {
      return;
    }
    var row = lockRow;
    var appid = Number(lockAppid);
    var rowButton = row.querySelector(".row-hide");
    if (!rowButton || !appid) {
      return;
    }
    if (row.classList.contains("locked-in") && !hideSure) {
      hideSure = true;
      refreshHide();
      return;
    }
    /* The row's own button does the saving and the list's bookkeeping; the card waits for its "library:hidden" and then closes.
     * If that never comes (busy, refused, offline) the person is told, and the card stays. */
    var replacement = pickAgain;
    var timer = 0;
    function finished(event) {
      if (event.detail && event.detail.appid === appid) {
        forget();
        dialog.close();
        if (replacement) {
          replacement();
        }
      }
    }
    function forget() {
      window.clearTimeout(timer);
      document.removeEventListener("library:hidden", finished);
    }
    hideBtn.disabled = true;
    document.addEventListener("library:hidden", finished);
    timer = window.setTimeout(function () {
      forget();
      hideBtn.disabled = false;
      hideSure = false;
      lockMessage(text.hideError);
      refreshLock();
    }, HIDE_WAIT_MS);
    rowButton.click();
  });

  lockBtn.addEventListener("click", function () {
    if (!lockRow || !/^\d+$/.test(lockAppid) || lockBtn.disabled) {
      return;
    }
    var locked = lockRow.classList.contains("locked-in");
    if (locked && !lockSure) {
      lockSure = true;
      refreshLock();
      return;
    }
    var mine = lockAppid;
    lockBtn.disabled = true;
    fetch("/games/" + mine + "/lock", {
      method: locked ? "DELETE" : "POST",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    })
      .then(function (response) {
        return response.json().then(
          function (body) {
            return { ok: response.ok, body: body };
          },
          function () {
            return { ok: response.ok, body: null };
          },
        );
      })
      .then(function (result) {
        lockBtn.disabled = false;
        lockSure = false;
        if (mine !== lockAppid) {
          return;
        }
        if (result.ok) {
          document.dispatchEvent(
            new CustomEvent("library:lock", {
              detail: {
                appid: Number(mine),
                locked: !locked,
                broken: result.body ? result.body.broken : undefined,
              },
            }),
          );
          /* Locked in: another pick would only be refused, so the button goes. */
          if (!locked) {
            againBtn.hidden = true;
          }
          lockMessage(locked ? text.lockBroken : text.lockSaved);
        } else {
          var code = result.body && result.body.detail;
          lockMessage(
            code === "lock_full" || code === "already_locked"
              ? text.lockFull
              : code === "completed"
                ? text.lockCompleted
                : text.lockError,
          );
        }
        refreshLock();
      })
      .catch(function () {
        lockBtn.disabled = false;
        lockSure = false;
        lockMessage(text.lockError);
        refreshLock();
      });
  });

  /* Fills the card for one game and opens it.
   * `li` is the game's row (null if the page has none), `pick` is null for a click on a name or {mode, again} for a random pick. */
  function show(li, appid, name, pick) {
    title.textContent = name;
    status.textContent = li ? describe(li) : "";
    var priceEl = li ? li.querySelector(".wishlist-price") : null;
    price.hidden = !li || !li.closest("#wishlist-panel");
    var saleEl = li ? li.querySelector(".wishlist-sale") : null;
    /* A running sale also gets the row drawn as a highlight (library.css: .gc-price.on-sale). */
    price.classList.toggle("on-sale", !!(priceEl && saleEl));
    if (priceEl && saleEl) {
      /* A running sale: say what the regular price was and, when Steam told us, when the sale ends. */
      price.textContent = fill(
        saleEl.dataset.ends ? text.saleEnds : text.sale,
        {
          price: priceEl.textContent.trim(),
          sale: saleEl.textContent.trim().replace("-", ""),
          original: saleEl.dataset.original,
          ends: saleEl.dataset.ends,
        },
      );
    } else {
      price.textContent = priceEl
        ? fill(text.price, { price: priceEl.textContent.trim() })
        : text.noPrice;
    }
    pickAgain = pick ? pick.again : null;
    pickNote.hidden = !pick;
    pickNote.textContent = pick
      ? pick.mode === "buy"
        ? text.pickBuy
        : text.pickPlay
      : "";
    againBtn.hidden = !pickAgain;
    lockRow = li;
    lockAppid = appid;
    lockSure = false;
    hideSure = false;
    hideBtn.disabled = false;
    lockNote.hidden = true;
    refreshLock();
    links.replaceChildren();
    if (/^\d+$/.test(appid)) {
      STORE_PAGES.forEach(function (page) {
        var item = document.createElement("li");
        var anchor = document.createElement("a");
        anchor.href = fill(page.url, { appid: appid });
        anchor.textContent = text[page.label];
        anchor.dataset.site = page.site; // library.css draws the little picture before the words
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        item.appendChild(anchor);
        links.appendChild(item);
      });
    }
    resetDetails();
    appidShown = /^\d+$/.test(appid) ? appid : "";
    if (appidShown) {
      startCover([
        coverWorked[appid],
        fill(COVER_URL, { appid: appid }),
        fill(HEADER_URL, { appid: appid }),
      ]);
    }
    dialog.showModal();
    if (/^\d+$/.test(appid)) {
      startLoading();
      loadDetails(appid);
    }
  }

  /* ---- the loading screen ---- */

  /* How many of the first screenshots the card waits for (the ones the strip shows without scrolling), and the longest it makes anybody wait. */
  var GATE_THUMBS = 4;
  var GATE_TIMEOUT_MS = 8000;
  /* What the loading screen is still waiting for, or null when it is not up.
     A new card makes a new object, so a late picture for the old card changes nothing. */
  var gate = null;
  var stopRain = null;

  function startLoading() {
    stopLoading();
    var mine = { details: false, thumbs: 0, timer: 0 };
    gate = mine;
    loading.hidden = false;
    dialog.classList.add("is-loading");
    stopRain = window.MatrixRain ? window.MatrixRain.start(rainCanvas) : null;
    mine.timer = window.setTimeout(function () {
      if (gate === mine) {
        stopLoading();
      }
    }, GATE_TIMEOUT_MS);
  }

  function stopLoading() {
    if (gate) {
      window.clearTimeout(gate.timer);
      gate = null;
    }
    if (stopRain) {
      stopRain();
      stopRain = null;
    }
    loading.hidden = true;
    dialog.classList.remove("is-loading");
  }

  /* Called whenever something it waits for may have finished: the answer (success or failure), a screenshot, the cover.
   * The cover is judged by the page itself: shown, or the "no cover" box shown; neither means a picture is still on its way. */
  function checkLoading(mine) {
    if (!mine || gate !== mine || !mine.details || mine.thumbs > 0) {
      return;
    }
    if (cover.hidden && coverEmpty.hidden) {
      return;
    }
    stopLoading();
  }

  /* ---- the cover ---- */

  /* Tries the next address in the queue; when none is left the card shows its "no cover" box instead of a broken image. */
  function nextCover() {
    var url = coverQueue.shift();
    if (!url) {
      cover.hidden = true;
      cover.removeAttribute("src");
      coverEmpty.textContent = text.noCover;
      coverEmpty.hidden = false;
      checkLoading(gate);
      return;
    }
    cover.dataset.generation = String(generation);
    cover.src = url;
  }

  function startCover(urls) {
    coverQueue = [];
    coverSeen = [];
    queueCovers(urls, false);
    nextCover();
  }

  /* Adds addresses to try, skipping any already given for this card.
   * `first` puts them ahead of the ones still waiting. */
  function queueCovers(urls, first) {
    var fresh = urls.filter(function (url) {
      return allowedImage(url) && coverSeen.indexOf(url) === -1;
    });
    coverSeen = coverSeen.concat(fresh);
    coverQueue = first ? fresh.concat(coverQueue) : coverQueue.concat(fresh);
  }

  /* The image stays hidden until it has loaded, so the person never sees a broken-image icon; the box around it keeps its size meanwhile. */
  cover.addEventListener("load", function () {
    if (cover.dataset.generation === String(generation)) {
      /* Judged by the picture itself, not by its address: a wide header is shown whole, a tall cover fills its box. */
      cover.dataset.kind =
        cover.naturalWidth > cover.naturalHeight ? "wide" : "tall";
      cover.hidden = false;
      coverEmpty.hidden = true;
      coverWorked[appidShown] = cover.src;
      checkLoading(gate);
    }
  });
  cover.addEventListener("error", function () {
    if (cover.dataset.generation === String(generation)) {
      nextCover();
    }
  });

  /* ---- the badges ---- */

  /* One badge picture, in layers: the subject, then the mark for its state -
   * a tick or a pair of scales in a disc (yes, partly), or a slash across it (no).
   * No mark means no data, and the stylesheet fades the whole thing.
   *
   * Subjects and discs are <span>s that library.css paints through a PNG mask (static/icons/icons8/, named by data-glyph / data-mark),
   * so one unmodified file takes every theme's colours.
   * The "other creatures" tracks and the slash are our own vectors, drawn from the sprite. */
  function spriteUse(className, id) {
    var svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", className);
    svg.setAttribute("viewBox", "0 0 256 256");
    svg.setAttribute("focusable", "false");
    var use = document.createElementNS(SVG_NS, "use");
    use.setAttribute("href", "#" + id);
    svg.appendChild(use);
    return svg;
  }

  function layer(className, key, value) {
    var node = document.createElement("span");
    node.className = className;
    node.dataset[key] = value;
    return node;
  }

  /* `glyph` is a data-glyph name, or "paws" (the one subject that is a sprite drawing).
   * `markName` is "tick", "scales", "slash" or "";
   * left out, it follows from the state (the platform badges). */
  function badgeIcon(glyph, state, markName) {
    var icon = document.createElement("span");
    icon.className = "gc-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.appendChild(
      glyph === "paws"
        ? spriteUse("gc-glyph", "gc-i-paws")
        : layer("gc-glyph", "glyph", glyph),
    );
    var mark = markName;
    if (mark === undefined) {
      mark = { good: "tick", ok: "scales", bad: "slash", none: "slash" }[state];
    }
    if (mark === "slash") {
      icon.appendChild(spriteUse("gc-slash", "gc-i-slash"));
    } else if (mark) {
      icon.appendChild(layer("gc-mark", "mark", mark));
    }
    return icon;
  }

  /* One badge: the icon, a short name under it, and the full words as a tooltip and as hidden text.
   * `state` is good / ok / bad / none / unknown; the colour is the stylesheet's business (data-state). */
  function badge(glyph, caption, words, state, markName, into) {
    var item = document.createElement("li");
    item.className = "gc-badge";
    item.dataset.state = state;
    item.title = words;
    item.appendChild(badgeIcon(glyph, state, markName));
    var name = document.createElement("span");
    name.className = "gc-cap";
    name.textContent = caption;
    item.appendChild(name);
    var hidden = document.createElement("span");
    hidden.className = "visually-hidden";
    hidden.textContent = words;
    item.appendChild(hidden);
    (into || badges).appendChild(item);
    return item;
  }

  /* The ProtonDB tier is a pill that links to the game's page there, so the rating can be checked at its source. */
  function pill(words, state, appid) {
    var item = document.createElement("li");
    item.className = "gc-pill";
    var anchor = document.createElement("a");
    anchor.dataset.state = state;
    anchor.textContent = words;
    anchor.href = fill("https://www.protondb.com/app/{appid}", {
      appid: appid,
    });
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    item.appendChild(anchor);
    badges.appendChild(item);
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
      "linux",
      text.capLinux,
      platforms.linux ? text.badgeLinux : text.badgeNoLinux,
      platforms.linux ? "good" : "none",
    );
    badge(
      "mac",
      text.capMac,
      platforms.mac ? text.badgeMac : text.badgeNoMac,
      platforms.mac ? "good" : "none",
    );
    /* An unexpected word (or none) reads as "no data", never as a rating we invented. */
    var deck =
      typeof data.deck === "string" &&
      Object.prototype.hasOwnProperty.call(DECKS, data.deck)
        ? DECKS[data.deck]
        : null;
    badge(
      "deck",
      text.capDeck,
      fill(text.badgeDeck, { rating: deck ? text[deck.label] : text.deckNone }),
      deck ? deck.state : "unknown",
    );
    var tier =
      typeof data.protondb === "string" &&
      Object.prototype.hasOwnProperty.call(PROTON_TIERS, data.protondb)
        ? PROTON_TIERS[data.protondb]
        : null;
    pill(
      fill(text.badgeProton, {
        rating: tier ? text[tier.label] : text.protonNone,
      }),
      tier ? tier.state : "unknown",
      appidShown,
    );
    legend.textContent = text.legend;
    legend.hidden = false;
  }

  /* ---- the screenshots ---- */

  function thumbUrl(url) {
    return url.replace(/\.jpg(\?|$)/, THUMB_SIZE + ".jpg$1");
  }

  /* The strip's arrows appear only where there is more to scroll to. */
  function updateStrip() {
    stripPrev.hidden = strip.scrollLeft <= 1;
    stripNext.hidden =
      strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 1;
  }

  function scrollStrip(direction) {
    var calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    strip.scrollBy({
      left: direction * strip.clientWidth * 0.8,
      behavior: calm ? "auto" : "smooth",
    });
  }

  function fillStrip() {
    strip.replaceChildren();
    shotUrls.forEach(function (url, index) {
      var item = document.createElement("li");
      var button = document.createElement("button");
      button.type = "button";
      button.className = "gc-thumb";
      button.dataset.index = String(index);
      button.setAttribute(
        "aria-label",
        fill(text.shotOpen, {
          n: String(index + 1),
          total: String(shotUrls.length),
        }),
      );
      var image = document.createElement("img");
      image.alt = "";
      /* The first few are waited for by the loading screen, so they are fetched at once; the rest stay lazy. */
      var waited = gate && index < GATE_THUMBS ? gate : null;
      var settled = false;
      function finish() {
        if (waited && !settled) {
          settled = true;
          waited.thumbs -= 1;
          checkLoading(waited);
        }
      }
      if (waited) {
        waited.thumbs += 1;
      }
      image.loading = waited ? "eager" : "lazy";
      image.decoding = "async";
      image.addEventListener("load", finish);
      image.addEventListener("error", function () {
        if (image.src !== url) {
          image.src = url;
        } else {
          finish();
        }
      });
      image.src = thumbUrl(url);
      button.appendChild(image);
      item.appendChild(button);
      strip.appendChild(item);
    });
    shots.setAttribute("aria-label", text.shotsLabel);
    shots.hidden = false;
    strip.scrollLeft = 0;
    updateStrip();
  }

  /* ---- the larger view ---- */

  function showLightbox() {
    var label = fill(text.shotLabel, {
      n: String(shotIndex + 1),
      total: String(shotUrls.length),
    });
    lightboxImg.src = shotUrls[shotIndex];
    lightboxImg.alt = label;
    lightboxCount.textContent = label;
    var several = shotUrls.length > 1;
    lightboxPrev.hidden = !several;
    lightboxNext.hidden = !several;
    if (several) {
      /* The neighbours are fetched ahead, so stepping through is quick. */
      [
        (shotIndex + 1) % shotUrls.length,
        (shotIndex + shotUrls.length - 1) % shotUrls.length,
      ].forEach(function (i) {
        new Image().src = shotUrls[i];
      });
    }
  }

  function stepLightbox(direction) {
    shotIndex = (shotIndex + direction + shotUrls.length) % shotUrls.length;
    showLightbox();
  }

  /* ---- filling and resetting the card ---- */

  /* ---- the content warnings ---- */

  /* The three badges, in order: which key the server sends, its icon, and the data-* attribute with its caption. */
  var WARNINGS = [
    { key: "spiders", glyph: "spider", label: "capSpiders" },
    { key: "snakes", glyph: "snake", label: "capSnakes" },
    { key: "other", glyph: "paws", label: "capOther" },
  ];
  /* The lines of the "other" pop-up: which key the server sends under `other.creatures`, and the data-* attribute with its name. */
  var CREATURES = [
    { key: "bugs", glyph: "bug", label: "capBugs" },
    { key: "dogs", glyph: "dog", label: "capDogs" },
    { key: "cats", glyph: "cat", label: "capCats" },
    { key: "horses", glyph: "horse", label: "capHorses" },
    { key: "rats", glyph: "rat", label: "capRats" },
    { key: "sharks", glyph: "shark", label: "capSharks" },
    { key: "crocodiles", glyph: "crocodile", label: "capCrocodiles" },
    { key: "ghosts", glyph: "ghost", label: "capGhosts" },
    { key: "clowns", glyph: "clown", label: "capClowns" },
    { key: "dolls", glyph: "doll", label: "capDolls" },
  ];
  /* The states the server sends: the mark that goes on the icon ("" is none, the icon is greyed out), and the attribute with the full words.
   The words never carry vote counts: a game can have several items on DoesTheDogDie.com whose votes we add up,
   and a bare number would suggest a precision it does not have. */
  var WARN_STATES = {
    reported: { mark: "tick", label: "warnReported" },
    disputed: { mark: "scales", label: "warnDisputed" },
    absent: { mark: "slash", label: "warnAbsent" },
    nodata: { mark: "", label: "warnNodata" },
    unlisted: { mark: "", label: "warnUnlisted" },
  };
  /* The "other" badge speaks for several creatures, so it has words of its own. */
  var OTHER_WORDS = {
    reported: { label: "warnOtherReported" },
    disputed: { label: "warnOtherDisputed" },
    absent: { label: "warnOtherAbsent" },
    nodata: { label: "warnOtherNodata" },
    unlisted: { label: "warnOtherUnlisted" },
  };

  /* The loader: a row of random characters that runs from left to right while the server asks.
   * Every tick the row shifts one place right and a new random character enters on the left; the stylesheet makes the newest-on-the-right the brightest.
   * It is decoration (aria-hidden); the status line says what is happening.
   * With prefers-reduced-motion the row is filled once and never moves. */
  /* Katakana only: the digits and signs that the film also mixes in were dropped, because next to the katakana they read as ordinary text, not as the effect.
   * All of it is in static/fonts/m-plus-1-code-matrix.woff2 (a subset of M PLUS 1 Code, OFL), and no letter or sign outside it is ever drawn. */
  var MATRIX_CHARS =
    "アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワヲン";
  var MATRIX_CELLS = 14;
  var MATRIX_TICK_MS = 90;
  var matrixTimer = null;
  var matrixCells = [];
  for (var cell = 0; cell < MATRIX_CELLS; cell += 1) {
    var span = document.createElement("span");
    /* Fades in towards the right, from almost nothing to full. */
    span.style.opacity = String(0.15 + (0.85 * cell) / (MATRIX_CELLS - 1));
    phobiaLoader.appendChild(span);
    matrixCells.push(span);
  }

  function randomChar() {
    return MATRIX_CHARS.charAt(Math.floor(Math.random() * MATRIX_CHARS.length));
  }

  function matrixStep() {
    for (var i = matrixCells.length - 1; i > 0; i -= 1) {
      matrixCells[i].textContent = matrixCells[i - 1].textContent;
    }
    matrixCells[0].textContent = randomChar();
  }

  function startMatrix() {
    phobiaLoader.hidden = false;
    for (var i = 0; i < matrixCells.length; i += 1) {
      matrixStep();
    }
    if (
      !window.matchMedia("(prefers-reduced-motion: reduce)").matches &&
      matrixTimer === null
    ) {
      matrixTimer = window.setInterval(matrixStep, MATRIX_TICK_MS);
    }
  }

  function stopMatrix() {
    if (matrixTimer !== null) {
      window.clearInterval(matrixTimer);
      matrixTimer = null;
    }
    phobiaLoader.hidden = true;
  }

  function stateOf(entry) {
    return entry && WARN_STATES[entry.state] ? entry.state : "nodata";
  }

  /* The page's address from the answer's `item`; only a whole positive number counts, so nothing else can end up in a link. */
  function pageUrl(item) {
    return Number.isInteger(item) && item > 0 ? text.dddPage + item : null;
  }

  /* The badge's content moves into a link to the game's page on DoesTheDogDie.com ("check yourself").
   * The words (title and hidden text) become the link's name, so a screen reader hears where it goes. */
  function linksToPage(item, caption) {
    var link = document.createElement("a");
    link.className = "gc-badge-btn";
    link.href = dddUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.title = fill(text.warnCheck, { topic: caption });
    while (item.firstChild) {
      link.appendChild(item.firstChild);
    }
    item.appendChild(link);
  }

  /* One warning badge: spiders, snakes, or one creature of the pop-up. Returns its list item. */
  function warningBadge(warning, entry, into) {
    var state = stateOf(entry);
    var caption = text[warning.label];
    var item = badge(
      warning.glyph,
      caption,
      fill(text[WARN_STATES[state].label], { topic: caption }),
      state,
      WARN_STATES[state].mark,
      into,
    );
    if (dddUrl) {
      linksToPage(item, caption);
    }
    return item;
  }

  function fillCreatures(creatures) {
    creatureList.replaceChildren();
    CREATURES.forEach(function (creature) {
      warningBadge(creature, creatures[creature.key], creatureList);
    });
    creatureLegend.textContent = text.phobiaLegend;
  }

  /* The badge's content moves into a button, so the pop-up opens by mouse, touch and keyboard alike. */
  function opensCreatures(item) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "gc-badge-btn";
    button.setAttribute("aria-haspopup", "dialog");
    while (item.firstChild) {
      button.appendChild(item.firstChild);
    }
    item.appendChild(button);
    button.addEventListener("click", function () {
      creatureDialog.showModal();
    });
  }

  function hidePhobia() {
    if (creatureDialog.open) {
      creatureDialog.close();
    }
    creatureList.replaceChildren();
    phobia.hidden = true;
    phobiaCheck.hidden = true;
    stopMatrix();
    phobiaBadges.hidden = true;
    phobiaBadges.replaceChildren();
    phobiaLegend.hidden = true;
    dddUrl = null;
    phobiaNote.hidden = true;
    phobiaNote.textContent = "";
  }

  function phobiaMessage(message) {
    phobiaNote.hidden = !message;
    phobiaNote.textContent = message || "";
  }

  /* `flags` is the `content_flags` part of an answer: {enabled, topics: null | {spiders: {state, yes, no}, ...}, item: null | the game's id on DoesTheDogDie.com}. */
  function showPhobia(flags) {
    hidePhobia();
    if (!flags || flags.enabled !== true) {
      return;
    }
    phobia.hidden = false;
    var topics = flags.topics;
    if (!topics || typeof topics !== "object") {
      phobiaCheck.hidden = false;
      return;
    }
    dddUrl = pageUrl(flags.item);
    WARNINGS.forEach(function (warning) {
      var entry = topics[warning.key] || {};
      if (warning.key !== "other") {
        warningBadge(warning, entry, phobiaBadges);
        return;
      }
      var state = stateOf(entry);
      var item = badge(
        warning.glyph,
        text[warning.label],
        text[OTHER_WORDS[state].label],
        state,
        WARN_STATES[state].mark,
        phobiaBadges,
      );
      /* An answer the browser kept from before the pop-up existed has no creatures: each then reads as "nothing is known". */
      fillCreatures(entry.creatures || {});
      opensCreatures(item);
    });
    phobiaBadges.hidden = false;
    phobiaLegend.textContent = text.phobiaLegend;
    phobiaLegend.hidden = false;
    phobiaMessage(text.warnChecked);
  }

  /* The button: ask our server (which asks DoesTheDogDie.com), with the loader in the button's place meanwhile.
   * The answer is kept in `answers` even if the person has moved to another game, so coming back shows it at once. */
  function checkWarnings() {
    var appid = appidShown;
    var mine = generation;
    if (!/^\d+$/.test(appid)) {
      return;
    }
    phobiaCheck.hidden = true;
    startMatrix();
    phobiaMessage(text.warnChecking);
    fetch("/games/" + appid + "/content-flags", {
      method: "POST",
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
        if (answers[appid]) {
          answers[appid].content_flags = data;
        }
        if (mine === generation) {
          showPhobia(data);
        }
      })
      .catch(function () {
        if (mine === generation) {
          stopMatrix();
          phobiaCheck.hidden = false;
          phobiaMessage(text.warnFailed);
        }
      });
  }
  phobiaCheck.addEventListener("click", checkWarnings);

  function resetDetails() {
    generation += 1;
    hidePhobia();
    coverQueue = [];
    coverSeen = [];
    cover.hidden = true;
    cover.removeAttribute("src");
    coverEmpty.hidden = true;
    badges.replaceChildren();
    legend.hidden = true;
    released.hidden = true;
    infoList.replaceChildren();
    infoList.hidden = true;
    playerBadges.replaceChildren();
    playerBadges.hidden = true;
    description.hidden = true;
    description.textContent = "";
    shots.hidden = true;
    shotUrls = [];
    strip.replaceChildren();
    tags.replaceChildren();
    showNote(text.loading);
  }

  function showNote(message) {
    note.hidden = !message;
    note.textContent = message || "";
  }

  /* `control` (optional) is a button or link that carries the value, instead of plain text. */
  function infoRow(label, value, control, centred) {
    var term = document.createElement("dt");
    term.textContent = label;
    if (centred) {
      /* The row is taller than a line of text (a picture): its label sits in the middle of it, not at the top. */
      term.className = "gc-info-centred";
    }
    var definition = document.createElement("dd");
    if (control && control.classList.contains("gc-rating")) {
      /* A pill carries its own text and styling (ratings), see ratingPill. */
      definition.appendChild(control);
    } else if (control) {
      /* A control that arrives with children (the Metacritic box, the PEGI picture) must keep them: only a control that is waiting for its words gets them. */
      if (value) {
        control.textContent = value;
      }
      definition.appendChild(control);
    } else {
      definition.textContent = value;
    }
    infoList.append(term, definition);
  }

  /* A small rounded badge for a rating: a link when `href` is given, plain text otherwise.
   * `tone` is a data attribute the CSS colours (good, ok, bad from the score tokens, pegi; none for a plain one).
   * Its class is `gc-rating`, not `gc-pill`: that one is the ProtonDB pill in the badge row (see css/library.css). */
  function ratingPill(label, tone, href) {
    var pill = document.createElement(href ? "a" : "span");
    pill.className = "gc-rating";
    pill.textContent = label;
    if (tone) {
      pill.dataset.tone = tone;
    }
    if (href) {
      pill.href = href;
      pill.target = "_blank";
      pill.rel = "noopener noreferrer";
    }
    return pill;
  }

  /* The five age marks PEGI uses; each has a picture, static/icons/icons8/pegi-N.png. */
  var PEGI_MARKS = ["3", "7", "12", "16", "18"];

  /* The PEGI age mark as its picture, with the words ("PEGI 16") as its text alternative and tooltip.
   * The server only sends one of the five marks, and the page checks again (the answer is data);
   * anything else falls back to the plain text badge. */
  function pegiMark(rating) {
    var words = fill(text.infoPegi, { rating: rating });
    if (PEGI_MARKS.indexOf(String(rating)) === -1) {
      return ratingPill(words, "pegi");
    }
    var picture = document.createElement("img");
    picture.className = "gc-pegi";
    picture.src = "/static/icons/icons8/pegi-" + rating + ".png";
    picture.width = 96;
    picture.height = 96;
    picture.alt = words;
    picture.title = words;
    return picture;
  }

  /* Metacritic's own bands for a score: 75 and over is green there, 50 to 74 yellow, below 50 red. */
  function criticTone(score) {
    return score >= 75 ? "good" : score >= 50 ? "ok" : "bad";
  }

  /* The store page of a game by its app id, or null when the id is not a whole number (the answer is data, not trusted to be well-formed). */
  function storeAddress(appid) {
    return Number.isInteger(appid) && appid > 0
      ? fill(STORE_PAGES[0].url, { appid: String(appid) })
      : null;
  }

  /* The DLC pop-up: a line for each add-on the server named, with its store header as a cover (a missing one simply hides). */
  function fillDlc(list, total) {
    dlcList.replaceChildren();
    list.forEach(function (entry) {
      var address = storeAddress(entry && entry.appid);
      if (!address || typeof entry.name !== "string") {
        return;
      }
      var item = document.createElement("li");
      var link = document.createElement("a");
      link.href = address;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      var image = document.createElement("img");
      image.alt = "";
      image.loading = "lazy";
      /* The address Steam named first (a recent add-on's images sit in a hash-named folder, where the fixed one answers 404), then the fixed one. */
      var covers = [
        allowedImage(entry.image) ? entry.image : null,
        fill(HEADER_URL, { appid: String(entry.appid) }),
      ].filter(Boolean);
      image.src = covers.shift();
      image.addEventListener("error", function () {
        if (covers.length) {
          image.src = covers.shift();
        } else {
          image.hidden = true;
        }
      });
      var name = document.createElement("span");
      name.textContent = entry.name;
      link.append(image, name);
      item.appendChild(link);
      dlcList.appendChild(item);
    });
    var rest = total - dlcList.children.length;
    dlcMore.hidden = rest <= 0;
    dlcMore.textContent =
      rest > 0 ? fill(text.dlcMore, { count: String(rest) }) : "";
  }

  /* The facts under the title.
   * A row is there only when there is something to say: no "unknown" lines, and no 0 where Steam said nothing. */
  function fillInfo(info) {
    function joined(names) {
      return Array.isArray(names) ? names.join(", ") : "";
    }
    if (joined(info.developers)) {
      infoRow(text.infoDeveloper, joined(info.developers));
    }
    if (joined(info.publishers)) {
      infoRow(text.infoPublisher, joined(info.publishers));
    }
    var reviews = info.reviews;
    if (reviews) {
      infoRow(
        text.infoReviews,
        typeof reviews.percent === "number"
          ? fill(text.infoReviewsValue, {
              label: reviews.label,
              percent: String(reviews.percent),
              count: Number(reviews.count).toLocaleString("en-US"),
            })
          : reviews.label,
      );
    }
    if (info.dlc_of) {
      /* An add-on names its base game, as a link to that game's store page when the id is known. */
      var base = storeAddress(info.dlc_of_appid);
      var baseLink = null;
      if (base) {
        baseLink = document.createElement("a");
        baseLink.className = "gc-info-link";
        baseLink.href = base;
        baseLink.target = "_blank";
        baseLink.rel = "noopener noreferrer";
      }
      infoRow(
        text.infoDlc,
        fill(text.infoDlcOf, { game: info.dlc_of }),
        baseLink,
      );
    } else if (info.dlc_count > 0) {
      var names = Array.isArray(info.dlc) ? info.dlc : [];
      var opener = null;
      if (names.length) {
        /* Only a list that has names is worth a pop-up; without them (Steam did not answer) the count stays plain text. */
        opener = document.createElement("button");
        opener.type = "button";
        opener.className = "gc-info-link";
        opener.title = text.dlcOpen;
        opener.setAttribute("aria-haspopup", "dialog");
        opener.addEventListener("click", function () {
          fillDlc(names, info.dlc_count);
          dlcDialog.showModal();
        });
      }
      infoRow(
        text.infoDlc,
        fill(text.infoDlcCount, { count: String(info.dlc_count) }),
        opener,
      );
    }
    if (typeof info.metacritic === "number") {
      /* Only a metacritic.com address is linked: the server checked it, and so does the page (the answer is data). */
      var criticHref =
        typeof info.metacritic_url === "string" &&
        info.metacritic_url.indexOf("https://www.metacritic.com/") === 0
          ? info.metacritic_url
          : null;
      var criticPill = ratingPill(
        String(info.metacritic),
        criticTone(info.metacritic),
        criticHref,
      );
      if (criticHref) {
        criticPill.title = text.metacriticOpen;
      }
      /* Steam reports the score of the PC version only (its address is the PC page), so the badge says so with the PC mark in front. */
      var criticMark = document.createElement("span");
      criticMark.className = "gc-platform";
      criticMark.dataset.platform = "pc";
      criticMark.title = text.infoMetacriticPc;
      criticMark.setAttribute("role", "img");
      criticMark.setAttribute("aria-label", text.infoMetacriticPc);
      var criticBox = document.createElement("span");
      criticBox.append(criticMark, criticPill);
      infoRow(text.infoMetacritic, "", criticBox, true);
    }
    if (info.pegi) {
      infoRow(text.infoAge, "", pegiMark(info.pegi), true);
    }
    infoList.hidden = !infoList.firstChild;
  }

  /* Single-player and multiplayer, as two badges beside the facts.
   * `players` is null when Steam listed no player categories: both greyed. */
  function fillPlayers(players) {
    function one(glyph, caption, present, yes, no, unknown) {
      var state = !players ? "unknown" : present ? "good" : "none";
      var words = !players ? unknown : present ? yes : no;
      badge(glyph, caption, words, state, undefined, playerBadges);
    }
    one(
      "single",
      text.capSingle,
      players && players.single,
      text.badgeSingle,
      text.badgeNoSingle,
      text.badgeSingleUnknown,
    );
    one(
      "multi",
      text.capMulti,
      players && players.multi,
      text.badgeMulti,
      text.badgeNoMulti,
      text.badgeMultiUnknown,
    );
    playerBadges.hidden = false;
  }

  function fillDetails(data) {
    showNote("");
    /* The cover normally started from the appid already.
     * Newer games keep their images in a folder named by a hash, so the fixed addresses answer 404 for them;
     * the addresses Steam itself names (`cover_more`) go to the front of the line, and if every fixed address has already failed the card tries them now.
     * A cover that is loading or loaded is never interrupted. */
    var exhausted = !coverEmpty.hidden;
    queueCovers(Array.isArray(data.cover_more) ? data.cover_more : [], true);
    queueCovers([data.cover, data.cover_fallback], false);
    if (exhausted && coverQueue.length) {
      coverEmpty.hidden = true;
      nextCover();
    }
    fillBadges(data);
    showPhobia(data.content_flags);
    if (typeof data.release_year === "number") {
      released.textContent = fill(text.released, {
        year: String(data.release_year),
      });
      released.hidden = false;
    }
    fillInfo(data.info || {});
    fillPlayers((data.info || {}).players || null);
    description.textContent =
      typeof data.description === "string" && data.description
        ? decodeEntities(data.description)
        : text.noDescription;
    description.hidden = false;
    shotUrls = (Array.isArray(data.screenshots) ? data.screenshots : []).filter(
      allowedImage,
    );
    if (shotUrls.length) {
      fillStrip();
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
    var waiting = gate;
    /* The answer is in (or has failed): the loading screen no longer waits for it, only for what it started (cover, screenshots). */
    function answered() {
      if (waiting && gate === waiting) {
        waiting.details = true;
        checkLoading(waiting);
      }
    }
    if (answers[appid]) {
      fillDetails(answers[appid]);
      answered();
      return;
    }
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
        answers[appid] = data;
        if (mine === generation) {
          fillDetails(data);
          answered();
        }
      })
      .catch(function (failure) {
        if (mine === generation) {
          showNote(failure === 503 ? text.unavailable : text.failed);
          answered();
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

  stripPrev.setAttribute("aria-label", text.stripPrev);
  stripNext.setAttribute("aria-label", text.stripNext);
  stripPrev.addEventListener("click", function () {
    scrollStrip(-1);
  });
  stripNext.addEventListener("click", function () {
    scrollStrip(1);
  });
  strip.addEventListener("scroll", updateStrip, { passive: true });
  window.addEventListener("resize", function () {
    if (!shots.hidden) {
      updateStrip();
    }
  });
  strip.addEventListener("click", function (event) {
    var thumb =
      event.target instanceof Element
        ? event.target.closest(".gc-thumb")
        : null;
    if (thumb) {
      shotIndex = Number(thumb.dataset.index);
      showLightbox();
      lightbox.showModal();
    }
  });

  lightboxPrev.setAttribute("aria-label", text.shotPrev);
  lightboxNext.setAttribute("aria-label", text.shotNext);
  lightboxClose.setAttribute("aria-label", text.shotClose);
  lightboxPrev.addEventListener("click", function () {
    stepLightbox(-1);
  });
  lightboxNext.addEventListener("click", function () {
    stepLightbox(1);
  });
  lightboxClose.addEventListener("click", function () {
    lightbox.close();
  });
  lightbox.addEventListener("keydown", function (event) {
    if (shotUrls.length > 1 && event.key === "ArrowLeft") {
      stepLightbox(-1);
    } else if (shotUrls.length > 1 && event.key === "ArrowRight") {
      stepLightbox(1);
    }
  });
  /* A click on the dark area around the picture (the dialog itself, not what is inside it) closes the larger view. */
  lightbox.addEventListener("click", function (event) {
    if (event.target === lightbox) {
      lightbox.close();
    }
  });
  lightbox.addEventListener("close", function () {
    lightboxImg.removeAttribute("src");
  });

  creatureClose.addEventListener("click", function () {
    creatureDialog.close();
  });
  dlcClose.addEventListener("click", function () {
    dlcDialog.close();
  });
  dlcDialog.addEventListener("click", function (event) {
    if (event.target === dlcDialog) {
      dlcDialog.close();
    }
  });
  /* As with the larger view: a click on the dark area around the pop-up closes it. */
  creatureDialog.addEventListener("click", function (event) {
    if (event.target === creatureDialog) {
      creatureDialog.close();
    }
  });

  /* A random pick: find the game's row (its tick box holds the appid) and show the card for it. */
  document.addEventListener("gamecard:pick", function (event) {
    var pick = event.detail || {};
    var appid = String(pick.appid);
    if (
      !/^\d+$/.test(appid) ||
      typeof pick.name !== "string" ||
      typeof dialog.showModal !== "function"
    ) {
      return;
    }
    event.preventDefault();
    var box = document.querySelector(
      (pick.mode === "buy" ? "#wishlist-panel" : "#library-panel") +
        ' input[type="checkbox"][value="' +
        appid +
        '"]',
    );
    show(box ? box.closest("li") : null, appid, pick.name, {
      mode: pick.mode,
      again: typeof pick.again === "function" ? pick.again : null,
    });
  });

  /* The card is closed first, so the next pick opens it fresh. */
  againBtn.addEventListener("click", function () {
    var next = pickAgain;
    dialog.close();
    if (next) {
      next();
    }
  });

  closeBtn.addEventListener("click", function () {
    dialog.close();
  });
  /* Whatever closes the card (button, Escape), an answer still on its way is for a card nobody is looking at. */
  dialog.addEventListener("close", function () {
    generation += 1;
    stopLoading();
  });

  /* A click on the dimmed page around the card closes it, like the Close button.
   * The dialog element itself is the click's target there (the backdrop belongs to it), but also when the click lands on the card's own padding,
   * so the point is compared with the card's box.
   * Both the press and the release must be outside: selecting text and letting go outside the card must not close it.
   * The pop-up and the larger view are separate dialogs on top of this one, so a click on their backdrops never reaches here. */
  function outsideCard(event) {
    var box = dialog.getBoundingClientRect();
    return (
      event.target === dialog &&
      (event.clientX < box.left ||
        event.clientX > box.right ||
        event.clientY < box.top ||
        event.clientY > box.bottom)
    );
  }
  var pressedOutside = false;
  dialog.addEventListener("pointerdown", function (event) {
    pressedOutside = outsideCard(event);
  });
  dialog.addEventListener("click", function (event) {
    if (pressedOutside && outsideCard(event)) {
      dialog.close();
    }
    pressedOutside = false;
  });
})();
