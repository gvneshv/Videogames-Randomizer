/*
 * The page's small animations, in one place so the library, the wishlist and the folders panel share them (templates/index.html loads it before them).
 * Every one of them was chosen in docs/animation-preview.html, which stays the place to try a change before it goes in here:
 *
 *   Motion.odometer(el, text)          a counter whose digits roll ("12 of 148 selected", "148")
 *   Motion.completeSequence(li, kind)  the row of a game that was just completed ("completed") or bought ("bought"):
 *                                      its content squeezes into the middle, a random word of empty letters takes its place,
 *                                      a fill runs through the row around the letters, the row vanishes.
 *                                      Resolves when the row is gone.
 *   Motion.refuse(li)                  a row that was refused ("Bought" on a game Steam says is not bought yet) tilts and goes red
 *
 * Rules this file keeps:
 * - Nothing here changes what the page does or says, only how a change looks.
 *   Every caller works without this file (it checks `window.Motion`).
 * - With prefers-reduced-motion: reduce nothing travels:
 *   counters change at once, the sequence is a still word with a quick fade-in fill, a refusal only turns the row red.
 * - Colours are never written here: the shapes take `var(--color-*)` from the theme, so all three themes (and a future fourth) work unchanged.
 * - No inline style attributes (the page's Content-Security-Policy forbids them):
 *   animations are the Web Animations API, and the few static styles are in css/library.css (`.odo*`, `.fx-*`).
 * - A game's name is never put in this script's output; the random words come from static/words/*.txt, one per line.
 */
(function () {
  "use strict";

  /* How much faster than the preview's base durations everything runs.
   * The preview's "Speed" slider was left at 3x. */
  var SPEED = 3;
  /* Base durations in ms, as in the preview (the real ones are these divided by SPEED). */
  var T = {
    odometer: 420,
    squeeze: 220,
    wordFade: 380,
    holdWord: 1000,
    sweep: 800,
    holdFill: 1000,
    vanish: 320,
    wobble: 520,
    refuseFade: 700,
    refuseHold: 900,
  };
  /* Extra states of the sequence that are not durations. */
  var WORD_HEIGHT = 0.9; /* the letters are this share of the row's height */
  var OUTLINE_PX = 1;
  var SPACING_MAX_EM = 0.6; /* a word narrower than the row is spaced out to the row, but no gap grows past this many font sizes */
  var SWEEPS = ["br", "bl", "tr", "tl", "rl", "lr", "bt", "tb", "mid", "sides"];
  /* The front of a straight or diagonal fill travels in this direction, in degrees on the screen (0 = right, 90 = down). */
  var ANGLES = {
    br: 225,
    bl: 315,
    tr: 135,
    tl: 45,
    rl: 180,
    lr: 0,
    bt: 270,
    tb: 90,
  };
  var SVG_NS = "http://www.w3.org/2000/svg";

  var script = document.currentScript;
  var data = script ? script.dataset : {};

  function reduced() {
    return (
      !!window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    );
  }

  function ms(base) {
    return reduced() ? 1 : base / SPEED;
  }

  function wait(time) {
    return new Promise(function (resolve) {
      window.setTimeout(resolve, time);
    });
  }

  function ease(t) {
    return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
  }

  /* An animation's `finished` promise rejects when it is cancelled; for this file's purposes a cancelled animation is simply over. */
  function done(animation) {
    return animation.finished.then(
      function () {},
      function () {},
    );
  }

  /* ---- counters ---- */

  /* One digit is a column: a strip of 0-9 repeated five times, shown through a window one line high.
   * It always rests on the middle copy (index 20 + digit), so a roll up or down of up to nine places never runs off the strip. */
  var STRIP_BASE = 20;
  var DIGITS_IN_STRIP = 50;

  function column(digit) {
    var box = document.createElement("span");
    box.className = "odo-d";
    var strip = document.createElement("span");
    strip.className = "odo-strip";
    for (var i = 0; i < DIGITS_IN_STRIP; i += 1) {
      var cell = document.createElement("span");
      cell.textContent = String(i % 10);
      strip.appendChild(cell);
    }
    box.appendChild(strip);
    box._strip = strip;
    place(box, digit);
    return box;
  }

  /* Which digit the column stands on; `data-digit` also gives the column that digit's width (library.css). */
  function settle(box, digit) {
    box._digit = digit;
    box.dataset.digit = String(digit);
  }

  function place(box, digit) {
    settle(box, digit);
    box._strip.style.transform = at(STRIP_BASE + digit);
  }

  /* The offset is a whole number of cells of `--odo-h` (library.css), never a percentage of the 50-cell strip:
   * a percentage of a fractional height lands between two device pixels, and a column could then rest one pixel off its neighbours ("the 8 and the 1 jumped up"). */
  function at(index) {
    return "translateY(calc(var(--odo-h) * " + -index + "))";
  }

  /* The shape of a text with its digits blanked out: two texts with the same shape can be rolled into each other. */
  function shape(text) {
    return text.replace(/[0-9]/g, "#");
  }

  function render(el, text) {
    var hidden = document.createElement("span");
    hidden.className = "visually-hidden";
    hidden.textContent = text;
    var visual = document.createElement("span");
    visual.className = "odo";
    visual.setAttribute("aria-hidden", "true");
    var columns = [];
    text.split("").forEach(function (char) {
      if (/[0-9]/.test(char)) {
        var box = column(Number(char));
        columns.push(box);
        visual.appendChild(box);
      } else {
        visual.appendChild(document.createTextNode(char));
      }
    });
    el.replaceChildren(hidden, visual);
    el._odo = { text: text, hidden: hidden, columns: columns };
  }

  function roll(box, to, up) {
    var from = box._digit;
    if (from === to) {
      return;
    }
    var steps = up ? (to - from + 10) % 10 : (from - to + 10) % 10;
    var start = STRIP_BASE + from;
    var end = up ? start + steps : start - steps;
    box._strip.getAnimations().forEach(function (a) {
      a.cancel();
    });
    settle(box, to);
    var animation = box._strip.animate(
      [{ transform: at(start) }, { transform: at(end) }],
      { duration: ms(T.odometer), easing: "cubic-bezier(.3,.7,.3,1)" },
    );
    /* The strip's own style is the end state, so a cancelled or finished animation both leave the right digit showing. */
    box._strip.style.transform = at(STRIP_BASE + to);
    return animation;
  }

  /* Writes `text` into the counter `el`.
   * The digits roll up when the numbers grew and down when they shrank; a text whose shape changed (a digit more or less: 99 to 100) is written at once.
   * A screen reader reads the hidden copy of the text, never the strips. */
  function odometer(el, text) {
    text = String(text);
    var state = el._odo;
    if (
      reduced() ||
      !state ||
      shape(state.text) !== shape(text) ||
      !el.contains(state.hidden)
    ) {
      if (reduced()) {
        el._odo = null;
        el.textContent = text;
      } else {
        render(el, text);
      }
      return;
    }
    if (state.text === text) {
      return;
    }
    var before = Number(state.text.replace(/[^0-9]/g, ""));
    var after = Number(text.replace(/[^0-9]/g, ""));
    var digits = text.replace(/[^0-9]/g, "").split("");
    state.columns.forEach(function (box, i) {
      roll(box, Number(digits[i]), after > before);
    });
    state.hidden.textContent = text;
    state.text = text;
  }

  /* ---- the random word ---- */

  var wordLists = {};

  /* The words of a kind, from the file of the page's language (one per line; empty lines and lines starting with # are skipped).
   * The path comes from this script's tag with {lang} and {kind} filled in: <html lang> picks the language ("uk-UA" is "uk"),
   * and a language without a file (or a file that cannot be read) uses the default language's file, named on the tag as well.
   * If that fails too, the one fallback word on the tag keeps the sequence alive. */
  function words(kind) {
    if (!wordLists[kind]) {
      var cap = kind.charAt(0).toUpperCase() + kind.slice(1);
      var template = data.wordsPath;
      var fallback = [data["fallback" + cap] || ""];
      var lang =
        ((document.documentElement.lang || "") + "")
          .toLowerCase()
          .split("-")[0] ||
        data.wordsDefaultLang ||
        "en";
      function load(code) {
        if (!template) {
          return Promise.resolve("");
        }
        return fetch(template.replace("{lang}", code).replace("{kind}", kind), {
          credentials: "same-origin",
        }).then(function (response) {
          return response.ok ? response.text() : "";
        });
      }
      function parse(body) {
        return body
          .split("\n")
          .map(function (line) {
            return line.trim();
          })
          .filter(function (line) {
            return line && line.charAt(0) !== "#";
          });
      }
      var other = data.wordsDefaultLang || "en";
      wordLists[kind] = load(lang)
        .then(function (body) {
          var list = parse(body);
          return list.length || lang === other ? list : load(other).then(parse);
        })
        .catch(function () {
          return lang === other ? [] : load(other).then(parse);
        })
        .catch(function () {
          return [];
        })
        .then(function (list) {
          return { list: list.length ? list : fallback, last: null };
        });
    }
    return wordLists[kind];
  }

  /* One word that is not the one shown last time (when there are two or more). */
  function randomWord(kind) {
    return words(kind).then(function (entry) {
      var word;
      do {
        word = entry.list[Math.floor(Math.random() * entry.list.length)];
      } while (entry.list.length > 1 && word === entry.last);
      entry.last = word;
      return word;
    });
  }

  /* The family named by --word-font (library.css), so the choice of face is made in one place. */
  function wordFont() {
    return window
      .getComputedStyle(document.documentElement)
      .getPropertyValue("--word-font")
      .trim();
  }

  /* The font is cut into files by script, so the first word that needs one waits for it (but never for long: a slow network gets the fallback face). */
  function fontReady(word) {
    if (!document.fonts || !document.fonts.load) {
      return Promise.resolve();
    }
    return Promise.race([
      document.fonts.load("40px " + wordFont(), word).then(
        function () {},
        function () {},
      ),
      wait(1200),
    ]);
  }

  /* ---- the sequence ---- */

  function svgEl(name, attributes) {
    var node = document.createElementNS(SVG_NS, name);
    Object.keys(attributes || {}).forEach(function (key) {
      node.setAttribute(key, attributes[key]);
    });
    return node;
  }

  var runs = 0;

  /* The word layer: the letters as empty outlines on top, and under them a flood (the whole row in the accent colour)
   * that is clipped by a moving front and has the letters cut out of it, so the fill runs around them and never into them. */
  /*
   * The paint inside the outlined letters: the page's own background, so the letters look hollow to the wallpaper.
   * Plain `fill: none` is not enough: the row sits in a panel that is only 88% opaque (--panel-opacity),
   * so "empty" letters showed the panel's surface, not the wallpaper behind it.
   * body paints its background as `cover`, `fixed`, centred, so the pattern repeats that on the viewport:
   * a userSpaceOnUse pattern placed at minus this svg's viewport offset, with the image sliced to the viewport the way `cover` does.
   * Only a url() wallpaper is copied (that is all /wallpaper.css ever sets, from our own origin, so CSP allows it);
   * with none, or a background we cannot copy, the letters get the theme's plain colour, which is what the page shows then.
   * The offset is measured once, when the word is built: the row does not move while the sequence plays.
   */
  function hollowFill(svg, id) {
    var look = window.getComputedStyle(document.body);
    var url = /url\((["']?)(.*?)\1\)/.exec(look.backgroundImage || "");
    var box = svg.getBoundingClientRect();
    var vw = window.innerWidth;
    var vh = window.innerHeight;
    var pattern = svgEl("pattern", {
      id: id,
      patternUnits: "userSpaceOnUse",
      x: -box.left,
      y: -box.top,
      width: vw,
      height: vh,
    });
    pattern.appendChild(
      svgEl("rect", {
        x: 0,
        y: 0,
        width: vw,
        height: vh,
        fill: look.backgroundColor,
      }),
    );
    if (url) {
      var image = svgEl("image", {
        x: 0,
        y: 0,
        width: vw,
        height: vh,
        preserveAspectRatio: "xMidYMid slice",
      });
      image.setAttribute("href", url[2]);
      pattern.appendChild(image);
    }
    return pattern;
  }

  function buildWord(li, word, width, height) {
    var id = "fx" + (runs += 1);
    var svg = svgEl("svg", {
      class: "fx-word",
      viewBox: "0 0 " + width + " " + height,
      preserveAspectRatio: "none",
      "aria-hidden": "true",
    });
    var size = height * WORD_HEIGHT;
    var maxWidth = width - 2 * Math.min(14, width * 0.03);
    function label(attributes) {
      var node = svgEl("text", {
        x: width / 2,
        y: height / 2,
        "text-anchor": "middle",
        "dominant-baseline": "central",
        "font-size": size,
      });
      Object.keys(attributes).forEach(function (key) {
        node.setAttribute(key, attributes[key]);
      });
      node.textContent = word;
      return node;
    }
    var outline = label({
      fill: "none",
      stroke: "var(--color-text)",
      "stroke-width": OUTLINE_PX,
      "stroke-linejoin": "round",
      "vector-effect": "non-scaling-stroke",
    });
    var cut = label({
      fill: "black",
      stroke: "black",
      "stroke-width": OUTLINE_PX * 2,
    });
    svg.appendChild(outline);
    li.appendChild(svg);
    /* A long word is made smaller until it fits the row, so a narrow phone never crops it. */
    var natural = outline.getComputedTextLength
      ? outline.getComputedTextLength()
      : 0;
    if (natural > maxWidth) {
      size = (size * maxWidth) / natural;
      outline.setAttribute("font-size", size);
      cut.setAttribute("font-size", size);
    } else if (natural > 0 && word.length > 1) {
      /* A word that is narrower than the row gets room between its letters instead of empty margins:
       * the same total length on both copies of the text (outline and knock-out), letters unchanged, only the gaps.
       * The cap keeps a short word from turning into scattered letters on a wide row. */
      var target = Math.min(
        maxWidth,
        natural + (word.length - 1) * size * SPACING_MAX_EM,
      );
      [outline, cut].forEach(function (node) {
        node.setAttribute("textLength", target);
        node.setAttribute("lengthAdjust", "spacing");
      });
    }
    var defs = svgEl("defs");
    var knock = svgEl("mask", {
      id: id + "k",
      maskUnits: "userSpaceOnUse",
      x: 0,
      y: 0,
      width: width,
      height: height,
    });
    knock.appendChild(
      svgEl("rect", {
        x: 0,
        y: 0,
        width: width,
        height: height,
        fill: "white",
      }),
    );
    knock.appendChild(cut);
    var clip = svgEl("clipPath", { id: id + "c" });
    var span = 4 * (width + height);
    var front = svgEl("rect", {
      x: -span,
      y: -span,
      width: 0,
      height: 2 * span,
    });
    var dropA = svgEl("circle", { r: 0 });
    var dropB = svgEl("circle", { r: 0 });
    clip.append(front, dropA, dropB);
    defs.append(knock, clip, hollowFill(svg, id + "p"));
    var flood = svgEl("g", { mask: "url(#" + id + "k)" });
    flood.appendChild(
      svgEl("rect", {
        x: 0,
        y: 0,
        width: width,
        height: height,
        fill: "var(--color-accent)",
        "clip-path": "url(#" + id + "c)",
      }),
    );
    svg.insertBefore(defs, outline);
    svg.insertBefore(flood, outline);
    outline.setAttribute("fill", "url(#" + id + "p)");
    return {
      svg: svg,
      outline: outline,
      flood: flood,
      front: front,
      dropA: dropA,
      dropB: dropB,
      span: span,
    };
  }

  /* Moves the fill's front to progress t (0..1). */
  function setFront(layer, mode, t, width, height) {
    var e = ease(t);
    layer.dropA.setAttribute("r", 0);
    layer.dropB.setAttribute("r", 0);
    layer.front.setAttribute("width", 0);
    if (mode === "mid") {
      layer.dropA.setAttribute("cx", width / 2);
      layer.dropA.setAttribute("cy", height / 2);
      layer.dropA.setAttribute("r", (Math.hypot(width, height) / 2 + 4) * e);
      return;
    }
    if (mode === "sides") {
      var reach = (width / 2 + height) * e;
      layer.dropA.setAttribute("cx", 0);
      layer.dropA.setAttribute("cy", height / 2);
      layer.dropA.setAttribute("r", reach);
      layer.dropB.setAttribute("cx", width);
      layer.dropB.setAttribute("cy", height / 2);
      layer.dropB.setAttribute("r", reach);
      return;
    }
    var degrees = ANGLES[mode];
    var radians = (degrees * Math.PI) / 180;
    var dx = Math.cos(radians);
    var dy = Math.sin(radians);
    var projections = [0, width * dx, height * dy, width * dx + height * dy];
    var low = Math.min.apply(null, projections);
    var high = Math.max.apply(null, projections);
    var distance = low + (high - low) * e + (t >= 1 ? 2 : 0);
    layer.front.setAttribute("width", layer.span);
    layer.front.setAttribute(
      "transform",
      "translate(" +
        dx * distance +
        " " +
        dy * distance +
        ") rotate(" +
        degrees +
        ")",
    );
  }

  /* requestAnimationFrame over `duration` ms (already divided by the speed); the last step is exactly 1. */
  function frames(duration, step) {
    return new Promise(function (resolve) {
      var start = performance.now();
      function tick(now) {
        var t = Math.min(1, (now - start) / duration);
        step(t);
        if (t < 1) {
          window.requestAnimationFrame(tick);
        } else {
          resolve();
        }
      }
      window.requestAnimationFrame(tick);
    });
  }

  /* The row's own children go into one box, so they can be squeezed together; the box is dissolved again at the end. */
  function wrap(li) {
    var box = document.createElement("div");
    box.className = "fx-content";
    while (li.firstChild) {
      box.appendChild(li.firstChild);
    }
    li.appendChild(box);
    return box;
  }

  function unwrap(li, box) {
    while (box.firstChild) {
      li.insertBefore(box.firstChild, box);
    }
    box.remove();
  }

  function completeSequence(li, kind) {
    if (!li || li.classList.contains("fx-playing")) {
      return Promise.resolve();
    }
    var width = li.clientWidth;
    var height = li.clientHeight;
    var mode = SWEEPS[Math.floor(Math.random() * SWEEPS.length)];
    var box = null;
    var layer = null;
    var rowHeight = li.offsetHeight;
    var quick = reduced();
    li.classList.add("fx-playing");

    function cleanup() {
      li.getAnimations().forEach(function (a) {
        a.cancel();
      });
      if (box) {
        box.getAnimations().forEach(function (a) {
          a.cancel();
        });
        unwrap(li, box);
      }
      if (layer) {
        layer.svg.remove();
      }
      li.classList.remove("fx-playing");
    }

    return randomWord(kind)
      .then(function (word) {
        return fontReady(word).then(function () {
          return word;
        });
      })
      .then(function (word) {
        box = wrap(li);
        /* 1. the content squeezes into the middle and goes */
        var squeeze = quick
          ? Promise.resolve()
          : done(
              box.animate(
                [
                  { transform: "scaleX(1)", opacity: 1 },
                  { transform: "scaleX(0)", opacity: 0 },
                ],
                {
                  duration: ms(T.squeeze),
                  easing: "ease-in",
                  fill: "forwards",
                },
              ),
            );
        return squeeze.then(function () {
          box.classList.add("fx-gone");
          return word;
        });
      })
      .then(function (word) {
        /* 2. the word of empty letters fades in, already at its final size and spacing.
         *    No scaling: a transform on SVG text makes the browser lay the glyphs out anew at each size, which read as a twitch. */
        layer = buildWord(li, word, width, height);
        setFront(layer, mode, 0, width, height);
        return done(
          layer.outline.animate([{ opacity: 0 }, { opacity: 1 }], {
            duration: ms(T.wordFade),
            fill: "both",
          }),
        );
      })
      .then(function () {
        return wait(ms(T.holdWord));
      })
      .then(function () {
        /* 3. the fill runs around the letters; with reduced motion it only fades in */
        if (quick) {
          layer.dropA.setAttribute("cx", width / 2);
          layer.dropA.setAttribute("cy", height / 2);
          layer.dropA.setAttribute("r", width + height);
          return done(
            layer.flood.animate([{ opacity: 0 }, { opacity: 1 }], {
              duration: 200,
              fill: "both",
            }),
          );
        }
        return frames(ms(T.sweep), function (t) {
          setFront(layer, mode, t, width, height);
        });
      })
      .then(function () {
        return wait(ms(T.holdFill));
      })
      .then(function () {
        /* 4. the row goes, the way a removed row goes */
        return done(
          li.animate(
            [
              { height: rowHeight + "px", opacity: 1 },
              { height: "0px", opacity: 0 },
            ],
            { duration: ms(T.vanish), easing: "ease-in", fill: "forwards" },
          ),
        );
      })
      .then(
        function () {
          cleanup();
        },
        function () {
          cleanup();
        },
      );
  }

  /* ---- a refusal ---- */

  function refuse(li) {
    if (!li) {
      return Promise.resolve();
    }
    li.classList.add("fx-refused");
    li.animate(
      [
        {
          backgroundColor:
            "color-mix(in srgb, var(--color-error) 45%, transparent)",
        },
        {
          backgroundColor:
            "color-mix(in srgb, var(--color-error) 22%, transparent)",
        },
      ],
      { duration: ms(T.refuseFade) },
    );
    wait(ms(T.refuseHold)).then(function () {
      li.classList.remove("fx-refused");
    });
    if (reduced()) {
      return Promise.resolve();
    }
    return done(
      li.animate(
        [0, -1.6, 1.4, -0.9, 0.5, 0].map(function (angle) {
          return { transform: "rotate(" + angle + "deg)" };
        }),
        { duration: ms(T.wobble), easing: "ease-in-out" },
      ),
    );
  }

  window.Motion = {
    odometer: odometer,
    completeSequence: completeSequence,
    refuse: refuse,
  };

  /* Warm the font up, so the first completed game does not wait for it. */
  fontReady("A");
})();
