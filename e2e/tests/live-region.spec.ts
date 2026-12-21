/**
 * The rules of `live-region.js` themselves (ADR 0118 point 4, step 3), on a page of its own that
 * the test serves in place of the application: the real script (as the application serves it), a
 * fragment that the test answers, and the clock in the test's hands. No login, no seed. The pages
 * that use the script are checked where they are: `islands.spec.ts` (gates) and the specs of the
 * wallboard, the queue and the agenda.
 */
import { expect, test, type Page, type Route } from '@playwright/test';

const ORIGIN = 'http://live.test';
/** The script as the application under test serves it: the e2e container holds no checkout of `app/`. */
let SCRIPT = '';

test.beforeAll(async ({ request }) => {
  const response = await request.get('/static/live-region.js');
  expect(response.status()).toBe(200);
  SCRIPT = await response.text();
});

function fragment(status: string, poll = true): string {
  const attrs = poll ? ' data-poll="/poll" data-poll-seconds="5"' : '';
  return `<div data-live-fragment${attrs}><span data-live-status hidden>${status}</span><p>${status}</p></div>`;
}

const PAGE = `<!doctype html><html lang="en"><head><title>Fixture</title></head><body><main>
<h1 id="heading" tabindex="-1">Fixture</h1>
<div data-live data-heading="heading">
  <div class="live-controls">
    <button type="button" data-live-pause aria-pressed="false" hidden>Pause updates</button>
    <span data-live-stale-status hidden>Out of date</span>
  </div>
  <p data-live-announce role="status"></p>
  ${fragment('One')}
</div></main><script src="/live-region.js"></script></body></html>`;

/** Serve the fixture, the real script and a `/poll` that `answer` decides on; returns the number of asks. */
async function serve(
  page: Page,
  answer: (route: Route, asked: number) => Promise<void>,
  html: string = PAGE,
): Promise<{ asked: () => number }> {
  let asked = 0;
  await page.route(`${ORIGIN}/**`, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/live-region.js') return route.fulfill({ contentType: 'text/javascript', body: SCRIPT });
    if (path === '/poll') {
      asked += 1;
      return answer(route, asked);
    }
    return route.fulfill({ contentType: 'text/html', body: html });
  });
  await page.clock.install();
  await page.goto(`${ORIGIN}/`);
  return { asked: () => asked };
}

const ok = (body: string) => (route: Route) => route.fulfill({ status: 200, contentType: 'text/html', body });

/**
 * Let the script ask until it has asked `count` times in all, and its answer is dealt with. The
 * script schedules the next ask only after an answer came (in real time), so the clock is moved a
 * step at a time until the number is reached, never in one jump that could pass a timer not set yet.
 */
async function askUntil(page: Page, asked: () => number, count: number): Promise<void> {
  for (let i = 0; i < 100 && asked() < count; i += 1) {
    await page.clock.runFor(5100);
    await page.waitForTimeout(30);
  }
  expect(asked()).toBeGreaterThanOrEqual(count);
  await page.waitForTimeout(100); // the answer of the last ask is handled
}

test('a sentence is announced when it changes and not again while it stays', async ({ page }) => {
  const { asked } = await serve(page, (route, n) => ok(fragment(n === 1 ? 'Two' : 'Three'))(route));
  const announce = page.locator('[data-live-announce]');
  await askUntil(page, asked, 1);
  await expect(announce).toHaveText('Two');
  await page.evaluate(() => {
    const w = window as unknown as { writes: number };
    w.writes = 0;
    new MutationObserver((list) => (w.writes += list.length)).observe(document.querySelector('[data-live-announce]')!, {
      childList: true,
      characterData: true,
    });
  });
  await askUntil(page, asked, 2);
  await expect(announce).toHaveText('Three');
  await askUntil(page, asked, 3); // the same sentence once more
  // "Three" was written once, and the third answer (also "Three") wrote nothing.
  expect(await page.evaluate(() => (window as unknown as { writes: number }).writes)).toBe(1);
});

test('the fragment is busy while the request is out and not after', async ({ page }) => {
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => (release = resolve));
  const { asked } = await serve(page, async (route) => {
    await held;
    await route.fulfill({ status: 204, body: '' });
  });
  const live = page.locator('[data-live-fragment]');
  await expect(live).not.toHaveAttribute('aria-busy', 'true');
  await page.clock.runFor(5100);
  await expect.poll(asked).toBe(1);
  await expect(live).toHaveAttribute('aria-busy', 'true');
  release();
  await expect(live).not.toHaveAttribute('aria-busy', 'true');
});

test('three failed requests in a row mark the region stale once, and a good answer ends it', async ({ page }) => {
  let failing = true;
  const { asked } = await serve(page, (route) =>
    failing ? route.fulfill({ status: 500, body: '' }) : ok(fragment('Back'))(route),
  );
  const region = page.locator('[data-live]');
  const announce = page.locator('[data-live-announce]');
  await askUntil(page, asked, 2);
  await expect(region).not.toHaveAttribute('data-stale', '');
  await askUntil(page, asked, 3);
  await expect(region).toHaveAttribute('data-stale', '');
  await expect(announce).toHaveText('Out of date');
  await announce.evaluate((el) => (el.textContent = 'read')); // a fourth failure must not write it again
  await askUntil(page, asked, 4);
  await expect(announce).toHaveText('read');
  failing = false;
  await askUntil(page, asked, 5);
  await expect(region).not.toHaveAttribute('data-stale', '');
  await expect(announce).toHaveText('Back'); // the warning does not stay in the polite element
});

test('an unchanged answer after old data ends it and says what the page shows now', async ({ page }) => {
  let failing = true;
  const { asked } = await serve(page, (route) =>
    failing ? route.fulfill({ status: 500, body: '' }) : route.fulfill({ status: 204, body: '' }),
  );
  const region = page.locator('[data-live]');
  const announce = page.locator('[data-live-announce]');
  await askUntil(page, asked, 3);
  await expect(announce).toHaveText('Out of date');
  failing = false;
  await askUntil(page, asked, 4);
  await expect(region).not.toHaveAttribute('data-stale', '');
  await expect(announce).toHaveText('One'); // the status sentence of the fragment on the page
});

test('a region that names its own count goes stale at that count', async ({ page }) => {
  const { asked } = await serve(page, (route) => route.fulfill({ status: 500, body: '' }));
  await page.evaluate(() => document.querySelector('[data-live]')!.setAttribute('data-stale-after', '1'));
  await askUntil(page, asked, 1);
  await expect(page.locator('[data-live]')).toHaveAttribute('data-stale', '');
});

test('a withdrawn right stops the asking and marks the region stale at once', async ({ page }) => {
  const { asked } = await serve(page, (route) => route.fulfill({ status: 403, body: '' }));
  await askUntil(page, asked, 1);
  await expect(page.locator('[data-live]')).toHaveAttribute('data-stale', '');
  const before = asked();
  await page.clock.runFor(30_000);
  await page.waitForTimeout(100);
  expect(asked()).toBe(before);
});

test('the pause button appears with the script, stops the asking and resumes it', async ({ page }) => {
  const { asked } = await serve(page, (route) => route.fulfill({ status: 204, body: '' }));
  const pause = page.locator('[data-live-pause]');
  await expect(pause).toBeVisible();
  await askUntil(page, asked, 1);

  await pause.click();
  await expect(pause).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('[data-live]')).toHaveAttribute('data-paused', '');
  await page.clock.runFor(30_000);
  await page.waitForTimeout(100);
  expect(asked()).toBe(1);

  await pause.click();
  await expect(pause).toHaveAttribute('aria-pressed', 'false');
  await expect(page.locator('[data-live]')).not.toHaveAttribute('data-paused', '');
  await expect.poll(asked).toBe(2);
});

test('pausing and resuming within one interval asks once, not twice', async ({ page }) => {
  const { asked } = await serve(page, (route) => route.fulfill({ status: 204, body: '' }));
  const pause = page.locator('[data-live-pause]');
  await askUntil(page, asked, 1);
  await pause.click();
  await pause.click(); // the interval that was running when it was paused has not passed yet
  await expect.poll(asked).toBe(2);
  await page.clock.runFor(4000); // the old timer would fire here
  await page.waitForTimeout(150);
  expect(asked()).toBe(2);
});

test('a final state, with no address to ask, has no pause button', async ({ page }) => {
  const { asked } = await serve(page, ok(fragment('Done', false)));
  const pause = page.locator('[data-live-pause]');
  await expect(pause).toBeVisible();
  await askUntil(page, asked, 1);
  await expect(pause).toBeHidden();
});

test('the pause button never shows on a region that never asks', async ({ page }) => {
  await page.route(`${ORIGIN}/**`, (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/live-region.js') return route.fulfill({ contentType: 'text/javascript', body: SCRIPT });
    return route.fulfill({ contentType: 'text/html', body: PAGE.replace('data-poll="/poll" data-poll-seconds="5"', '') });
  });
  await page.goto(`${ORIGIN}/`);
  await expect(page.locator('[data-live-pause]')).toBeHidden();
});

test('focus inside a replaced fragment moves to the heading, not to the page', async ({ page }) => {
  const { asked } = await serve(page, ok(fragment('Two')));
  await page.evaluate(() => {
    const link = document.createElement('a');
    link.href = '#x';
    link.id = 'inside';
    link.textContent = 'inside';
    document.querySelector('[data-live-fragment]')!.appendChild(link);
    link.focus();
  });
  await askUntil(page, asked, 1);
  await expect(page.locator('#heading')).toBeFocused();
});

test('a region that recovers leaves another region\'s sentence in a shared polite element alone', async ({ page }) => {
  let failing = true;
  const shared = PAGE.replace('<div data-live data-heading="heading">', '<div data-live data-heading="heading" data-announce="shared">')
    .replace('<p data-live-announce role="status"></p>', '')
    .replace('<main>', '<p id="shared" role="status"></p><main>');
  const { asked } = await serve(
    page,
    (route) => (failing ? route.fulfill({ status: 500, body: '' }) : route.fulfill({ status: 204, body: '' })),
    shared,
  );
  const announce = page.locator('#shared');
  await askUntil(page, asked, 3);
  await expect(announce).toHaveText('Out of date');
  await announce.evaluate((el) => (el.textContent = 'Another widget')); // a second region wrote to the shared element
  failing = false;
  await askUntil(page, asked, 4);
  await expect(page.locator('[data-live]')).not.toHaveAttribute('data-stale', '');
  await expect(announce).toHaveText('Another widget');
});

test('pause and resume while a request is out asks once and the fragment stays busy until it is answered', async ({ page }) => {
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => (release = resolve));
  const { asked } = await serve(page, async (route) => {
    await held;
    await route.fulfill({ status: 204, body: '' });
  });
  const live = page.locator('[data-live-fragment]');
  const pause = page.locator('[data-live-pause]');
  await page.clock.runFor(5100);
  await expect.poll(asked).toBe(1);
  await pause.click();
  await pause.click();
  await page.waitForTimeout(150);
  expect(asked()).toBe(1);
  await expect(live).toHaveAttribute('aria-busy', 'true');
  release();
  await expect(live).not.toHaveAttribute('aria-busy', 'true');
  await askUntil(page, asked, 2); // the answer scheduled the next ask
});
