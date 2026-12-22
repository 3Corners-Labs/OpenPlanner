# 0153. Branding: a header that follows the house style, more colours, vector images and an own icon

Status: proposed (2026-12-21), requested by the product owner; not built. Extends ADR 0020 and
ADR 0041; amends ADR 0092 (an SVG image is accepted after a structure check) and ADR 0041 §2
(lower bound of `line-height`). Everything else in those three stands.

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
   The two enumerations are domain enums rendered as classes on the header, like the style; the
   two lengths are tokens. Every combination is valid and none changes the header's markup, so
   the reading order and the language switcher are the same in all of them. At 320 px and at
   400 % zoom a centred or tall logo stacks above the language switcher; nothing scrolls
   sideways (WCAG 1.4.10).
2. **Six more colour tokens**, each `#RRGGBB`, each with a default *derived from an existing
   token*, so an organisation that sets nothing sees no change:
   - `color-heading` (default: `color-text`);
   - `color-link` (default: the accent), for links in text; buttons and the selected day keep
     the accent;
   - `color-header-background` and `color-header-text` (defaults: what the header style gives
     today); when set they win over the `accent` style's fill;
   - `color-footer-background` (default: `color-page`);
   - `color-accent-subtle` (default: the mix of the accent with white that `site.css` computes
     today).
3. **Contrast rules for the new tokens**, checked on save like ADR 0041 §3: heading and link
   against page, surface and background at 4.5:1; header text against header background at
   4.5:1; text, muted text and link against the footer background at 4.5:1; text and the accent
   against `color-accent-subtle` at 4.5:1; the focus ring against header and footer background
   at 3:1. A link is never recognisable by its colour alone: the underline of `site.css` is not
   a token.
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
   new tokens; the configuration package (ADR 0089) carries the new choices and images; the
   preview on the Branding screen shows the header as chosen; the widget (ADR 0035) reads
   `color-heading`, `color-link` and `color-accent-subtle` and has no header. Emails are not
   changed by this ADR.
9. **Icons in pages stay ours.** When participant pages gain icons they are drawn in
   `currentColor` and follow the tokens; an organisation does not upload an icon set.
10. **Same rights as ADR 0041 §8.** `branding.manage`, a fresh login, an audit event naming
    what changed (`header_layout`, `icon`, `logo.inverse`), never the values.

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
| 0 | ADR proposed | | planned |
| 1 | Header choices (points 1 and 4) and the six colour tokens with their contrast rules (points 2 and 3): domain, migration, `site.css`, theme file, preview, configuration package, manual, end-to-end page at 320 px and 400 % | | planned |
| 2 | Own icon as PNG (point 6) and `max_brand_image_bytes` | | planned |
| 3 | SVG for logo and icon (point 5) with the kill switch, abuse cases in the threat model | | planned |
| 4 | Second logo for a filled header (point 7) | | planned |

## Consequences

- An organisation can place a tall or wide mark where its website has it, use its dark and its
  light colour for different things, keep its logo sharp and show its own icon in the tab,
  still without writing CSS.
- More combinations to test: the end-to-end set gains a page with a centred, tall logo at the
  top edge, at 320 px, 400 % zoom, forced colours and in both locales. Combinations stay safe
  because the markup never changes.
- Step 1 has one migration: two defaulted columns for the enumerations; tokens stay in
  `theme_tokens`. Steps 2 and 4 widen the logo table to more than one image per organisation
  (expand only). All reversible.
- `docs/threat-model.md` gains: script, external reference and entity expansion in an SVG; an
  SVG opened directly; an oversized or non-square icon. Each has a test.
- `docs/manual/{nl,en}` branding topic, `docs/widget.md` (three tokens), `docs/settings.md`
  (generated) and `docs/dataflow.md` (no new flow; images stay on our own origin) are updated
  in the step that changes them.
- No dependency is planned. If the SVG check cannot be made safe with the standard library's
  parser, step 3 says so and proposes one under the dependency rules.
- Still product work, not branding: another page structure, extra blocks of text or pictures in
  the header, a logo in emails.
