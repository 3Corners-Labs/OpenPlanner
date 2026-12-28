/**
 * How every page must look and read, whatever it is about (ADR 0161): layout (nothing runs past its
 * box, touches its neighbour or breaks a word), form (every control is styled, and those on one row are the same height), text
 * (no key, placeholder or doubled word is shown) and content (one title, no empty heading, every link
 * leads somewhere). Beside it, page-checks.ts holds the checks of WCAG 2.2.
 *
 * They know no page and no component. Each returns one sentence per finding, empty when all is well,
 * at the window's present size. Plain JavaScript, so that both the Playwright specs and the journeys
 * of the verify-openplanner skill import it; tests/page-checks.spec.ts proves that each finds its
 * fault.
 */
import { readFileSync } from 'node:fs';

/** The first parts of the text keys of app/i18n; tests/i18n/test_catalogues.py keeps the list right. */
const TEXT_KEYS = JSON.parse(readFileSync(new URL('./text-keys.json', import.meta.url), 'utf8'));

/**
 * Give the page the few helpers that every check uses, as `window.__checks`. Shadow roots (the
 * widget) count as part of the page.
 *
 * @param {import('@playwright/test').Page} page
 */
export async function prepare(page) {
  await page.evaluate(() => {
    const roots = () => {
      const found = [document];
      for (const root of found) for (const el of root.querySelectorAll('*')) if (el.shadowRoot) found.push(el.shadowRoot);
      return found;
    };
    const all = (selector) => roots().flatMap((root) => [...root.querySelectorAll(selector)]);
    window.__checks = {
      roots,
      all,
      /** The element around `el`, out of a shadow root too. */
      around: (el) => el.parentElement ?? el.getRootNode().host ?? null,
      /** Whether a person who sees the page sees `el`: not hidden, and not there for a screen reader only. */
      seen: (el) => {
        const { width, height } = el.getBoundingClientRect();
        return width > 1 && height > 1 && el.checkVisibility({ visibilityProperty: true, opacityProperty: true }) && !el.closest('.visually-hidden');
      },
      /** Name an element for a finding: never with a value that a person typed. */
      name: (el) => {
        const mark = el.id ? `#${el.id}` : (el.getAttribute('class') ?? '').trim().split(/\s+/).filter(Boolean).map((c) => `.${c}`).join('');
        const text = el.matches('input, select, textarea') ? '' : el.textContent.trim().replace(/\s+/g, ' ').slice(0, 40);
        return `${el.localName}${mark}${text ? ` "${text}"` : ''}`;
      },
    };
  });
}

/**
 * Return what is wrong with the layout: the page scrolls sideways, something runs past its box, two
 * blocks touch or one lies over the other, a word is broken by a column that is too narrow, or controls on one row differ in
 * height.
 *
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>}
 */
export async function layoutProblems(page) {
  await prepare(page);
  return page.evaluate(() => {
    const { all, around, seen, name, roots } = window.__checks;
    const problems = [];
    const root = document.documentElement;
    const shown = all('body *').concat(all(':host *')).filter((el) => !el.closest('svg') && seen(el));
    const scrolls = (el) => {
      for (let box = around(el); box; box = around(box)) if (getComputedStyle(box).overflowX !== 'visible') return true;
      return false;
    };

    // The page scrolls sideways: the innermost elements past the edge are the cause.
    const over = root.scrollWidth - root.clientWidth;
    if (over > 1) {
      const past = shown.filter((el) => el.getBoundingClientRect().right > root.clientWidth + 1 && !scrolls(el));
      const causes = past.filter((el) => !past.some((other) => other !== el && el.contains(other)));
      problems.push(`the page scrolls sideways by ${over} px: ${causes.slice(0, 3).map(name).join(', ')}`);
    }

    // Past its box: an element past the border of its card, a control also past the padding of any box.
    const reported = [];
    for (const el of shown) {
      if (reported.some((r) => r.contains(el)) || scrolls(el)) continue;
      const { right } = el.getBoundingClientRect();
      const control = el.matches('input, select, textarea, button, .button');
      for (let box = around(el); box && box !== document.body; box = around(box)) {
        const s = getComputedStyle(box);
        if (['absolute', 'fixed'].includes(getComputedStyle(el).position)) break;
        if (['inline', 'contents'].includes(s.display)) continue;
        const inner = box.getBoundingClientRect().right - (control ? parseFloat(s.paddingRight) + parseFloat(s.borderRightWidth) : 0);
        if ((control || box.matches('.card, .widget, .facts > div, main')) && right > inner + 1) {
          reported.push(el);
          problems.push(`${name(el)} runs ${Math.round(right - inner)} px past its ${box.localName}`);
          break;
        }
        if (['absolute', 'fixed'].includes(s.position)) break;
      }
    }

    // Two blocks touch: a drawn box (a button, a card, a table) with no room to what stands under it.
    const drawn = (el) => {
      const s = getComputedStyle(el);
      return ['Top', 'Right', 'Bottom', 'Left'].every((side) => parseFloat(s[`border${side}Width`]) >= 1 && !/^rgba\(.*, 0\)$/.test(s[`border${side}Color`]));
    };
    // What a person sees at the edge of a block: its drawn boxes and its lines of text, not its empty room.
    const written = (el) => [...el.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.textContent.trim());
    // A fixed bar that floats over the page is not part of the block that holds it.
    const floats = (part, el) => {
      for (let box = part; box && box !== el; box = around(box)) if (getComputedStyle(box).position === 'fixed') return true;
      return false;
    };
    const edge = (el, side) => {
      const parts = [el, ...el.querySelectorAll('*')].filter((part) => seen(part) && !floats(part, el) && (drawn(part) || written(part) || part.matches('img, svg, video, canvas')));
      const at = (part) => part.getBoundingClientRect()[side] * (side === 'top' ? -1 : 1);
      const furthest = Math.max(...parts.map(at));
      return { at: furthest * (side === 'top' ? -1 : 1), drawn: parts.some((part) => furthest - at(part) < 1 && drawn(part)) };
    };
    for (const el of shown) {
      if (around(el)?.closest('table, [role="grid"], nav, header, dialog') || scrolls(el)) continue;
      let next = el.nextElementSibling;
      while (next && !seen(next)) next = next.nextElementSibling;
      if (!next || next.closest('svg')) continue;
      if ([el, next].some((e) => ['absolute', 'fixed', 'sticky'].includes(getComputedStyle(e).position) || getComputedStyle(e).display === 'inline')) continue;
      const [a, b] = [el.getBoundingClientRect(), next.getBoundingClientRect()];
      if (b.top - a.bottom >= 3 || Math.min(a.right, b.right) - Math.max(a.left, b.left) <= 0) continue;
      const [above, under] = [edge(el, 'bottom'), edge(next, 'top')];
      const gap = under.at - above.at;
      if (gap >= 3 || !(above.drawn || under.drawn)) continue;
      // Beside each other, or one as the background of the other, is no overlap.
      if (gap >= -1) problems.push(`${name(el)} touches ${name(next)}`);
      else if (b.top > a.top + 1 && b.bottom > a.bottom + 1) problems.push(`${name(next)} lies over ${name(el)}`);
    }

    // A control as the browser draws it by itself: no style sheet reached it.
    for (const el of shown) {
      if (el.matches('select, button, textarea, input') && ['inset', 'outset'].includes(getComputedStyle(el).borderTopStyle)) problems.push(`${name(el)} has no style of its own`);
    }

    // Controls on one row are the same height.
    const controls = shown.filter((el) => el.matches('select, button, .button, input:not([type="checkbox"], [type="radio"], [type="range"], [type="color"], [type="file"])') && drawn(el));
    for (const el of controls) {
      const row = el.closest('form, fieldset, .inline-forms, .form-actions');
      const a = el.getBoundingClientRect();
      const next = controls.find((other) => {
        const b = other.getBoundingClientRect();
        return b.left >= a.right && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > a.height / 2 && other.closest('form, fieldset, .inline-forms, .form-actions') === row;
      });
      if (!row || !next) continue;
      const by = Math.abs(a.height - next.getBoundingClientRect().height);
      if (by > 1) problems.push(`${name(el)} and ${name(next)} on one row differ ${Math.round(by)} px in height`);
    }

    // An ordinary word is broken in the middle. Text without a place to break (an address, a code) may.
    const longest = 20; // Letters; at the body size this fits well within a window of 320 px.
    for (const place of roots()) {
      const walker = document.createTreeWalker(place.body ?? place, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const parent = node.parentElement;
        if (!parent || parent.closest('pre, script, style') || !seen(parent) || getComputedStyle(parent).hyphens === 'auto') continue;
        for (const word of node.textContent.matchAll(/(?<![^\s(])\p{L}{2,}[.,:;!?)]*(?=\s|$)/gu)) {
          if (word[0].length > longest) continue;
          const range = document.createRange();
          range.setStart(node, word.index);
          range.setEnd(node, word.index + word[0].length);
          const lines = new Set([...range.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top)));
          if (lines.size > 1) problems.push(`the word "${word[0]}" is broken in ${name(parent).split(' "')[0]}`);
        }
      }
    }
    return [...new Set(problems)];
  });
}

/**
 * Return the tables that are wider than their region, so that the last column is out of sight. For a
 * laptop's width: on a phone a wide table scrolls in its region on purpose.
 *
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>}
 */
export async function cutTables(page) {
  return page.evaluate(() =>
    [...document.querySelectorAll('main .table-scroll')].flatMap((region) => {
      const cut = region.scrollWidth - region.clientWidth;
      const heading = document.getElementById(region.getAttribute('aria-labelledby') ?? '');
      const label = region.getAttribute('aria-label') ?? heading?.textContent ?? region.querySelector('caption')?.textContent ?? '';
      return cut > 1 ? [`table "${label.trim()}" is cut off: ${cut} px of it lies right of its region`] : [];
    }),
  );
}

/**
 * Return the text that nobody meant to show: a text key, an unfilled placeholder, a value of the
 * program (`None`, `undefined`), the name of a design record, a word or an addition that is there
 * twice, and a space or a second mark before punctuation.
 *
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>}
 */
export async function textProblems(page) {
  await prepare(page);
  return page.evaluate((keys) => {
    const { all, seen, name } = window.__checks;
    const faults = [
      // Not an address or the name of a file: booking.example.org, form.pdf.
      ['a text key', new RegExp(`(?<![\\w./@:-])(?![\\w.]+\\.(?:com|csv|eu|example|html|ics|json|mp4|net|nl|org|pdf|png|svg|test|txt|xml|zip)\\b)(?:${keys.join('|')})(?:\\.[a-z0-9_]+)+(?![\\w/@-]|\\.\\w)`)],
      // An address may name a part of itself: /g/{slug}.
      ['a placeholder', /(?<!\/)\{[a-z_]*\}|\{\{|\{%|%\([a-z_]+\)s/],
      ['a value of the program', /\b(?:undefined|NaN|\[object \w+\])(?!\w)|^(?:null|True|False)$/],
      // In English "None" is an answer; the same page in Dutch shows whether the program wrote it.
      ...(document.documentElement.lang.startsWith('en') ? [] : [['a value of the program', /^None$/]]),
      ['a design record', /\bADR \d{4}\b/],
      // Dutch may say "dat dat" and "die die".
      ['a word twice', /(?<![\p{L}\d-])(?!(?:dat|die) )(\p{L}{2,}) \1(?![\p{L}\d-])/iu],
      ['an addition twice', /(\([^()]+\)) \1/],
      ['a space before a mark', /[\p{L}\d)] [,;:!?](?=\s|$)|[\p{L}\d)] \.(?=\s|$)/u],
      ['a mark twice', /(?:,,|;;|(?<!\.)\.\.(?!\.)|::)(?=\s|$)/],
    ];
    const problems = [];
    // Of nested elements the innermost block holds the sentence; `innerText` joins its inline parts.
    const blocks = all('body *').concat(all(':host *')).filter((el) => {
      if (el.closest('svg, pre, script, style, textarea, select') || !seen(el)) return false;
      if (/^(inline|contents)/.test(getComputedStyle(el).display) && getComputedStyle(el).display !== 'inline-block') return false;
      return ![...el.children].some((c) => !/^(inline|contents)/.test(getComputedStyle(c).display));
    });
    for (const el of blocks) {
      const copy = el.innerText.replace(/\u00a0/g, ' ');
      const codes = [...el.querySelectorAll('code, .visually-hidden')].map((c) => c.innerText).filter(Boolean);
      const text = codes.reduce((rest, code) => rest.replace(code, '…'), el.localName === 'code' ? '' : copy);
      for (const line of text.split('\n')) {
        for (const [what, pattern] of faults) {
          const found = pattern.exec(line.trim());
          if (found) problems.push(`${what} in ${name(el).split(' "')[0]}: ${found[0]}`);
        }
      }
    }
    return [...new Set(problems)];
  }, TEXT_KEYS);
}

/** What the server answered for an address of the application, so that a run asks once. */
const answers = new Map();

/**
 * Return what is missing from the content: no title or not exactly one level 1 heading, a heading, a
 * link, a button, a card or a list that says nothing, a component that did not load (every other check
 * would pass on its empty place), and a link that leads nowhere.
 *
 * @param {import('@playwright/test').Page} page
 * @param {{ links?: boolean, as?: string }} [options] `links: false` leaves out the links; `as` is who is
 *   signed in, because an address may answer one and refuse the other
 * @returns {Promise<string[]>}
 */
export async function contentProblems(page, { links = true, as = '' } = {}) {
  await prepare(page);
  const { problems, hrefs } = await page.evaluate(() => {
    const { all, seen, name } = window.__checks;
    const problems = [];
    if (!document.title.trim()) problems.push('the page has no title');
    const first = all('h1').filter((el) => el.checkVisibility());
    if (first.length !== 1) problems.push(`the page has ${first.length} headings of level 1`);
    for (const el of all(':not(:defined):empty')) problems.push(`${el.localName} did not load`);
    const says = (el) => el.textContent.trim() || el.querySelector('img[alt]:not([alt=""]), input, select, canvas, video, svg[role="img"]') || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby');
    for (const el of all('h1, h2, h3, h4, th[scope], legend, label, button, a[href], .card, .alert, main ul, main ol, main dl, main table')) {
      if (seen(el) && !says(el)) problems.push(`${name(el)} is empty`);
    }
    // Not the page itself in another language: asking for it would change the person's language.
    const hrefs = [];
    for (const el of all('a[href]')) {
      const url = new URL(el.href, document.baseURI);
      const here = url.origin === location.origin && url.pathname === location.pathname && url.search === location.search;
      if (here && url.hash.length > 1 && !all('[id]').some((target) => target.id === decodeURIComponent(url.hash.slice(1)))) {
        problems.push(`${name(el)} leads to ${url.hash}, which is not on the page`);
      }
      if (url.origin === location.origin && url.pathname !== location.pathname && seen(el)) hrefs.push([name(el), url.pathname, url.href.split('#')[0]]);
    }
    return { problems, hrefs };
  });
  if (!links) return problems;
  for (const [name, path, href] of hrefs) {
    // One request per person and path: the pages of a calendar differ in their query only.
    const asked = `${as} ${path}`;
    if (!answers.has(asked)) {
      const response = await page.request.get(href, { maxRedirects: 0 });
      answers.set(asked, response.status());
    }
    const status = answers.get(asked);
    if (status >= 400) problems.push(`${name} leads to ${path}, which answers ${status}`);
  }
  return problems;
}
