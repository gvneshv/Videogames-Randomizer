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

**Status:** already implemented as of MVP slice 1 (`app/steam_auth.py`,
`app/main.py`). The explainer/landing copy is a frontend-slice task, not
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

## Theming: light/dark via CSS custom properties

**Decision:** CSS custom properties (`--color-bg`, `--color-accent`, etc.)
swapped by a `data-theme` attribute on `<html>`. Stored in `localStorage`
for now; can move to a per-user profile setting once that's useful.

**Status:** not yet implemented — planned for the frontend/UI slice.

## Fonts

Candidates under consideration: Bevorden, Wisteriano, Mageline, Orcish,
Rigter.

**Caution:** Bevorden is a confirmed paid commercial display font (sold via
Fontspring / MyFonts / Creative Market, roughly $14–18), not a free/Google
Fonts option — it will need a purchased license with explicit **web font
embedding** rights, not just a desktop-use license. The other four haven't
been individually verified yet; treat all of them the same way until
checked — read each one's actual license page for web-embedding terms
before any of them go into the CSS. None of this blocks backend work; it's
a checklist item for whenever the frontend slice starts pulling in fonts.

## Color palettes (candidates, not yet chosen)

Collected for reference. Pick per-theme (light/dark) pairs from these, or
mix hues, when the frontend slice starts:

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
