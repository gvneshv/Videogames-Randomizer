/*
 * The "clear" button inside every search field (the `search_box` macro in templates/index.html).
 *
 * All this script does is the click: it empties the field, tells the page's own search code by firing the same "input" event typing would
 * (library.js, wishlist.js and folders.js all filter on it, so none of them needs to know this button exists) and puts the cursor back in the field.
 * Whether the button is visible is CSS's business (:placeholder-shown in css/library.css), so it can never disagree with the field.
 * One delegated listener, so a box added later works without any wiring.
 */
(function () {
  "use strict";

  document.addEventListener("click", function (event) {
    var target = event.target;
    var button =
      target && target.closest ? target.closest(".search-clear") : null;
    if (!button) {
      return;
    }
    var box = button.closest(".search-box");
    var field = box ? box.querySelector("input") : null;
    if (!field) {
      return;
    }
    field.value = "";
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.focus();
  });
})();
