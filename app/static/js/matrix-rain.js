/*
 * Falling characters on a canvas: the loading screen of the game card (js/game-card.js, css/library.css: .gc-loading).
 *
 * The same characters as the little running row in the card's content-warnings field (MATRIX_CHARS there; tests/api/test_folders_page.py keeps the two equal),
 * but many columns at once, falling, with a bright head and a trail that fades.
 *
 * window.MatrixRain.start(canvas) draws into `canvas` and returns a function that stops it.
 * - The colours are not here: they are the theme tokens --matrix-bg, --matrix-glyph and --matrix-head (css/themes.css),
 *   read from the canvas's own computed style when it starts.
 * - The canvas is sized to its box (and again when the box changes) at up to twice the pixel density: sharper text, but the cost of the pixels stays bounded.
 * - For people who asked for less motion (prefers-reduced-motion) nothing moves: one still picture of the rain is drawn, so the screen still looks like the animation.
 * One timer, no requestAnimationFrame: the rain does not need 60 pictures a second, and a timer of about 18 a second costs a fraction of the work.
 * Nothing is loaded from anywhere and nothing is stored.
 */
(function () {
  "use strict";

  var CHARS =
    "アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワヲン";
  var FONT_PX = 16;
  var TICK_MS = 55;
  /* How much of the old picture each tick paints over: the smaller, the longer the trail. */
  var FADE = 0.14;
  var MAX_DENSITY = 2;

  function pick() {
    return CHARS.charAt(Math.floor(Math.random() * CHARS.length));
  }

  function token(style, name, fallback) {
    var value = style.getPropertyValue(name).trim();
    return value || fallback;
  }

  function start(canvas) {
    var context = canvas.getContext("2d");
    if (!context) {
      return function () {};
    }
    var style = window.getComputedStyle(canvas);
    var background = token(style, "--matrix-bg", "#000000");
    var glyph = token(style, "--matrix-glyph", "#00cc44");
    var head = token(style, "--matrix-head", "#ffffff");
    var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    var width = 0;
    var height = 0;
    var rows =
      []; /* per column: the row the head is on (negative: not started yet) */
    var last =
      []; /* per column: the character the head drew last, repainted in the trail colour */
    var timer = null;
    var observer = null;

    function measure() {
      var box = canvas.getBoundingClientRect();
      var density = Math.min(window.devicePixelRatio || 1, MAX_DENSITY);
      width = box.width;
      height = box.height;
      canvas.width = Math.max(1, Math.round(width * density));
      canvas.height = Math.max(1, Math.round(height * density));
      context.setTransform(density, 0, 0, density, 0, 0);
      context.font =
        "500 " +
        FONT_PX +
        'px "M PLUS 1 Code", ui-monospace, "Cascadia Mono", Consolas, monospace';
      context.textBaseline = "top";
      context.fillStyle = background;
      context.fillRect(0, 0, width, height);
      var columns = Math.ceil(width / FONT_PX);
      rows = [];
      last = [];
      for (var i = 0; i < columns; i += 1) {
        /* Staggered starts, so the screen fills like rain and not like a curtain. */
        rows.push(-Math.floor(Math.random() * (height / FONT_PX) * 0.5));
        last.push("");
      }
    }

    function tick() {
      context.globalAlpha = FADE;
      context.fillStyle = background;
      context.fillRect(0, 0, width, height);
      context.globalAlpha = 1;
      for (var i = 0; i < rows.length; i += 1) {
        var x = i * FONT_PX;
        var y = rows[i] * FONT_PX;
        if (rows[i] >= 0 && last[i]) {
          /* The old head becomes part of the trail. */
          context.fillStyle = glyph;
          context.fillText(last[i], x, y - FONT_PX);
        }
        if (rows[i] >= 0 && y < height) {
          last[i] = pick();
          context.fillStyle = head;
          context.fillText(last[i], x, y);
        }
        /* Past the bottom, a column starts again at the top - not all at once, so the rain stays uneven. */
        if (y > height && Math.random() > 0.96) {
          rows[i] = 0;
        } else {
          rows[i] += 1;
        }
      }
    }

    /* Run `count` pictures at once.
       The rain is drawn ahead before the first paint, so the screen opens already full of falling characters instead of filling up from one lone column. */
    function warm(count) {
      for (var step = 0; step < count; step += 1) {
        tick();
      }
    }

    function visibleRows() {
      return Math.ceil(height / FONT_PX);
    }

    measure();
    /* For reduced motion this is the one and only picture, about as full as the rain gets. */
    warm(visibleRows() * 2);
    if (!still) {
      timer = window.setInterval(tick, TICK_MS);
    }
    if (typeof window.ResizeObserver === "function") {
      observer = new window.ResizeObserver(function () {
        measure();
        warm(visibleRows() * 2);
      });
      observer.observe(canvas);
    }

    return function stop() {
      if (timer !== null) {
        window.clearInterval(timer);
        timer = null;
      }
      if (observer) {
        observer.disconnect();
        observer = null;
      }
      context.clearRect(0, 0, canvas.width, canvas.height);
    };
  }

  window.MatrixRain = { chars: CHARS, start: start };
})();
