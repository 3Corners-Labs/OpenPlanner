# 0153. Branding: a header that follows the house style, more colours, vector images and an own icon

Status: accepted (2026-12-22), requested by the product owner; partly built: step 1 (header
choices and five colours) in the PR that adds it, steps 2 to 4 not built. Extends ADR 0020 and
ADR 0041; amends ADR 0092 (an SVG image is accepted after a structure check, step 3) and ADR
0041 §2 (lower bound of `line-height`). Everything else in those three stands.

## Context

A house style of a large organisation was laid next to the branding options of ADR 0041. The
colours, the square corners, the font size and the organisation's own typeface all fit. Four
things did not:

- **The logo's place and size.** The logo was a tall mark with the name beside it, about 120 px
  high, centred and touching the top edge of the page. Our header puts a logo at the start of
  the line, at most 56 px high, with an accent line under the header. A tall mark becomes too
  small to read.
- **The logo's format.** The organisation publishes its logo as SVG. We refuse SVG because it
  can carry scripts (ADR 0092), so the organisation has to make a bitmap, which is blurred on a
  sharp screen at the size above.
- **A second colour.** The house style has a dark colour for the mark and headings and a
  lighter one for links and buttons. We have one accent for all of them.
- **The browser tab.** Every participant page shows the product's icon, also on the pages of an
  organisation with its own.

The product owner asked for the extension to be as flexible as it can be, for 0.8.0. The limit
on that flexibility is ADR 0041 §1: no selector, property or markup written by an organisation
reaches a browser. That stays; flexibility comes from more tokens and more independent choices,
each validated.

Participant pages carry no icon set today (one icon, on the call page), so there is nothing for
an organisation to replace. That part of a house style is left out on purpose; point 9 says
what holds when pages gain icons.

## Decision

1. **The header is a set of independent choices instead of one style of three.** The
   `header_style` of ADR 0041 §6 (`standard`, `accent`, `logo`) keeps deciding what the header
   shows and stays as it is. Beside it an organisation chooses:
   - `logo_position`: `start` (default) or `centre`;
   - `logo_edge`: `inset` (default) or `top`, where the logo touches the top edge of the page
     and the header has no padding above it;
   - `--booking-logo-height`: 32 to 128 px (default 40 px, and 56 px in the `logo` style, as
     today); the width follows, at most the width of the page;
   - `--booking-header-line-width`: 0 to 8 px (default 4 px), the accent line under the header.
   All four are tokens in the organisation's theme, so they travel in the theme file and the
   configuration package without a new column. The two words are tokens of a closed set
   (`TokenKind.CHOICE`): the page renders them as classes of our own choosing on the header
   and they never appear in the stylesheet. Every combination is valid and none changes the
   header's markup, so the reading order and the language switcher are the same in all of
   them. Below 40 rem, so at 320 px and at 400 % zoom, a centred logo stacks above the language
   switcher; nothing scrolls sideways (WCAG 1.4.10). The logo's box is at most four times as
   wide as high and never wider than the header.
2. **Five more colour tokens**, each `#RRGGBB`, each *derived from an existing token* until
   the organisation sets it, so an organisation that sets nothing sees no change:
   - `color-heading` (follows `color-text`);
   - `color-link` (follows the accent), for links in text; buttons and the selected day keep
     the accent;
   - `color-header-background` and `color-header-text` (follow what the header style gives:
     background and text, or accent and `color-on-accent` in the `accent` style); when set
     they win over the `accent` style's fill, and links in the header take the header's text
     colour;
   - `color-accent-subtle` (follows the mix of 8 % accent with white that `site.css`
     computes).
   A derived token keeps following its source while it is not set. The form shows the value
   pages use; a posted value equal to what the token would be anyway, before or after the
   save, means "not set" (`Theme.revised`, in the domain). So a derived colour cannot be
   pinned to its source's old value in the save that changes the source; that takes a second
   save. A heading's token has no value in `:root`: unset, a heading keeps the colour of its
   surroundings, so the admin portal and a dark panel are not recoloured. The footer gets no
   colour: it is the product's line (ADR 0060 §6),
   narrower than the page, and a background there would be a box.
3. **Contrast rules for the new tokens**, checked on save like ADR 0041 §3: heading and link
   against page, surface and background at 4.5:1; header text against header background at
   4.5:1; text, muted text, the accent and the link against a `color-accent-subtle` *that
   was set* at 4.5:1 (the hover colour is the accent mixed with black, so it passes where the
   accent does). The mix `site.css` computes was never a rule and is not made one, so an
   accent that passed before keeps passing. The header's colours are judged for the header
   pages show: "logo only" without a logo is the standard header. The header has no focus rule: focus inside it is the fixed yellow
   halo with dark text (ADR 0041 §2), whatever the header's colours. A link is never
   recognisable by its colour alone: the underline of `site.css` is not a token.
4. **`line-height` may be 1.3 to 2.0** (was 1.4). WCAG 1.4.12 asks that a page survives a
   reader's own 1.5, not that we set it; our pages are tested with that override.
5. **An SVG logo is accepted after a structure check** (the method of ADR 0092: validate by
   structure, never by name or declared type). The file is refused unless all of this holds:
   UTF-8 and at most the image limit of the settings below; no document type declaration, no
   entity, no processing instruction; the root is `svg`; every element and attribute is on a
   closed list of shapes, paths, groups, gradients, clip paths, `title` and `desc` and their
   presentation attributes; no `script`, `foreignObject`, `style`, `image`, `use` with a
   reference outside the file, animation element, event attribute, or `href` and `url()` that
   point outside the file. The list is a constant in `app/domain/images.py`. The file is stored
   as uploaded (nothing is rewritten) and served only as an image: `Content-Type:
   image/svg+xml`, `X-Content-Type-Options: nosniff` and its own `Content-Security-Policy:
   default-src 'none'; style-src 'unsafe-inline'; sandbox`, so opening the address directly
   runs nothing either. Pages use it in `<img>` only, never inline. PNG, JPEG and WebP stay.
6. **An own icon for the browser tab.** An organisation uploads one square image: PNG of at
   least 180 × 180 and at most 512 × 512 pixels (read from the header, no imaging library), or
   an SVG under point 5. It is served from `/o/{slug}/icon` and every participant page of that
   organisation names it as `icon` and `apple-touch-icon`. Without one, and on every admin
   page, the product's icon stays.
7. **A second logo for a filled header.** Optional: a logo for a dark background, used when the
   header background's contrast with white is 4.5:1 or more. Without it the one logo is used
   everywhere, as today.
8. **Everything travels the existing ways.** The theme file (ADR 0041 §7) reads and writes the
   new tokens; the configuration package (ADR 0089) carries them with the theme, and the
   images of the later steps like the logo; the preview on the Branding screen shows the
   header as chosen. The widget (ADR 0035) is not changed: it has no header, no headings and
   no links of its own, and already reads `color-accent-subtle`. Emails are not changed by
   this ADR.
9. **Icons in pages stay ours.** When participant pages gain icons they are drawn in
   `currentColor` and follow the tokens; an organisation does not upload an icon set.
10. **Same rights as ADR 0041 §8.** `branding.manage`, a fresh login, an audit event naming
    what changed (`theme` for the tokens of points 1 to 4, `icon`, `logo.inverse`), never the
    values.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `BRAND_SVG_UPLOADS_ENABLED` | B deployment | `true` | on/off | host | Kill switch: off refuses new SVG uploads and serves stored ones no longer (pages fall back to the name and the product's icon). B because it must work when a flaw in the check is found, without a release. |
| `max_brand_image_bytes` | C platform | 200 000 | 50 000–1 000 000 | `settings.platform.manage` | Replaces the constant `MAX_LOGO_BYTES`; holds for logo, second logo and icon. |

The branding choices themselves (positions, lengths, colours, images) are the organisation's
data under `branding.manage`, with the bounds named in the decision; they are not entries in
the settings registry, like the tokens of ADR 0041.

**Fixed on purpose:** the contrast ratios (WCAG 1.4.3, 1.4.11); spacing, target size and focus
colours (ADR 0041 §2); the closed list of SVG elements and attributes and the response headers
of point 5 (a protection, not a preference); the icon's pixel bounds (what browsers and home
screens ask for); the link underline.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1199 | merged |
| 1 | Header choices (points 1 and 4) and the five colour tokens with their contrast rules (points 2 and 3): domain, `site.css`, form, theme file, preview, configuration package, manual, threat model | #1199 | merged |
| 1a | The previous minor ignores a theme token it does not know when it reads a theme, so that "restore the previous version" (ADR 0116 §5) keeps an organisation's theme; this step merges only after that reading is released | | planned |
| 1b | An end-to-end page with a centred, tall logo at the top edge: 320 px, 400 % zoom, forced colours, both locales. It needs a seeded organisation with a logo, which also enters the upgrade and rollback fixture, so it follows 1a | | planned |
| 2 | Own icon as PNG (point 6) and `max_brand_image_bytes` | | planned |
| 3 | SVG for logo and icon (point 5) with the kill switch, abuse cases in the threat model | | planned |
| 4 | Second logo for a filled header (point 7) | | planned |

## Consequences

- An organisation can place a tall or wide mark where its website has it, use its dark and its
  light colour for different things, keep its logo sharp and show its own icon in the tab,
  still without writing CSS.
- More combinations than before. They stay safe because the markup never changes and every
  colour pair that can meet has a rule.
- Step 1 has no migration: every choice is a token in `theme_tokens`. Steps 2 and 4 widen the
  logo table to more than one image per organisation (expand only), reversible.
- Rollback (ADR 0116 §5). A new token is a new persisted name. The minor before this one
  reads a stored theme without checking its names and then looks every name up, so after
  "restore the previous version" an organisation that set a new token would get no theme
  stylesheet (an error, default colours) and could not save its branding. Step 1a closes
  that in the previous minor; from then on a later minor may add tokens freely. Until 1a is
  released this step stays unmerged.
- What a derived token follows is written three times: in `app/domain/theme.py` (contrast
  check, form), in `site.css` (what people see) and in the preview's rules in `admin.css`;
  `tests/web/test_shell_styles.py` compares them.
- `docs/threat-model.md` gains in step 1: a layout word that carries markup or CSS, and own
  colours without contrast; in the later steps: script, external reference and entity
  expansion in an SVG, an SVG opened directly, an oversized or non-square icon. Each has a
  test.
- `docs/manual/{nl,en}` branding topic, `docs/widget.md` (three tokens), `docs/settings.md`
  (generated) and `docs/dataflow.md` (no new flow; images stay on our own origin) are updated
  in the step that changes them.
- No dependency is planned. If the SVG check cannot be made safe with the standard library's
  parser, step 3 says so and proposes one under the dependency rules.
- Still product work, not branding: another page structure, extra blocks of text or pictures in
  the header, a logo in emails.
