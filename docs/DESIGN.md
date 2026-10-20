# Design decisions

Living reference for decisions made outside of code. Update this alongside the code that implements each
decision.

## Authentication model: Steam-only, no passwords

**Decision:** Linking a Steam account *is* registration. There is no
separate username/password system. `User.steamid` is the account's
identity; "unlink" and "logout" are the same action.

**Why:** avoids ever storing or being responsible for password/email
credentials — no hashing, no breach exposure, no password-reset flow to
build. One Steam account maps to exactly one site account by construction.

**The one real cost:** a first-time visitor's very first action being
"link your Steam account" can read as a phishing pattern if it isn't
explained clearly. Mitigation is UX, not architecture:
- A plain-language landing/explainer step before the Steam redirect —
  state clearly that only the public game list is read, nothing else.
- Consider a screenshot of what the Steam consent screen looks like, so
  it's not a surprise mid-flow.

**Status:** already implemented as of MVP slice 1 (`app/steam/auth.py`,
`app/routers/auth.py`). The explainer/landing copy is a frontend-slice task, not
yet built.

## Database: one shared DB, not one per user

**Decision:** single database. `Game` is a shared catalog table (keyed by
Steam appid, not name — see below); `UserGame` is the per-user join table
carrying each user's own flags.

**Why:** per-user databases would mean per-user migrations, connection
pool exhaustion under concurrency, and backup/ops complexity that scales
with user count — there's no point at this project's scale where that
trade is worth it.

**Games are keyed by Steam appid, not name:** deliberate, since remasters/
remakes/reboots frequently share an identical display name (e.g. multiple
"Modern Warfare" titles) but always have distinct Steam appids.

**Status:** implemented as of MVP slice 2.

## Internationalization: English + Ukrainian (more may follow)

**Decision:** use `gettext`-style `.po`/`.mo` files via Babel's Jinja2
extension, rather than a flat JSON/dict lookup.

**Why:** Ukrainian plural rules are more complex than English's (distinct
forms for counts like 1, 2–4, and 5+). A naive dict-based lookup handles
this incorrectly; gettext/Babel's plural-rule support handles it correctly
out of the box, and the setup cost over a flat dict is small.

**Status:** not yet implemented — planned for the frontend/UI slice.

## Theming: CSS custom properties, `data-theme` attribute

**Decision:** design tokens (`--color-bg`, `--color-surface`, `--color-text`,
`--color-muted`, `--color-border`, `--color-accent`, `--color-on-accent`) are
defined once per theme and swapped by a `data-theme` attribute on `<html>`.
Stored in `localStorage` for now; can move to a per-user profile setting once
that's useful. On first visit, default to the OS preference via
`prefers-color-scheme`, then let the user override it.

**Themes chosen** by the project owner (`midnight` and `console` were hand-tuned after a
first round; `neon` was picked from a shortlist).
Implemented in `app/static/css/themes.css`; keep the two in sync.

| Token               | `midnight` (dark, default) | `console` (light) | `neon` (dark, secret) |
|---------------------|----------------------------|-------------------|-----------------------|
| `--color-bg`        | `#0D1117`                  | `#F4D6DA`         | `#141414`             |
| `--color-surface`   | `#161B22`                  | `#FDF2EB`         | `#1E1E1E`             |
| `--color-border`    | `#F9AE2F`                  | `#8A3450`         | `#FF2E63`             |
| `--color-text`      | `#F0F6FC`                  | `#21212D`         | `#EDEDED`             |
| `--color-muted`     | `#7FADAA`                  | `#8A3450`         | `#DDA8CF`             |
| `--color-accent`    | `#FF7A00`                  | `#174820`         | `#00BFFF`             |
| `--color-on-accent` | `#0D1117`                  | `#FFCD08`         | `#1E1E1E`             |
| `--color-error`     | `#FF6B6B`                  | `#B00020`         | `#FF6B6B`             |

`--color-error` was added when theming was implemented, because the old hard-coded
`#b00020` is unreadable on dark backgrounds. It is our own pick per theme (not
from the owner's shortlist), chosen only for contrast.

**Character:** `midnight` is GitHub-dark-style near-black with an amber outline and
an orange accent. `console` is a warm blush-and-cream light theme with a deep
forest-green accent and yellow button text. `neon` is near-black with a hot-pink
outline and electric-blue accent.

**Rejected along the way:** a cyan/coral `console` variant (coral text on cyan was
2.5:1, on its teal surface 1.2:1, unreadable) and an earlier `midnight` whose orange
body text failed AA on the card surface (3.6:1).

**Measured contrast (WCAG 2.x ratios; text needs 4.5:1, UI boundaries 3:1):**

| Pair                     | `midnight` | `console` | `neon` |
|--------------------------|-----------:|----------:|-------:|
| text on bg               | 17.4       | 11.7      | 15.7   |
| text on surface          | 15.9       | 14.5      | 14.2   |
| muted on bg              | 7.6        | 5.8       | 9.3    |
| muted on surface         | 7.0        | 7.1       | 8.4    |
| accent on bg             | 7.2        | 7.8       | 8.7    |
| accent on surface        | 6.6        | 9.6       | 7.9    |
| on-accent on accent      | 7.2        | 7.05      | 7.9    |
| border on bg             | 10.0       | 5.8       | 5.1    |
| error on bg              | 6.8        | 5.4       | 6.6    |
| error on surface         | 6.2        | 6.65      | 6.0    |

Every pair passes AA; nothing needs a caveat on contrast alone.

**Usage rules and known limitations:**

- Button/control outlines use `--color-accent` (not `--color-border`) so they stay
  clearly visible; `--color-border` is for panel outlines and dividers.
- In `neon` the border is a saturated pink-red and the error color is a nearby
  red. Errors must never rely on color alone: the message text itself says what
  went wrong, and templates may add an icon or label.
- In `console`, `--color-border` and `--color-muted` are the same color by design.

**Status:** implemented. The page header has a **switch** that flips between
`midnight` and `console` (only two public themes, so a dropdown would be overkill). Its label
("Dark mode" / "Light mode") and knob position are drawn by CSS from `<html data-theme>`, so they are
correct on first paint and can't go stale. The
choice is saved in `localStorage`, falling back to the OS light/dark preference, then `midnight`.

### Secret theme (`neon`) and the first achievement

`neon` is not in the picker for ordinary visitors. Entering the Konami code on any page
(up up down down left right left right B A, desktop keyboard only) unlocks it:

- the theme switches to `neon`, and the header switch is replaced by a dropdown listing
  Midnight, Console and Neon (an on/off switch can't express three states), with Neon selected;
- the first time only, an achievement toast ("30 lives") is shown;
- the unlock is remembered **per browser** in `localStorage` (`unlockedThemes`), so
  it is not tied to the Steam account and disappears if the user clears site data.

**Reverting:** choose Midnight or Console in the dropdown. Neon stays listed once unlocked
(and the dropdown stays instead of the switch), and entering the code again switches back
to it without a second toast.
A saved `neon` choice is ignored (falls back to the OS preference) if it is not
unlocked, so tampering with storage cannot expose the theme. To test from scratch, run
`localStorage.removeItem("unlockedThemes")` in the browser console and reload.

Code: `app/static/js/theme.js` (secret-theme registry, `window.AppTheme.unlock`) and
`app/static/js/konami.js` (key matching, toast). The code is matched with a sliding
window over the last ten keys, so a fumbled extra key before the real sequence doesn't break it.
Toast strings live in `data-*` attributes on `#toast` in `base.html`.

### 404 page

Browser navigation to a missing page gets a themed 404 (`app/templates/404.html`) with a
link to `/`. The wording depends on the session ("Back to your library" when logged in,
"Back to the main page" otherwise); both go to `/`, which already shows the library or the
login page. Requests that don't ask for HTML (fetch/API) and misses under `/static`
keep the default JSON 404.

## Page layout

The page is an **app shell**: header, a workspace of translucent panels, footer. It fills the
viewport exactly (`height: 100dvh`) so the page itself never scrolls; the game list scrolls
inside its own panel. That is what makes a 1-2k+ game library usable on one screen, and it
adapts to any monitor height. Below ~52rem wide the shell relaxes into a normal scrolling,
stacked page (a fixed-height shell is unusable on a phone).

- **Left panel (library, logged in only):** title, search box, `Select all` / `Deselect all` /
  `Apply`, a live "N of M selected" readout, and the scrolling checklist. Search only hides rows; it never changes ticks.
  Select/Deselect act on the rows currently shown (their buttons show the count while a
  search is active), so a filtered "Deselect all" can't wipe the whole library. The readout counts every ticked game
  (saved or not, hidden by a search or not); while ticks differ from what is saved the status
  line says "Unsaved changes" and Apply is enabled. (An earlier version put the number of
  *pending changes* on the Apply button; it was confusing, so the button now carries no number.)
  Pending changes always include hidden rows.
  Trying to leave with unapplied ticks (pick a game, fetch games, log out, follow a link) is intercepted
  and a "Changes not applied" dialog with a "Got it" button is shown instead; the page doesn't reload and
  focus moves to Apply. The browser's native leave-page prompt (which can't be customized) remains only as
  a fallback for closing the tab, reloading or typing a new address. Rendering is plain DOM (no virtualization): revisit only
  if it proves sluggish on very large libraries.
- **"No games fetched yet" dialog:** pressing "Pick a game" with an empty library opens the same kind of dialog as "Changes not applied"
  (centered, page dimmed) with a "Got it" button and a primary "Fetch my games" button, instead of an inline red line. The server renders it
  with `open`, and `auto-open-dialog.js` reopens it as a real modal, so the message is still visible without script. "Every game is unticked"
  stays an inline message because the library panel, where the fix is, must remain visible beside it.
- **Main panel:** site title, user line (Steam display name), pool counter, Fetch / Pick, and two logout buttons: "Log out" (this
  browser) and "Log out on all devices" (see docs/ARCHITECTURE.md, section 2). Both are forms that POST, not links.
  Pages without a sidebar (logged out, result, 404) show it as a single centered panel.
- **Right panel (planned, not built):** user settings (content warnings such as spiders or
  snakes, platform/console availability, ...). The grid only needs one more column when it exists.
- **Footer:** a panel like the others (same translucent surface and theme colors, so it stays readable
  over any background), with a gap above it. Holds the independence/trademark disclaimer and a "made by"
  link. Privacy policy and terms links are not added yet because those pages don't exist (no dead links).
- **Background image:** one attribute controls it. `<html data-bg="image">` (set in `base.html`) makes
  `app.css` use the image (`--bg-image`, currently `/static/img/bg.png`) *and* makes `themes.css` switch
  the text drawn directly on the background (site title, theme switch) to fixed light colors
  (`--on-bg-*`) instead of following the theme. Both hang off the same attribute so they can't get out of
  step; remove the attribute for a plain-color background. (An earlier version set `--bg-image` directly,
  which showed the image but left the title in the light theme's dark text on the image's darkened
  corners.) A different image, such as a user's generated collage, is a per-page override of
  `--bg-image` on `<html>`. This relies on the collage generator darkening the corners where the title
  and switch sit; an arbitrary uploaded image would need a scrim.
- **Panels are semi-transparent** (`--panel-opacity`, default 88%) and the page background is a
  hook (`--bg-image`, default none = the theme's plain color), so a custom background image can be
  added later without touching layout. Whether to use one is undecided.

The user's display name (`User.persona_name`) comes from the Steam Web API
(`GetPlayerSummaries`) at login and on every library refresh, best-effort: a failure keeps the old
name. Existing users show "SteamID ..." until their next login or refresh. It is display only,
because people can rename themselves.

## Naming and legal

- Valve's terms do not allow "Steam" in the product name, so the name is a placeholder:
  **Videogames Randomizer**. It lives in one setting (`site_name` in `app/config.py`, override
  with the `SITE_NAME` env var) and every template reads it, so renaming is a one-line change.
  Copy elsewhere still says "Steam" where it names the service being connected to; review that
  wording against Valve's terms before launch.
- The login button must be Valve's official "Sign in through Steam" image, unaltered (no
  resizing, recoloring or filters). Valve offers two sizes: `sits_01.png` (longer, narrower, the full "Sign in through Steam" text) and
  `sits_02.png` (shorter, broader). We use `sits_01.png`, saved as `app/static/img/sits_01.png`; no CSS may
  target it. The file must be downloaded from Valve itself.
- The footer disclaimer wording is ours, not Valve's.

## Custom collage background (engine built, not yet connected to the site)

A background generated from the user's own game covers, using a fixed look (rows of covers, the whole
collage tilted -50 degrees, corners darkened) with no user-facing options. The two standalone scripts
(`download_covers.py`, `make_wallpaper.py`) were reworked into the app:

- `app/wallpaper/engine.py` - pure rendering: `clamp_size`, `slots_needed`, `render_wallpaper`, `encode_jpeg`.
- `app/wallpaper/covers.py` - appid-based cover download (`pick_appids`, `fetch_covers`).
- `app/wallpaper/job.py` - `build_wallpaper(appids, width, height, seed) -> JPEG bytes`, the one entry point
  the web layer will call; one build at a time per process.
- `app/wallpaper/cli.py` - developer tool to try it on a real library:
  `poetry run python -m app.wallpaper.cli --steamid <id> --size 3840x2160 --out wallpaper.jpg`.

**What changed versus the original scripts, and why**

- Keyed by appid, not name: the app already has them, so the per-game Store search (extra requests, wrong-title
  matches) is gone.
- Only as many covers as the layout can show (`slots_needed`, at most 150), randomly sampled, instead of
  everything: a library of thousands costs no more than one of a few hundred.
- Nothing is cached on disk: covers are decoded, shrunk to ~315 px tall and held in memory for one render.
  Only the finished wallpaper is meant to be stored (by the caller).
- 1x covers (`library_600x900.jpg`, 600x900) first, the 2x file (1200x1800) as fallback. **The 1x filename was not
  verified from the development sandbox; confirm it against a few real appids.**
- No numpy (Pillow only): the corner-darkening mask is smooth, so it is computed on a 1/8-size grid and scaled up.
  Checked against the original numpy implementation: at most 2/255 difference, mean 0.28.
- No rotated canvas: output pixels are sampled straight from the unrotated collage with one affine transform
  (pixel-identical to rotate-with-expand then center-crop in the comparison test), so the huge intermediate
  image never exists.
- The seed is a parameter (the original fixed it at 42, giving every user the same layout).
- Saved as JPEG (the original wrote a PNG, where `quality` is ignored).
- Unused options (vertical layout, large/mixed covers, per-cover darkening, soften, gap) were dropped.
- The requested screen size is untrusted browser input and is clamped before anything is allocated
  (max 3840x2160, aspect ratio kept; tiny screens are scaled up to about 720p worth of pixels).

**Measured** (150 synthetic 1200x1800 covers, no network, this sandbox's CPU; rough, real art compresses worse):

| | original script | reworked |
|---|---|---|
| 3840x2160 | 8.8 s, 1127 MB peak, 4.2 MB PNG | 1.1 s, 255 MB peak, 1.1 MB JPEG |
| 1920x1080 | 5.4 s, 393 MB peak | 0.3 s, 104 MB peak, 0.3 MB JPEG |

The reworked 4K number includes decoding the covers; real downloads add network time (about 150 requests, 8 at a time).

**A bug caught while porting:** wrapping a row *before* a cover that doesn't fit left a background strip along the
collage's right edge, which the old 700 px canvas margin used to hide. Rows now overhang the edge. A test pins it
(it fails if the old rule is restored).

**Decisions**

- No download button for the wallpaper (a stored, downloadable composite looks more like redistribution than
  display). Revisit only after re-reading Valve's terms.
- No donation link for now: whether donations count as "commercial" under Valve's terms is unknown; read the exact
  wording (or ask Valve) first.
- The cover-art question is not settled: the owner's reading is that Valve's rules allow displaying cover art on
  non-commercial third-party sites. Note the downloader uses the CDN URL pattern, not the Steam Web API.

**Still to build (next step)**

- A settings entry with explicit consent, an endpoint that takes the browser's screen size and starts a build in the
  background (status polling), per-user storage of the finished image (a file on a Docker volume, served to its
  owner only), a per-user and per-regeneration seed, per-user rate limiting, and applying the image through
  `--bg-image` (see "Background image" above). The source of games can later be a list (all games, completed,
  a custom list) because the engine only needs appids.
- Add the dependency: `poetry add pillow` (it is named in the stack list but is not yet in `pyproject.toml`).

## Fonts

**Decision:** three families, all released under the SIL Open Font License 1.1
(OFL), which permits web embedding and self-hosting.

| Role                          | Family             | Notes                                          |
|-------------------------------|--------------------|------------------------------------------------|
| Headings, buttons, game title | **Exo 2**          | Techy geometric sans; variable weight.         |
| Body text                     | **Inter**          | Neutral, very readable at small sizes; variable weight. |
| Tiny accent labels only       | **Press Start 2P** | Pixel font. Short numeric badges only, never sentences. |

**Why:** the app ships English **and Ukrainian**, so every font must include a
Cyrillic subset. Many decorative "gaming" fonts are Latin-only and would silently
fall back to a system font for Ukrainian text. Verified: the Fontsource packages
for all three families ship a dedicated `cyrillic` subset whose `unicode-range`
covers the Ukrainian-specific letters (Є І Ї Ґ). The font files' glyph coverage
itself was not inspected beyond that declared range.

**Implementation:** self-hosted in `app/static/fonts/` (no third-party request per
page load, works if a CDN is blocked), declared in `app/static/css/fonts.css`.
Only the `latin` and `cyrillic` subsets are shipped (about 150 KB in total);
`unicode-range` means the Cyrillic file is downloaded only on pages that contain
Cyrillic text. The OFL license texts sit next to the files and must stay with them.
To add a language, drop that subset's `.woff2` into the folder and add a matching
`@font-face` block.

**Where the files came from:** npm packages `@fontsource-variable/exo-2`,
`@fontsource-variable/inter` and `@fontsource/press-start-2p`, all v5.3.0.

**Earlier candidates (Bevorden, Wisteriano, Mageline, Orcish, Rigter):**
parked, not rejected. Bevorden is a confirmed paid commercial font that needs a
web-embedding license. The other four were never verified. If one is wanted
later for a logo or hero heading only, check the foundry's own license page for
web-embedding terms first, and confirm Cyrillic coverage.

**Status:** implemented.

## Library checklist (Apply model)

The index page lists every owned game with a checkbox bound to
`UserGame.included_in_random` (ticked = can be picked). Toggling a box changes
nothing on the server by itself: pending changes are collected in the page and
sent in **one** `POST /games/inclusion` when the user presses **Apply**. Reasons:
a library can have hundreds of games, and one request per click (or one page
reload per click) would be unusable.

- Request body: `{"include": [appid, ...], "exclude": [appid, ...]}`. Response:
  `{"updated": n, "pool_size": m}`; the page uses `pool_size` for its counter.
- The server filters by the session's SteamID, so a forged request can't change
  another user's flags or flags for games the user doesn't own.
- "Pending" is derived from the DOM (`checked !== defaultChecked`), not a separate
  data structure, so it can't drift from what the user sees. Leaving the page with
  pending changes triggers the browser's "unsaved changes" prompt.
- If every game is unticked, "Pick a game" re-renders the index page with an
  explanatory message and the full checklist (so the user can fix it in place).

## Color palettes (source list)

The original candidate list. The final themes above are owner-supplied and no
longer all derive from it; it is kept for reference if a theme is adjusted or
a new one added.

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

## UI ideas noted for the frontend slice (not decisions yet)

- Register/login-equivalent (Steam-link) page: fields/action arranged on
  a shape (circle/heart/diamond/etc.) with a 180° flip animation between
  states. Plain CSS 3D transform, no new dependency.
- Result card: slow animated border (conic-gradient or animated SVG
  stroke) flowing around the chosen game's card.
- Loading state: a math-curve-based loader (spiral/wave/Lissajous-type
  path) instead of a generic spinner.
- "Remember me" on... nothing currently, since there's no password login —
  revisit if session length ever needs a user-facing toggle.