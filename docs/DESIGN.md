# Color palettes

The three themes of the app, as defined in `app/static/css/themes.css` (keep the two in sync). `midnight` is the dark default, `console` is the light theme
and `neon` is the secret dark theme. The tokens are swapped by the `data-theme` attribute on `<html>`.

| Token               | `midnight` (dark, default) | `console` (light) | `neon` (dark, secret) |
|---------------------|----------------------------|-------------------|-----------------------|
| `--color-bg`        | `#100C08`                  | `#F4C2C2`         | `#141414`             |
| `--color-surface`   | `#111117`                  | `#F4F0EC`         | `#1E1E1E`             |
| `--color-border`    | `#F4C431`                  | `#8B004B`         | `#FF2E63`             |
| `--color-text`      | `#EDEAE0`                  | `#2A3439`         | `#EDEDED`             |
| `--color-muted`     | `#7FADAA`                  | `#702963`         | `#DDA8CF`             |
| `--color-accent`    | `#FF7538`                  | `#004225`         | `#00BFFF`             |
| `--color-on-accent` | `#100C08`                  | `#E4D00A`         | `#1E1E1E`             |
| `--color-error`     | `#F08080`                  | `#66023C`         | `#FF6B6B`             |
| `--color-score-good`| `#5BD67A`                  | `#1F7A3A`         | `#39E07A`             |
| `--color-score-ok`  | `#FFD166`                  | `#8A5A00`         | `#FFD23F`             |
| `--color-score-bad` | `#FF5C5C`                  | `#B3261E`         | `#FF5C7A`             |
| `--tier-1` (copper) | `#D8804F` | `#A8522A` | `#D8804F` |
| `--tier-2` (bronze) | `#C9A06B` | `#8A6A3B` | `#C9A06B` |
| `--tier-3` (silver) | `#BFC7D1` | `#5F6B78` | `#BFC7D1` |
| `--tier-4` (gold) | `#FFD24A` | `#8A6A00` | `#FFD24A` |
| `--tier-5` (emerald) | `#4FD28A` | `#1B7F4B` | `#4FD28A` |
| `--tier-6` (sapphire) | `#5AA9FF` | `#1766C2` | `#5AA9FF` |
| `--tier-7` (amethyst) | `#B882F0` | `#7A3FC0` | `#B882F0` |
| `--tier-8` (ruby) | `#FF5C7A` | `#C2183A` | `#FF5C7A` |
| `--tier-9` (diamond) | `#7FE7F5` | `#0F7488` | `#7FE7F5` |
| `--matrix-bg` | `#04120A` | `#04120A` | `#04120A` |
| `--matrix-glyph` | `#1FE06A` | `#1FE06A` | `#1FE06A` |
| `--matrix-head` | `#D8FFE6` | `#D8FFE6` | `#D8FFE6` |
| `--glow`            | `55%`                      | `0%`              | `70%`                 |

`--color-score-*` are the three bands of a rating (the Metacritic pill: 75 and over good, 50 to 74 ok, below 50 bad). They are separate from `--color-accent` on purpose:
on `console` the accent is green too, so a good score drawn in the accent looked like any other link. Each is at least 4.5:1 on `--color-surface`
(midnight 10.2 / 13.1 / 6.2, console 4.75 / 5.2 / 5.8, neon 9.6 / 11.5 / 5.6), and the pill always carries the number, so colour is never the only signal.

`--tier-1` to `--tier-9` colour the achievement tiles (js/achievements.js, css/achievements.css): the ring and the icon tint of a tile take the colour of its step on the scale,
copper, bronze, silver, gold, emerald, sapphire, amethyst, ruby, diamond. A family with fewer than nine steps spreads its steps over the scale (`app/achievements/catalogue.py`, `_levels`),
so the last step is always the diamond. They are graphical objects, so the bar is 3:1 on `--color-surface`: midnight 6.3 to 13.1, console 4.4 to 5.6, neon 5.6 to 11.6 (computed with the WCAG formula here, not measured on screen).
The step number and name are in the tile's tooltip and in the dialog, so colour is never the only signal. The values are ours in every theme.

`--matrix-bg`, `--matrix-glyph` and `--matrix-head` colour the loading screen of the game card, the falling characters drawn by js/matrix-rain.js on a canvas (it reads them from its own computed style).
They are the same in all three themes on purpose: the screen is meant to look like green rain on black wherever it appears. It is decoration only (`aria-hidden`, no text), so no contrast bar applies;
it is covered for a moment and never carries information. With `prefers-reduced-motion` it is one still picture.

`--glow` is not a color but a strength: the percentage of `--color-accent` mixed into a `text-shadow` with `color-mix`, so light text on a dark background gets a halo and the light theme gets none
(a halo on a light page only blurs the letters). The account ID uses two layers: a tight one at `--glow` and a wide 20px one at `calc(var(--glow) * 10)`, which the browser clamps to 100%, so it is
full strength on midnight and neon and zero on console (checked in Chromium; the clamping is what makes the trick work, so recheck it in Firefox and Safari). `--color-error` was added when theming was implemented, because the old hard-coded
`#b00020` is unreadable on dark backgrounds. It is the owner's pick for `midnight` and `console` (2026-12-22) and ours for `neon`, chosen only for contrast.
`--color-score-*` are ours in every theme.

**Character:** `midnight` is a warm near-black with a gold outline and
an orange accent. `console` is a rose-pink light theme on a cream panel with a deep
forest-green accent, plum text for secondary lines and yellow button text. `neon` is near-black with a hot-pink
outline and electric-blue accent.

**Measured contrast (WCAG 2.x ratios; text needs 4.5:1, UI boundaries 3:1):**

| Pair                     | `midnight` | `console` | `neon` |
|--------------------------|-----------:|----------:|-------:|
| text on bg               | 16.2       | 8.1       | 15.7   |
| text on surface          | 15.6       | 11.2      | 14.2   |
| muted on bg              | 7.85       | 6.1       | 9.3    |
| muted on surface         | 7.6        | 8.5       | 8.4    |
| accent on bg             | 7.3        | 7.4       | 8.7    |
| accent on surface        | 7.0        | 10.3      | 7.9    |
| on-accent on accent      | 7.3        | 7.4       | 7.9    |
| border on bg             | 11.9       | 6.1       | 5.1    |
| border on surface        | 11.45      | 8.4       | 4.6    |
| error on bg              | 7.5        | 8.1       | 6.6    |
| error on surface         | 7.3        | 11.3      | 6.0    |

Every pair passes AA; nothing needs a caveat on contrast alone.

**Usage rules and known limitations:**

- Button/control outlines use `--color-accent` (not `--color-border`) so they stay
  clearly visible; `--color-border` is for panel outlines and dividers.
- In `neon` the border is a saturated pink-red and the error color is a nearby
  red. Errors must never rely on color alone: the message text itself says what
  went wrong, and templates may add an icon or label.
- In `console`, `--color-border` (`#8B004B`, a deep magenta) and `--color-muted` (`#702963`, a plum) are two different colors since 2026-12-22; before that they were the same.
- The **account ID** has no background: it is drawn in the pixel font in `--color-accent` with a glow (`--glow`), small, and has no border or outline on hover or tap; only keyboard focus draws a solid accent ring. Accent on bg
  passes AA in all three themes (table above). When copied, the ID turns transparent and the word "COPIED!" is spelled over it letter by letter for two seconds in the same font and color.
  The main title (`.brand-title`) uses the same pixel font; the small top-left site name stays in the normal font on purpose, because it is a navigation label that must stay readable at small sizes. Legal pages use only the normal tokens (`--color-border` for table lines and the contents box, `--color-accent` tints for table headers and the note).
- **Header over a wallpaper** (small screens only, `max-width: 52rem` or `max-height: 34rem`): the title and the theme switch each get a dark brush stroke behind them (`.site-title::before`, `.theme-toggle::before` in `app.css`). The strokes are masks (`img/brush-title.svg`, `img/brush-toggle.svg`) painted in `--on-bg-brush`; `--on-image-brush` (themes.css) is the colour, and `/wallpaper.css` supplies the mask URLs (`--on-bg-brush-title`, `--on-bg-brush-toggle`), so a visitor without a wallpaper draws nothing and downloads nothing. The SVGs are original artwork drawn in code (no third-party image); to widen the effect to large screens, move the `@media` condition, nothing else.

## Source list

The original candidate list the themes were chosen from. The final themes above are owner-supplied and no longer all derive from it;
it is kept for reference if a theme is adjusted or a new one added.

```
#21F1A8 / #171717        #FD1843 / #FFF9FA        #3C1A47 / #B6FF00
#004741 / #F0EDE4        #E4FD97 / #2D3E2C        #FFFDF1 / #59C749
#FFBE0B / #2A2312        #141414 / #2BEE34        #FF4103 / #001621
#FFC6A8 / #741A2F

#2C3333 #395B64 #A5C9CA #E7F6F2
#041C32 #04293A #064663 #ECB365
#9A0680 #79018C #4C0070 #160040
#1C0C5B #3D2C8D #916BBF #C996CC
#0F044C #141E61 #787A91 #EEEEEE
#171717 #444444 #DA0037 #EDEDED
#222831 #393E46 #FFD369 #EEEEEE
#DDDDDD #222831 #30475E #F05454
```