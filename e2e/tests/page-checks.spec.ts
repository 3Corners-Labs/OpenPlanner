/**
 * The checks of page-checks.ts and layout.mjs find what they are meant to find: each runs on a small
 * page with one fault, and on the same page without it. Without this a check that never fails would
 * look like a page without faults (ADR 0161).
 */
import { expect, test, type Page } from '@playwright/test';

import { contentProblems, cutTables, layoutProblems, textProblems } from '../layout.mjs';
import { keyboardProblems, textSpacingProblems } from '../page-checks';

type Check = (page: Page) => Promise<string[]>;

async function problems(page: Page, check: Check, html: string): Promise<string[]> {
  await page.setContent(`<!doctype html><html lang="nl"><title>T</title><body>${html}</body></html>`);
  return check(page);
}

const content: Check = (page) => contentProblems(page, { links: false });
const three = `<a href="#one" id="one">One</a><button id="two">Two</button><input id="three" type="text">`;
const box = (width: string) => `<div style="padding:1rem"><input id="in" style="border:1px solid;box-sizing:border-box;width:${width}"></div>`;
const cut = (style: string) => `<div class="box" style="width:12em;overflow:hidden;${style}">Two lines of text in a box</div>`;
const column = (width: string) => `<p style="width:${width};overflow-wrap:anywhere">december</p>`;
const stack = (gap: string) => `<button id="b" style="display:block;border:1px solid;margin-bottom:${gap}">B</button><p style="margin:0">Text</p>`;
const row = (height: string) => `<form style="display:flex;gap:1rem"><input id="i" style="border:1px solid;box-sizing:border-box;height:40px"><button id="k" style="box-sizing:border-box;border:1px solid;height:${height}">K</button></form>`;

/** The check, a page with the fault, what it says about it, and the same page without the fault. */
const FAULTS: Record<string, [Check, string, string, string]> = {
  'a control that lets focus go at once': [
    keyboardProblems,
    `${three}<button id="lost" onfocus="this.blur()">Lost</button><a href="#z">Z</a>`,
    '2.1.1 Tab does not reach button#lost "Lost"',
    three,
  ],
  'a control that keeps the focus': [
    keyboardProblems,
    `${three}<input id="trap" onkeydown="if (event.key === 'Tab') event.preventDefault()"><a href="#z">Z</a>`,
    '2.1.2 the focus does not leave input#trap',
    `${three}<input id="trap"><a href="#z">Z</a>`,
  ],
  'an order of its own by a positive tabindex': [
    keyboardProblems,
    `${three}<a id="first" tabindex="1" href="#f">First</a>`,
    '2.4.3 a#first "First" has a positive tabindex',
    `${three}<a id="first" href="#f">First</a>`,
  ],
  'a focus that does not show': [
    keyboardProblems,
    `${three}<style>#two:focus { outline: none }</style>`,
    '2.4.7 the focus does not show on button#two "Two"',
    `${three}<style>#two:focus { outline: 2px solid }</style>`,
  ],
  'a focus style that changes the ground and not the text': [
    keyboardProblems,
    `${three}<style>#two { color: #fff; background: #000 } #two:focus { background: #ffbf47 }</style>`,
    '1.4.3 button#two "Two" has contrast 1.6:1 while it has focus',
    `${three}<style>#two { color: #fff; background: #000 } #two:focus { background: #ffbf47; color: #000 }</style>`,
  ],
  'a control under a fixed bar': [
    keyboardProblems,
    `${three}<div style="position:fixed;inset:0;background:#fff"></div>`,
    '2.4.11 button#two "Two" is covered while it has focus',
    three,
  ],
  'text that a fixed height cuts off at the spacing of 1.4.12': [
    textSpacingProblems,
    cut('height:2.4em;line-height:1.2'),
    '1.4.12 text is cut off in div.box',
    cut(''),
  ],
  'a page that scrolls sideways': [
    layoutProblems,
    '<div style="width:4000px">Wide</div>',
    expect.stringMatching(/^the page scrolls sideways by \d+ px: div "Wide"$/) as unknown as string,
    '<div>Narrow</div>',
  ],
  'a control that runs through the padding of its box': [layoutProblems, box('calc(100% + 0.5rem)'), 'input#in runs 8 px past its div', box('100%')],
  'a text past its card': [
    layoutProblems,
    '<div class="card" style="width:5em"><div style="width:6em">Long</div></div>',
    'div "Long" runs 16 px past its div',
    '<div class="card" style="width:5em"><div>Long</div></div>',
  ],
  'a button that touches the text under it': [layoutProblems, stack('0'), 'button#b "B" touches p "Text"', stack('1rem')],
  'controls of a different height on one row': [layoutProblems, row('30px'), 'input#i and button#k "K" on one row differ 10 px in height', row('40px')],
  'a button over the text above it': [layoutProblems, stack('-10px').replace('<button', '<p style="margin:0;height:2em">Up</p><button').replace('border:', 'position:relative;margin-top:-18px;height:40px;border:').replace('margin-bottom:-10px', 'margin-bottom:1rem'), 'button#b "B" lies over p "Up"', '<main><p>Text</p><div style="position:fixed;bottom:0"><button style="border:1px solid">B</button></div></main><footer>Foot</footer>'],
  'a text key of two parts': [textProblems, '<p>See home.title.</p>', 'a text key in p: home.title', '<p>See booking.example.org and form.pdf.</p>'],
  'a control that no style sheet reached': [layoutProblems, '<main><input id="i"></main>', 'input#i has no style of its own', '<main><input id="i" style="border:1px solid"></main>'],
  'a word broken by a column that is too narrow': [layoutProblems, column('3em'), 'the word "december" is broken in p', column('10em')],
  'a table wider than its region': [
    cutTables,
    '<main><div class="table-scroll" aria-label="T" style="width:100px;overflow:auto"><div style="width:120px">x</div></div></main>',
    'table "T" is cut off: 20 px of it lies right of its region',
    '<main><div class="table-scroll" style="overflow:auto">x</div></main>',
  ],
  'a text key': [textProblems, '<p>booking.form.email</p>', 'a text key in p: booking.form.email', '<p>See www.example.org and <code>a.b.c</code>.</p>'],
  'a placeholder that nobody filled': [textProblems, '<p>Hello {name}</p>', 'a placeholder in p: {name}', '<p>Hello Alex</p>'],
  'a value of the program': [textProblems, '<p>None</p>', 'a value of the program in p: None', '<p>None of these</p>'],
  'a word twice': [textProblems, '<p>Choose the <b>the</b> day</p>', 'a word twice in p: the the', '<p>Choose the day</p>'],
  'an addition twice': [textProblems, '<p><label>Code (optional) (optional)</label></p>', 'an addition twice in p: (optional) (optional)', '<p>Code (optional)</p>'],
  'a space before a comma': [textProblems, '<p>Monday , Tuesday</p>', 'a space before a mark in p: y ,', '<p>Monday, Tuesday</p>'],
  'a second level 1 heading': [content, '<h1>A</h1><h1>B</h1>', 'the page has 2 headings of level 1', '<h1>A</h1><h2>B</h2>'],
  'an empty heading': [content, '<h1>A</h1><h2 class="x" style="height:2em"></h2>', 'h2.x is empty', '<h1>A</h1><h2>B</h2>'],
  'a component whose script did not load': [content, '<h1>A</h1><x-widget></x-widget>', 'x-widget did not load', '<h1>A</h1><p>Text</p>'],
  'a link to a place that is not on the page': [content, '<h1>A</h1><a href="#gone">Go</a>', 'a "Go" leads to #gone, which is not on the page', '<h1 id="here">A</h1><a href="#here">Go</a>'],
};

// The walk with Tab is made for the browser that pages.spec.ts runs in. Firefox without its window
// keeps the focus on the last control of a page, which looks the same as a trap.
const WALKED = 'the walk with Tab runs in Chromium only, as in pages.spec.ts';

for (const [name, [check, wrong, expected, right]] of Object.entries(FAULTS)) {
  test(`found: ${name}`, async ({ page, browserName }) => {
    test.skip(check === keyboardProblems && browserName !== 'chromium', WALKED);
    expect(await problems(page, check, wrong)).toContainEqual(expected);
    expect(await problems(page, check, right)).toEqual([]);
  });
}

test('found: a control in a shadow root that Tab does not reach', async ({ page, browserName }) => {
  test.skip(browserName !== 'chromium', WALKED);
  await page.setContent('<a href="#a">A</a><div id="host"></div><a href="#b">B</a>');
  await page.evaluate(() => {
    const root = document.querySelector('#host')!.attachShadow({ mode: 'open' });
    root.innerHTML = '<button id="in">In</button><button id="gone">Gone</button>';
    root.querySelector<HTMLElement>('#gone')!.addEventListener('focus', (e) => (e.target as HTMLElement).blur());
  });
  expect(await keyboardProblems(page)).toEqual(['2.1.1 Tab does not reach button#gone "Gone"']);
});

test('found: a link to a page that does not exist', async ({ page, baseURL }) => {
  await page.route('**/start', (route) => route.fulfill({ contentType: 'text/html', body: '<title>T</title><h1>A</h1><a href="/no-such-page">Go</a>' }));
  await page.goto(`${baseURL}/start`);
  expect(await contentProblems(page)).toEqual(['a "Go" leads to /no-such-page, which answers 404']);
});
