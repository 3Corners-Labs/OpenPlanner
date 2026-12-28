# Styling: one set of building blocks

How a page of the portal, the booking pages and the widget gets its look (ADR 0161, point 5). A new
page is put together from what is here and needs no style of its own. `tests/web/test_stylesheets.py`
holds the sheets to these rules, and `e2e/tests/pages.spec.ts` the pages.

## Where a style lives

| Sheet | For | Its tokens |
|---|---|---|
| `app/web/static/site.css` | The booking pages, and the base that the portal shares | `--booking-*`, which an organisation may set |
| `app/web/static/admin.css` | The portal | `--adm-*` |
| `widget/src/styles.css` | The widget | `--_*`, each with the value of the booking page as its default |

## Tokens

Take a token, and the nearest step of a scale. A colour, distance, corner or text size of your own
fails the test, and in the portal so does a least height.

| Subject | Tokens of the portal | Tokens of the booking pages |
|---|---|---|
| Colour | `--adm-accent`, `--adm-text`, `--adm-border`, `--adm-danger` and the others at the top of the sheet | `--booking-color-*` |
| Distance | `--adm-space-3xs` to `--adm-space-4xl` | `--booking-space-xs` to `--booking-space-xl` |
| Corner | `--adm-radius`, `--adm-radius-s`, `--adm-radius-round` | `--booking-radius`, `--booking-radius-small`, `--booking-radius-round` |
| Height of a control | `--adm-target`, `--adm-control-s`, `--adm-control`, `--adm-control-l` | `--booking-target` |
| Shadow | `--adm-shadow`, `--adm-shadow-popover` | `--booking-shadow` |
| Text size | the closed list `FONT_SIZES` in the test | `--booking-font-size` and the headings |

## Building blocks of the portal

| Need | Use |
|---|---|
| A page with its title and way back | `page_header` in `_page_header.html` |
| A block on a page | `.card`, with `.card__header` and `.card__lead` |
| A form | `form_body` in `_fields.html`; it gives every field its label, hint and error |
| One field | `field` in `_fields.html` |
| Fields beside or under each other | `.form-grid`, `.form-grid--single` |
| Controls on one row | `.inline-forms`; a filter with `filter_select` in `_filters.html` |
| The buttons that end a form | `.form-actions` |
| A choice of several | `.choice` with `.choice__option` |
| A button | `.button`, with `.button--secondary`, `.button--ghost`, `.button--danger` or `.button--small` |
| A state or label | `.chip`, with `.chip--warning` or `.chip--danger`; never colour alone |
| A message | `.alert`, with `.alert--success`, `.alert--warning` or `.alert--error` |
| Names with their values | `.facts` |
| A table | `.data-table` in a `.table-scroll` with a name; many narrow columns: `.data-table--grid` |
| Tabs under a tab | `subtab_row` in `_subtabs.html` |
| The views of one thing | `.view-links`, a list of links in a `nav` with a name |
| Part of a page that refreshes | `live_controls` in `_live.html` |

The distance between these blocks comes from one rule, *Rhythm* in `admin.css`. A page adds no margin.

## Something new

1. Look for a block above that does the job, and extend it when it almost does.
2. Used at a second place: it becomes a shared class or macro, and a row in this table.
3. A new token or a new step in a scale is a decision for the whole product. The pull request says why
   the steps that exist do not do.
