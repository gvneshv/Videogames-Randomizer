# Color palettes

The three themes of the app, as defined in `app/static/css/themes.css` (keep the two in sync). `midnight` is the dark default, `console` is the light theme
and `neon` is the secret dark theme. The tokens are swapped by the `data-theme` attribute on `<html>`.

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
- The **account ID** is the one thing that must not be missed, so it is the only element drawn as a solid accent block with a dashed `--color-on-accent` edge (on-accent on accent passes AA in all
  three themes, table above). The message that appears over it when copied uses the inverse pair (`--color-bg` text on a `--color-text` background; 17.4 / 11.7 / 15.7), so it never blends into
  the ID or the panel. Legal pages use only the normal tokens (`--color-border` for table lines and the contents box, `--color-accent` tints for table headers and the note).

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