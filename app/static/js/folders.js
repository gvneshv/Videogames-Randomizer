/*
 * The person's own folders: the Folders panel under the library, the folder button on every library row, and the pop-ups behind them
 * (templates/index.html, routers/folders.py, docs/ARCHITECTURE.md section 8).
 *
 * What lives where:
 * - The server renders the panel (the folders by name, each with the number of visible games in it) so the page is right before any script runs.
 *   This script takes the folders it finds there as its state and renders every row again from the <template> in the page, a copy of the same markup,
 *   so a row the script adds can never look different from one the server made.
 * - Nothing is changed on the page before the server has said yes: a tick in the folder picker is put back if the request fails, a new name is shown only once it is saved.
 *   After anything that can change the ORDER of the folders (making one, renaming one) the list is read from the server again,
 *   because the order is Python's casefold() and a JavaScript comparison would not reproduce it for every name (the library's data-rank exists for the same reason).
 * - All text comes from data-* attributes on the panel (#folders-panel) and from the markup of the pop-ups, with {placeholders} filled in here.
 *   Names (of folders and of games) are data and only ever go in as text (textContent / createElement), never as markup.
 *
 * The two panels:
 * - Exactly one of "Your library" and "Folders" is open.
 *   Pressing the head of the closed one opens it and shrinks the other to its heading.
 *   The page opens on the library.
 *   The + on the Folders head is not part of that press: it makes a new folder.
 * - A folder row opens (chevron up) and closes (chevron down) by pressing anywhere on its head except its small buttons.
 *   An empty folder shows "empty" instead of a chevron and cannot be opened.
 *   Each game of an open folder has a trash button that takes it out of that folder (saved at once, the game stays in the library).
 *   The games of an open folder are asked for when it is opened and again whenever the Folders panel is shown, so they are never older than a visit.
 *
 * The pop-ups:
 * - Folder picker (the folder button on a library row): one tick per folder, saved at once, like "Completed" and "Hide".
 * - One pop-up for choosing games, in two modes: a NEW folder (name field, the whole library) and ADDING to a folder (the games that are not in it yet).
 *   The list is read from the library panel's own rows, so it is always what the person sees there, and a completed game carries a "Completed" mark.
 * - Deleting a folder is asked first. The games stay in the library.
 * - Anything that went wrong is the pop-up #folders-error-dialog, like every other message on the site.
 *
 * Names:
 * - A name is checked here first (not empty, not longer than the limit, not the same as another folder's ignoring capitals) so a mistake is told at once,
 *   and checked again by the server, which has the last word (a second browser tab can have taken the name a moment ago).
 *   A name problem is shown with the browser's own validation bubble on the field (setCustomValidity + reportValidity),
 *   which is not a page message but the field saying what is wrong with it.
 * - Renaming happens where the name is.
 *   Enter or the check button saves, Escape or a press anywhere else cancels.
 *
 * "active" and the numbers:
 * an open folder shows the word (markup and CSS only) because "Pick a game for me" picks from the open folders while this panel is on screen.
 * wishlist.js reads the rows (`li.is-open`) and sends their ids.
 * If the server says one of them is gone, wishlist.js sends the "folders:stale" event and the folders are read again here.
 * With this panel on screen and NO folder open the pick is from the whole library, so the library's own head shows the same word
 * (this script sets `is-scope` on the library panel, the CSS does the rest).
 * The "N of M game(s) are in the random pool" line of the main panel follows the same scope:
 * the open folders while this panel is on screen and one is open, the library otherwise.
 * It is worked out here from the page (updateCounts), not asked from the server:
 * the library can only change while its own panel is on screen, and then library.js keeps the numbers (the server's, after each save), so there is nothing to ask for.
 * The same rule counts both ways:
 * a game is in the pool if its SAVED tick is on (`defaultChecked`, what the server has) and it is not completed, the rule crud.get_user_games applies.
 *
 * Counts: the server counts VISIBLE games.
 * Hiding a game in the library tells this script (the "library:hidden" event from library.js),
 * which asks for the counts again, so "the folder already has every game" is never judged from an old number.
 */
(function () {
  "use strict";

  var panel = document.getElementById("folders-panel");
  var libraryPanel = document.getElementById("library-panel");
  var libraryList = document.getElementById("library");
  var libraryToggle = document.getElementById("library-toggle");
  var libraryBody = document.getElementById("library-body");
  var foldersToggle = document.getElementById("folders-toggle");
  var foldersBody = document.getElementById("folders-body");
  var folderList = document.getElementById("folder-list");
  var folderNone = document.getElementById("folders-none");
  var newBtn = document.getElementById("folder-new");
  var rowTemplate = document.getElementById("folder-row-template");
  var gameTemplate = document.getElementById("folder-game-template");
  var pickerDialog = document.getElementById("folder-picker-dialog");
  var pickerGame = document.getElementById("folder-picker-game");
  var pickerList = document.getElementById("folder-picker-list");
  var pickerNone = document.getElementById("folder-picker-none");
  var gamesDialog = document.getElementById("folder-games-dialog");
  var gamesForm = document.getElementById("folder-games-form");
  var gamesTitle = document.getElementById("folder-games-title");
  var nameField = document.getElementById("folder-name-field");
  var nameInput = document.getElementById("folder-name-input");
  var gamesSearch = document.getElementById("folder-games-search");
  var gamesCount = document.getElementById("folder-games-count");
  var gamesList = document.getElementById("folder-games-list");
  var gamesNoMatches = document.getElementById("folder-games-no-matches");
  var gamesCancel = document.getElementById("folder-games-cancel");
  var gamesSubmit = document.getElementById("folder-games-submit");
  var deleteDialog = document.getElementById("folder-delete-dialog");
  var deleteText = document.getElementById("folder-delete-text");
  var deleteCancel = document.getElementById("folder-delete-cancel");
  var deleteConfirm = document.getElementById("folder-delete-confirm");
  var errorDialog = document.getElementById("folders-error-dialog");
  var errorText = document.getElementById("folders-error-text");
  var poolCount = document.getElementById("pool-count");
  var gameCount = document.getElementById("game-count");
  if (
    !panel ||
    !libraryPanel ||
    !libraryList ||
    !libraryToggle ||
    !libraryBody ||
    !foldersToggle ||
    !foldersBody ||
    !folderList ||
    !folderNone ||
    !newBtn ||
    !rowTemplate ||
    !gameTemplate ||
    !pickerDialog ||
    !gamesDialog ||
    !gamesForm ||
    !deleteDialog ||
    !errorDialog ||
    !errorText
  ) {
    return;
  }

  var text = panel.dataset;
  var maxFolders = Number(text.max);
  var maxName = Number(text.nameMax);
  /* The server's `detail` codes (routers/folders.py, crud.FolderError) and the text each one gets. */
  var CODE_TEXT = {
    name_empty: "nameEmpty",
    name_too_long: "nameTooLong",
    name_invalid: "nameInvalid",
    name_taken: "nameTaken",
    limit_reached: "limitReached",
    not_found: "notFound",
  };
  var NAME_CODES = [
    "name_empty",
    "name_too_long",
    "name_invalid",
    "name_taken",
  ];

  /* The folders in the order the server gave them: {id, name, count}. */
  var folders = [];
  /* The ids of the folders that are open, and the games of each open folder once they have been asked for: id -> [{appid, name}]. */
  var open = new Set();
  var contents = new Map();
  /* The rename in progress, if any: {li, folder, input, saving}. */
  var editing = null;
  /* A request from a pop-up's button is in flight. */
  var busy = false;
  /* What the games pop-up is doing: {kind: "new"} or {kind: "add", folder}, and the rows of its list. */
  var choosing = null;
  var choiceRows = [];
  var pendingDelete = null;
  var refreshTimer = null;

  function fill(template, values) {
    return template.replace(/\{(\w+)\}/g, function (whole, key) {
      return Object.prototype.hasOwnProperty.call(values, key)
        ? String(values[key])
        : whole;
    });
  }

  /* The folder buttons on the library rows are coloured while their game is in a folder (`data-in-folder`, set by the server for the first paint).
   * Whatever this script changes about folders can change that, so after every successful change the answer is read again:
   * one small request that lists the appids in any folder, instead of this script tracking, per game, which folder deletions or bulk adds touched.
   * A button that has just GOT its first folder plays a short pop (the class goes away when it ends, so it can play again).
   * Several changes in a row (making a folder and filling it) share one refresh.
   * A failed refresh changes nothing: the colours are only a hint. */
  var badgeTimer = 0;
  function refreshBadges() {
    window.clearTimeout(badgeTimer);
    badgeTimer = window.setTimeout(async function () {
      var result = await api("/games/in-folders");
      if (!result.ok || !result.data || !Array.isArray(result.data.appids)) {
        return;
      }
      var inFolder = new Set(result.data.appids.map(String));
      document
        .querySelectorAll(".row-folder[data-folder-appid]")
        .forEach(function (button) {
          var now = inFolder.has(button.dataset.folderAppid);
          var before = button.hasAttribute("data-in-folder");
          button.toggleAttribute("data-in-folder", now);
          if (now && !before) {
            button.classList.remove("folder-pop");
            void button.offsetWidth; /* restart the animation if it is still on */
            button.classList.add("folder-pop");
            button.addEventListener(
              "animationend",
              function () {
                button.classList.remove("folder-pop");
              },
              { once: true },
            );
          }
        });
    }, 120);
  }

  /* One request.
   * Never throws: a network failure is `status: 0`. `body` makes it a POST with a JSON body. */
  async function api(url, body) {
    try {
      var response = await fetch(
        url,
        body === undefined
          ? undefined
          : {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(body),
            },
      );
      var data = null;
      try {
        data = await response.json();
      } catch (err) {
        data = null;
      }
      if (body !== undefined && response.ok && url.indexOf("/folders") === 0) {
        refreshBadges();
      }
      return {
        ok: response.ok,
        status: response.status,
        code: data && typeof data.detail === "string" ? data.detail : "",
        data: data,
      };
    } catch (err) {
      return { ok: false, status: 0, code: "", data: null };
    }
  }

  /* The sentence for a failed request: the session ran out, too many presses, a code the server gave, or the generic one. */
  function explain(result) {
    if (result.status === 401) {
      return text.expired;
    }
    if (result.status === 429) {
      return text.rateLimited;
    }
    var key = CODE_TEXT[result.code];
    if (key) {
      return fill(text[key], { max: maxFolders, length: maxName });
    }
    return text.error;
  }

  function say(message) {
    if (typeof errorDialog.showModal === "function") {
      errorText.textContent = message;
      errorDialog.showModal();
    } else {
      window.alert(message); /* Very old browsers without <dialog>. */
    }
  }

  /* A failed change.
   * "Not found" means the folder is gone (another tab deleted it), so the list is brought up to date as well. */
  function fail(result) {
    say(explain(result));
    if (result.code === "not_found") {
      reloadFolders();
    }
  }

  /* ---- what the library panel holds ---------------------------------------------------------------------------------------------- */

  /* The games the person sees in the library, in the library's alphabetical order: {appid, name, done}.
   * Read from the page each time, so a game hidden or completed a moment ago is already reflected. */
  function libraryGames() {
    var games = Array.prototype.map.call(
      libraryList.querySelectorAll("li[data-rank]"),
      function (li) {
        return {
          appid: Number(li.querySelector("input[type=checkbox]").value),
          name: li.querySelector("label span").textContent.trim(),
          done: li.classList.contains("completed"),
          rank: Number(li.dataset.rank),
        };
      },
    );
    games.sort(function (a, b) {
      return a.rank - b.rank;
    });
    return games;
  }

  /* ---- the Folders panel -------------------------------------------------------------------------------------------------------- */

  function folderOf(li) {
    var id = Number(li.dataset.folderId);
    return folders.find(function (folder) {
      return folder.id === id;
    });
  }

  function readFolders() {
    return Array.prototype.map.call(
      folderList.querySelectorAll(":scope > li.folder"),
      function (li) {
        return {
          id: Number(li.dataset.folderId),
          name: li.querySelector(".folder-name").textContent,
          count: Number(li.dataset.count),
        };
      },
    );
  }

  /* The games of an open folder, each from a copy of the page's <template>: name, a "Completed" mark if it is, and the trash that removes it from this folder. */
  function buildGamesList(ul, folder, games, done) {
    games.forEach(function (game) {
      var li = gameTemplate.content.firstElementChild.cloneNode(true);
      li.dataset.appid = game.appid;
      Array.prototype.forEach.call(
        li.querySelectorAll("[data-game-name]"),
        function (el) {
          el.textContent = game.name;
        },
      );
      Array.prototype.forEach.call(
        li.querySelectorAll("[data-folder-name]"),
        function (el) {
          el.textContent = folder.name;
        },
      );
      if (done.has(game.appid)) {
        var mark = li.querySelector(".game-mark");
        mark.textContent = text.completedMark;
        mark.hidden = false;
      }
      ul.appendChild(li);
    });
  }

  function buildRow(folder, rows, done) {
    var li = rowTemplate.content.firstElementChild.cloneNode(true);
    li.dataset.folderId = folder.id;
    li.dataset.count = folder.count;
    Array.prototype.forEach.call(
      li.querySelectorAll("[data-folder-name]"),
      function (el) {
        el.textContent = folder.name;
      },
    );
    var empty = folder.count === 0;
    var isOpen = !empty && open.has(folder.id);
    li.classList.toggle("is-empty", empty);
    li.classList.toggle("is-open", isOpen);
    var toggle = li.querySelector(".folder-toggle");
    if (empty) {
      toggle.removeAttribute("aria-expanded");
    } else {
      toggle.setAttribute("aria-expanded", isOpen ? "true" : "false");
    }
    /* Nothing left to add when every game the person sees is already in the folder. */
    var full = folder.count >= rows;
    var add = li.querySelector(".folder-add");
    add.disabled = full;
    add.title = full ? text.addTitleFull : text.addTitle;
    if (isOpen && contents.has(folder.id)) {
      var games = li.querySelector(".folder-games");
      buildGamesList(games, folder, contents.get(folder.id), done);
      games.hidden = false;
    }
    return li;
  }

  function render() {
    editing =
      null; /* The rows are rebuilt, so a rename in progress would point at a row that is gone. */
    var rows = libraryList.querySelectorAll("li[data-rank]").length;
    var done = new Set(
      Array.prototype.map.call(
        libraryList.querySelectorAll("li.completed input[type=checkbox]"),
        function (box) {
          return Number(box.value);
        },
      ),
    );
    var fragment = document.createDocumentFragment();
    folders.forEach(function (folder) {
      fragment.appendChild(buildRow(folder, rows, done));
    });
    folderList.replaceChildren(fragment);
    folderList.hidden = folders.length === 0;
    folderNone.hidden = folders.length !== 0;
    updateCounts();
  }

  /* What "Pick a game for me" is picking from, shown in two places: the library's "active" tag and the main panel's "N of M" line.
   * The scope is the open folders when this panel is on screen and at least one is open, the whole library otherwise (the same rule as wishlist.js's activeFolderIds).
   * The numbers are read from the library's rows: M is the games in scope, N those of them that are in the pool (saved tick on, not completed).
   * An open folder whose games have not arrived yet (loadOpen draws again when they do) leaves the numbers as they are rather than showing a half count. */
  function updateCounts() {
    var openRows = foldersBody.hidden
      ? []
      : Array.from(folderList.querySelectorAll("li.is-open[data-folder-id]"));
    libraryPanel.classList.toggle(
      "is-scope",
      !foldersBody.hidden && openRows.length === 0,
    );
    if (!poolCount || !gameCount) {
      return;
    }
    var ids = openRows.map(function (row) {
      return Number(row.dataset.folderId);
    });
    if (
      ids.some(function (id) {
        return !contents.has(id);
      })
    ) {
      return;
    }
    var inPool = new Map();
    Array.prototype.forEach.call(
      libraryList.querySelectorAll("li[data-rank]"),
      function (li) {
        var box = li.querySelector("input[type=checkbox]");
        if (box) {
          inPool.set(
            Number(box.value),
            box.defaultChecked && !li.classList.contains("completed"),
          );
        }
      },
    );
    var scope = new Set(inPool.keys());
    if (ids.length) {
      scope = new Set();
      ids.forEach(function (id) {
        contents.get(id).forEach(function (game) {
          /* A game the library no longer shows (hidden a moment ago) is not counted, so M never exceeds what the person sees. */
          if (inPool.has(game.appid)) {
            scope.add(game.appid);
          }
        });
      });
    }
    var pooled = 0;
    scope.forEach(function (appid) {
      if (inPool.get(appid)) {
        pooled += 1;
      }
    });
    /* Padded with zeros to the width of the total ("007 of 148"), like the library's counters, so the number never changes width. */
    var padded = String(pooled).padStart(String(scope.size).length, "0");
    /* The digits roll when js/motion.js is on the page (it is loaded before this script). */
    if (window.Motion) {
      window.Motion.odometer(poolCount, padded);
      window.Motion.odometer(gameCount, scope.size);
    } else {
      poolCount.textContent = padded;
      gameCount.textContent = scope.size;
    }
  }

  /* Ask for the games of every open folder that has none yet, then draw them. */
  async function loadOpen() {
    var missing = Array.from(open).filter(function (id) {
      return !contents.has(id);
    });
    if (!missing.length) {
      return;
    }
    await Promise.all(
      missing.map(async function (id) {
        var result = await api("/folders/" + id + "/games");
        if (result.ok) {
          contents.set(id, result.data.games);
        } else if (result.code === "not_found") {
          open.delete(id);
        }
      }),
    );
    render();
  }

  /* The folders, their order and their counts, from the server. `quiet`: say nothing if it fails (a background refresh). */
  async function reloadFolders(quiet) {
    var result = await api("/folders");
    if (!result.ok) {
      if (!quiet) {
        say(explain(result));
      }
      return false;
    }
    folders = result.data.folders;
    var ids = new Set(
      folders.map(function (folder) {
        return folder.id;
      }),
    );
    Array.from(open).forEach(function (id) {
      if (!ids.has(id)) {
        open.delete(id);
      }
    });
    contents.clear();
    render();
    loadOpen();
    return true;
  }

  function focusFolder(id, selector) {
    var li = folderList.querySelector('li.folder[data-folder-id="' + id + '"]');
    var target = li && li.querySelector(selector);
    if (target) {
      target.focus();
    }
  }

  function toggleFolder(li) {
    var folder = folderOf(li);
    if (!folder || folder.count === 0) {
      return; /* An empty folder cannot be opened. */
    }
    if (open.has(folder.id)) {
      open.delete(folder.id);
      contents.delete(folder.id);
    } else {
      open.add(folder.id);
    }
    render();
    focusFolder(folder.id, ".folder-toggle");
    loadOpen();
  }

  /* ---- one panel open at a time -------------------------------------------------------------------------------------------------- */

  function showView(view) {
    var showFolders = view === "folders";
    cancelRename();
    libraryPanel.classList.toggle("is-collapsed", showFolders);
    libraryBody.hidden = showFolders;
    libraryToggle.setAttribute("aria-expanded", showFolders ? "false" : "true");
    panel.classList.toggle("is-collapsed", !showFolders);
    foldersBody.hidden = !showFolders;
    foldersToggle.setAttribute("aria-expanded", showFolders ? "true" : "false");
    if (showFolders) {
      /* The games of the open folders are asked for again: they may have changed since the last visit. */
      contents.clear();
      render();
      loadOpen();
    } else {
      updateCounts();
    }
  }

  libraryToggle.closest(".panel-head").addEventListener("click", function () {
    if (libraryPanel.classList.contains("is-collapsed")) {
      showView("library");
      libraryToggle.focus();
    }
  });

  foldersToggle
    .closest(".panel-head")
    .addEventListener("click", function (event) {
      if (event.target.closest("#folder-new")) {
        return;
      }
      if (panel.classList.contains("is-collapsed")) {
        showView("folders");
        foldersToggle.focus();
      }
    });

  /* ---- renaming, where the name is ------------------------------------------------------------------------------------------------ */

  /* The name as the server will keep it: trimmed, runs of whitespace made one space. */
  function tidy(name) {
    return name.split(/\s+/).filter(Boolean).join(" ");
  }

  /* Check a typed name and put the verdict on the field itself (setCustomValidity), so the browser's own bubble can say it.
   * `exceptId` is the folder being renamed: its own name is not a clash.
   * Returns true when the name is usable. */
  function checkName(input, exceptId) {
    var name = tidy(input.value);
    var problem = "";
    if (!name) {
      problem = text.nameEmpty;
    } else if (Array.from(name).length > maxName) {
      problem = fill(text.nameTooLong, { length: maxName });
    } else if (
      folders.some(function (folder) {
        return (
          folder.id !== exceptId &&
          folder.name.toLocaleLowerCase() === name.toLocaleLowerCase()
        );
      })
    ) {
      problem = text.nameTaken;
    }
    input.setCustomValidity(problem);
    return problem === "";
  }

  function startRename(li) {
    var folder = folderOf(li);
    if (!folder) {
      return;
    }
    cancelRename();
    var input = li.querySelector(".folder-input");
    li.classList.add("is-renaming");
    li.querySelector(".folder-editor").hidden = false;
    input.value = folder.name;
    editing = { li: li, folder: folder, input: input, saving: false };
    input.focus();
    input.select();
  }

  /* Leave the editor without saving. */
  function cancelRename() {
    if (!editing || editing.saving) {
      return;
    }
    var state = editing;
    editing = null;
    state.input.setCustomValidity("");
    state.li.classList.remove("is-renaming");
    state.li.querySelector(".folder-editor").hidden = true;
  }

  async function saveRename() {
    if (!editing || editing.saving) {
      return;
    }
    var state = editing;
    if (!checkName(state.input, state.folder.id)) {
      state.input.reportValidity();
      return;
    }
    var name = tidy(state.input.value);
    if (name === state.folder.name) {
      cancelRename();
      focusFolder(state.folder.id, ".folder-rename");
      return;
    }
    state.saving = true;
    var result = await api("/folders/" + state.folder.id + "/rename", {
      name: name,
    });
    state.saving = false;
    if (!result.ok) {
      if (NAME_CODES.indexOf(result.code) !== -1) {
        state.input.setCustomValidity(explain(result));
        state.input.reportValidity();
        return;
      }
      cancelRename();
      fail(result);
      return;
    }
    editing = null;
    await reloadFolders();
    focusFolder(state.folder.id, ".folder-rename");
  }

  /* A press anywhere outside the editor cancels the rename. */
  document.addEventListener("pointerdown", function (event) {
    if (editing && !editing.saving && !event.target.closest(".folder-editor")) {
      cancelRename();
    }
  });

  folderList.addEventListener("keydown", function (event) {
    var input = event.target.closest
      ? event.target.closest(".folder-input")
      : null;
    if (!input || !editing) {
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      saveRename();
    } else if (event.key === "Escape") {
      /* Escape means "never mind" here, not "close the page's dialog". */
      event.preventDefault();
      event.stopPropagation();
      var id = editing.folder.id;
      cancelRename();
      focusFolder(id, ".folder-rename");
    }
  });

  folderList.addEventListener("input", function (event) {
    if (editing && event.target === editing.input) {
      checkName(editing.input, editing.folder.id);
    }
  });

  /* ---- the buttons of a folder row ----------------------------------------------------------------------------------------------- */

  folderList.addEventListener("click", function (event) {
    if (event.target.closest(".folder-save")) {
      saveRename();
      return;
    }
    var li = event.target.closest("li.folder");
    if (!li || event.target.closest(".folder-editor")) {
      return; /* A press inside the rename field does nothing by itself. */
    }
    var removal = event.target.closest(".folder-game-remove");
    if (removal) {
      removeGame(li, removal);
      return;
    }
    if (event.target.closest(".folder-games")) {
      return; /* Anywhere else on a game of an open folder does nothing. */
    }
    var button = event.target.closest("button");
    if (button && button.classList.contains("folder-rename")) {
      startRename(li);
    } else if (button && button.classList.contains("folder-add")) {
      openChoose("add", folderOf(li));
    } else if (button && button.classList.contains("folder-delete")) {
      askDelete(folderOf(li));
    } else if (!editing) {
      toggleFolder(
        li,
      ); /* The name (a button, so the keyboard can do it) or the empty space of the head. */
    }
  });

  /* The trash on a game of an open folder: take it out of this folder (it stays in the library).
   * Saved at once, like a tick in the picker, and with no question asked, because putting it back is two presses away.
   * The button is held while the request is out. */
  async function removeGame(li, button) {
    var folder = folderOf(li);
    var game = button.closest("li.folder-game");
    if (!folder || !game || button.disabled) {
      return;
    }
    var appid = Number(game.dataset.appid);
    button.disabled = true;
    var result = await api("/folders/" + folder.id + "/games", {
      remove: [appid],
    });
    if (!result.ok) {
      button.disabled = false;
      fail(result);
      return;
    }
    folder.count = Math.max(0, folder.count - result.data.removed);
    var left = (contents.get(folder.id) || []).filter(function (candidate) {
      return candidate.appid !== appid;
    });
    contents.set(folder.id, left);
    if (folder.count === 0) {
      open.delete(folder.id); /* An empty folder cannot stay open. */
      contents.delete(folder.id);
    }
    render();
    focusFolder(folder.id, ".folder-toggle");
  }

  /* ---- the choosing pop-up: a new folder, or adding to one ------------------------------------------------------------------------ */

  function updateChoiceCount() {
    var selected = choiceRows.filter(function (row) {
      return row.box.checked;
    }).length;
    gamesCount.textContent = fill(text.selectedFormat, {
      selected: selected,
      total: choiceRows.length,
    });
  }

  function filterChoices() {
    var query = gamesSearch.value.trim().toLocaleLowerCase();
    var shown = 0;
    choiceRows.forEach(function (row) {
      var match = !query || row.lower.indexOf(query) !== -1;
      row.li.hidden = !match;
      if (match) {
        shown += 1;
      }
    });
    gamesNoMatches.hidden = shown > 0;
  }

  function buildChoices(games) {
    var fragment = document.createDocumentFragment();
    choiceRows = games.map(function (game) {
      var li = document.createElement("li");
      var label = document.createElement("label");
      var box = document.createElement("input");
      box.type = "checkbox";
      box.value = game.appid;
      box.autocomplete = "off";
      var name = document.createElement("span");
      name.className = "choice-name";
      name.textContent = game.name;
      label.appendChild(box);
      label.appendChild(name);
      if (game.done) {
        var mark = document.createElement("span");
        mark.className = "game-mark";
        mark.textContent = text.completedMark;
        label.appendChild(mark);
      }
      li.appendChild(label);
      fragment.appendChild(li);
      return { li: li, box: box, lower: game.name.toLocaleLowerCase() };
    });
    gamesList.replaceChildren(fragment);
  }

  /* Open the pop-up: for a new folder (`kind` "new") or for adding to `folder` (`kind` "add"). */
  async function openChoose(kind, folder) {
    var games = libraryGames();
    if (kind === "new") {
      if (folders.length >= maxFolders) {
        say(fill(text.limitReached, { max: maxFolders }));
        return;
      }
    } else {
      if (!folder) {
        return;
      }
      var result = await api("/folders/" + folder.id + "/games");
      if (!result.ok) {
        fail(result);
        return;
      }
      var inside = new Set(
        result.data.games.map(function (game) {
          return game.appid;
        }),
      );
      games = games.filter(function (game) {
        return !inside.has(game.appid);
      });
    }
    choosing = { kind: kind, folder: folder };
    gamesTitle.textContent =
      kind === "new"
        ? text.titleNew
        : fill(text.titleAdd, { name: folder.name });
    gamesSubmit.textContent = kind === "new" ? text.submitNew : text.submitAdd;
    nameField.hidden = kind !== "new";
    nameInput.value = "";
    nameInput.setCustomValidity("");
    gamesSearch.value = "";
    buildChoices(games);
    gamesNoMatches.hidden = true;
    updateChoiceCount();
    gamesDialog.showModal();
  }

  gamesList.addEventListener("change", updateChoiceCount);
  gamesSearch.addEventListener("input", filterChoices);
  gamesSearch.addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      event.preventDefault(); /* Enter in the search box must not create the folder. */
    }
  });
  nameInput.addEventListener("input", function () {
    checkName(nameInput, null);
  });
  gamesCancel.addEventListener("click", function () {
    gamesDialog.close();
  });
  gamesDialog.addEventListener("close", function () {
    choosing = null;
    choiceRows = [];
    gamesList.replaceChildren();
  });

  gamesForm.addEventListener("submit", async function (event) {
    event.preventDefault(); /* method="dialog" would close the pop-up before anything was saved. */
    if (!choosing || busy) {
      return;
    }
    var state = choosing;
    var appids = choiceRows
      .filter(function (row) {
        return row.box.checked;
      })
      .map(function (row) {
        return Number(row.box.value);
      });
    if (state.kind === "new" && !checkName(nameInput, null)) {
      nameInput.reportValidity();
      return;
    }
    busy = true;
    gamesSubmit.disabled = true;
    try {
      if (state.kind === "new") {
        await makeFolder(state, appids);
      } else {
        await addToFolder(state.folder, appids);
      }
    } finally {
      busy = false;
      gamesSubmit.disabled = false;
    }
  });

  async function makeFolder(state, appids) {
    var made = await api("/folders", { name: tidy(nameInput.value) });
    if (!made.ok) {
      if (NAME_CODES.indexOf(made.code) !== -1) {
        nameInput.setCustomValidity(explain(made));
        nameInput.reportValidity();
      } else {
        gamesDialog.close();
        fail(made);
      }
      return;
    }
    var added = true;
    if (appids.length) {
      var put = await api("/folders/" + made.data.id + "/games", {
        add: appids,
      });
      added = put.ok;
    }
    gamesDialog.close();
    await reloadFolders();
    /* Show the person where the new folder went: the Folders panel, with the new row in it. */
    showView("folders");
    focusFolder(made.data.id, ".folder-toggle");
    if (!added) {
      say(text.partlyMade);
    }
  }

  async function addToFolder(folder, appids) {
    if (!appids.length) {
      gamesDialog.close();
      return;
    }
    var result = await api("/folders/" + folder.id + "/games", { add: appids });
    gamesDialog.close();
    if (!result.ok) {
      fail(result);
      return;
    }
    folder.count += result.data.added;
    contents.delete(folder.id);
    render();
    loadOpen();
    focusFolder(folder.id, ".folder-toggle");
  }

  newBtn.addEventListener("click", function () {
    openChoose("new", null);
  });

  /* ---- the folder button on a library row ----------------------------------------------------------------------------------------- */

  async function openPicker(button) {
    var appid = Number(button.dataset.folderAppid);
    var li = button.closest("li");
    if (!appid || !li) {
      return;
    }
    var inside = new Set();
    if (folders.length) {
      var result = await api("/games/" + appid + "/folders");
      if (!result.ok) {
        fail(result);
        return;
      }
      inside = new Set(result.data.folder_ids);
    }
    pickerGame.textContent = li.querySelector("label span").textContent.trim();
    pickerNone.hidden = folders.length > 0;
    pickerList.hidden = folders.length === 0;
    var fragment = document.createDocumentFragment();
    folders.forEach(function (folder) {
      var item = document.createElement("li");
      var label = document.createElement("label");
      var box = document.createElement("input");
      box.type = "checkbox";
      box.autocomplete = "off";
      box.checked = inside.has(folder.id);
      box.dataset.folderId = folder.id;
      box.dataset.appid = appid;
      var name = document.createElement("span");
      name.className = "choice-name";
      name.textContent = folder.name;
      label.appendChild(box);
      label.appendChild(name);
      item.appendChild(label);
      fragment.appendChild(item);
    });
    pickerList.replaceChildren(fragment);
    pickerDialog.showModal();
  }

  /* A tick in the picker is saved at once: the box is held (disabled) while the request is out, and put back if it fails. */
  pickerList.addEventListener("change", async function (event) {
    var box = event.target;
    var folder = folders.find(function (candidate) {
      return candidate.id === Number(box.dataset.folderId);
    });
    if (!folder) {
      return;
    }
    var appid = Number(box.dataset.appid);
    var wanted = box.checked;
    box.disabled = true;
    var result = await api(
      "/folders/" + folder.id + "/games",
      wanted ? { add: [appid] } : { remove: [appid] },
    );
    box.disabled = false;
    box.focus();
    if (!result.ok) {
      box.checked = !wanted;
      fail(result);
      return;
    }
    folder.count = Math.max(
      0,
      folder.count + result.data.added - result.data.removed,
    );
    contents.delete(folder.id);
    render();
  });

  libraryList.addEventListener("click", function (event) {
    var button = event.target.closest
      ? event.target.closest(".row-folder")
      : null;
    if (button) {
      openPicker(button);
    }
  });

  /* ---- deleting ---------------------------------------------------------------------------------------------------------------------- */

  function askDelete(folder) {
    if (!folder) {
      return;
    }
    pendingDelete = folder;
    deleteText.textContent = fill(text.deleteText, { name: folder.name });
    deleteDialog.showModal();
  }

  deleteCancel.addEventListener("click", function () {
    deleteDialog.close();
  });
  deleteDialog.addEventListener("close", function () {
    pendingDelete = null;
  });
  deleteConfirm.addEventListener("click", async function () {
    var folder = pendingDelete;
    if (!folder || busy) {
      return;
    }
    busy = true;
    deleteConfirm.disabled = true;
    var result = await api("/folders/" + folder.id + "/delete", {});
    busy = false;
    deleteConfirm.disabled = false;
    deleteDialog.close();
    if (!result.ok) {
      fail(result);
      return;
    }
    folders = folders.filter(function (candidate) {
      return candidate.id !== folder.id;
    });
    open.delete(folder.id);
    contents.delete(folder.id);
    render();
    (folders.length ? foldersToggle : newBtn).focus();
  });

  /* ---- hiding a game in the library ------------------------------------------------------------------------------------------------ */

  /* library.js says when a game was hidden.
   * The counts include the game until the server is asked again, so the + of a folder is judged again now from the shorter library,
   * and the counts are fetched shortly after (a few quick hides are one request). */
  document.addEventListener("library:hidden", function () {
    render();
    window.clearTimeout(refreshTimer);
    refreshTimer = window.setTimeout(function () {
      reloadFolders(true);
    }, 400);
  });

  /* wishlist.js says a pick named a folder the server no longer knows (deleted in another tab): read the folders again, so the row goes. */
  document.addEventListener("folders:stale", function () {
    reloadFolders(true);
  });

  folders = readFolders();
  render();
})();
