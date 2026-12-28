/**
 * The checks of wcag.ts find what they are meant to find: each runs on a small page with one
 * fault, and on the same page without it. A check that cannot fail proves nothing (ADR 0161).
 */
import { expect, test, type Page } from '@playwright/test';

import { brokenWords, keyboardProblems, missingComponents, reflowProblems, textSpacingProblems } from '../wcag';

test.skip(({ browserName }) => browserName !== 'chromium', 'the same in every browser');

const sound = `<p><a id="one" href="#a">One</a> <button id="two">Two</button></p>
  <label><input type="radio" name="r" id="r1"> A</label><label><input type="radio" name="r" id="r2"> B</label>
  <label>Three <input id="three"></label>`;

async function problems(page: Page, html: string): Promise<string[]> {
  await page.setContent(`<!doctype html><html lang="en"><body>${html}</body></html>`);
  return keyboardProblems(page);
}

test('a sound page has no keyboard problems', async ({ page }) => {
  expect(await problems(page, sound)).toEqual([]);
});

const FAULTS: Record<string, [string, string]> = {
  'a control that lets focus go at once': [
    `${sound}<button id="lost" onfocus="this.blur()">Lost</button><a href="#z">Z</a>`,
    '2.1.1 Tab does not reach button #lost',
  ],
  'a control that keeps the focus': [
    `${sound}<input id="trap" onkeydown="if (event.key === 'Tab') event.preventDefault()"><a href="#z">Z</a>`,
    '2.1.2 the focus does not leave input #trap',
  ],
  'an order of its own by a positive tabindex': [
    `${sound}<a id="first" tabindex="1" href="#f">First</a>`,
    '2.4.3 a #first has a positive tabindex',
  ],
  'a focus that does not show': [
    `${sound}<style>#two:focus { outline: none }</style>`,
    '2.4.7 the focus does not show on button #two',
  ],
  'a focus style that changes the ground and not the text': [
    `${sound}<style>#two { color: #fff; background: #000 } #two:focus { background: #ffbf47 }</style>`,
    '1.4.3 button #two has contrast 1.6:1 while it has focus',
  ],
  'a control under a fixed bar': [
    `${sound}<div style="position:fixed;inset:0;background:#fff"></div>`,
    '2.4.11 button #two is covered while it has focus',
  ],
};

for (const [name, [html, expected]] of Object.entries(FAULTS)) {
  test(`found: ${name}`, async ({ page }) => {
    expect(await problems(page, html)).toContain(expected);
  });
}

test('found: a control in a shadow root that Tab does not reach', async ({ page }) => {
  await page.setContent('<a href="#a">A</a><div id="host"></div><a href="#b">B</a>');
  await page.evaluate(() => {
    const root = document.querySelector('#host')!.attachShadow({ mode: 'open' });
    root.innerHTML = '<button id="in">In</button><button id="gone">Gone</button>';
    root.querySelector<HTMLElement>('#gone')!.addEventListener('focus', (e) => (e.target as HTMLElement).blur());
  });
  expect(await keyboardProblems(page)).toEqual(['2.1.1 Tab does not reach button #gone']);
});

test('found: text that a fixed height cuts off at the spacing of 1.4.12', async ({ page }) => {
  const box = (style: string) => `<div class="box" style="width:12em;overflow:hidden;${style}">Two lines of text in a box</div>`;
  await page.setContent(box('height:2.4em;line-height:1.2'));
  expect(await textSpacingProblems(page)).toEqual(['1.4.12 text is cut off in div.box']);
  await page.setContent(box(''));
  expect(await textSpacingProblems(page)).toEqual([]);
});

test('found: a page wider than 320 px', async ({ page }) => {
  await page.setContent('<div style="width:400px">Wide</div>');
  expect(await reflowProblems(page)).toHaveLength(1);
  await page.setContent('<div>Narrow</div>');
  expect(await reflowProblems(page)).toEqual([]);
});

test('found: an ordinary word broken by a column that is too narrow', async ({ page }) => {
  const column = (width: string, text: string) => `<p style="width:${width};overflow-wrap:anywhere">${text}</p>`;
  await page.setContent(column('3em', 'december'));
  expect(await brokenWords(page)).toEqual(['a word is broken in p.: december']);
  await page.setContent(column('10em', 'in december') + column('3em', 'https://example.org/a-long-address'));
  expect(await brokenWords(page)).toEqual([]);
});

test('found: a control that runs through the padding of its box', async ({ page }) => {
  const box = (width: string) => `<div style="padding:1rem"><input id="in" style="box-sizing:border-box;width:${width}"></div>`;
  await page.setContent(box('calc(100% + 0.5rem)'));
  expect(await reflowProblems(page)).toEqual(['1.4.10 a control sticks out of its box: input #in']);
  await page.setContent(box('100%'));
  expect(await reflowProblems(page)).toEqual([]);
});

test('found: a component whose script did not load', async ({ page }) => {
  await page.setContent('<x-widget></x-widget>');
  expect(await missingComponents(page)).toEqual(['x-widget did not load']);
  await page.setContent('<p>Text</p>');
  expect(await missingComponents(page)).toEqual([]);
});
