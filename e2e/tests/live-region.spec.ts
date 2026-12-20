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
async function serve(page: Page, answer: (route: Route, asked: number) => Promise<void>): Promise<{ asked: () => number }> {
  let asked = 0;
  await page.route(`${ORIGIN}/**`, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/live-region.js') return route.fulfill({ contentType: 'text/javascript', body: SCRIPT });
    if (path === '/poll') {
      asked += 1;
      return answer(route, asked);
    }
    return route.fulfill({ contentType: 'text/html', body: PAGE });
  });
  await page.clock.install();
  await page.goto(`${ORIGIN}/`);
  return { asked: () => asked };
}

const ok = (body: string) => (route: Route) => route.fulfill({ status: 200, contentType: 'text/html', body });

/** Let the script ask once more: the clock moves past its interval, then the answer is waited for. */
async function tick(page: Page, seconds = 5): Promise<void> {
  await page.clock.runFor(seconds * 1000 + 100);
}

test('a sentence is announced when it changes and not again while it stays', async ({ page }) => {
  const { asked } = await serve(page, (route, n) => ok(fragment(n === 1 ? 'Two' : 'Three'))(route));
  const announce = page.locator('[data-live-announce]');
  await tick(page);
  await expect(announce).toHaveText('Two');
  await page.evaluate(() => {
    const w = window as unknown as { writes: number };
    w.writes = 0;
    new MutationObserver((list) => (w.writes += list.length)).observe(document.querySelector('[data-live-announce]')!, {
      childList: true,
      characterData: true,
    });
  });
  await tick(page);
  await expect(announce).toHaveText('Three');
  await tick(page); // the same sentence once more
  await expect.poll(asked).toBeGreaterThanOrEqual(3);
  // "Three" was written once, and the third answer (also "Three") wrote nothing.
  expect(await page.evaluate(() => (window as unknown as { writes: number }).writes)).toBe(1);
});

test('the fragment is busy while the request is out and not after', async ({ page }) => {
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => (release = resolve));
  await serve(page, async (route) => {
    await held;
    await route.fulfill({ status: 204, body: '' });
  });
  const live = page.locator('[data-live-fragment]');
  await expect(live).not.toHaveAttribute('aria-busy', 'true');
  await tick(page);
  await expect(live).toHaveAttribute('aria-busy', 'true');
  release();
  await expect(live).not.toHaveAttribute('aria-busy', 'true');
});

test('three failed requests in a row mark the region stale once, and a good answer ends it', async ({ page }) => {
  let failing = true;
  await serve(page, (route) => (failing ? route.fulfill({ status: 500, body: '' }) : ok(fragment('Back'))(route)));
  const region = page.locator('[data-live]');
  const announce = page.locator('[data-live-announce]');
  await tick(page);
  await tick(page);
  await expect(region).not.toHaveAttribute('data-stale', '');
  await tick(page);
  await expect(region).toHaveAttribute('data-stale', '');
  await expect(announce).toHaveText('Out of date');
  await announce.evaluate((el) => (el.textContent = 'read')); // a fourth failure must not write it again
  await tick(page);
  await expect(announce).toHaveText('read');
  failing = false;
  await tick(page);
  await expect(region).not.toHaveAttribute('data-stale', '');
});

test('a region that names its own count goes stale at that count', async ({ page }) => {
  await serve(page, (route) => route.fulfill({ status: 500, body: '' }));
  await page.evaluate(() => document.querySelector('[data-live]')!.setAttribute('data-stale-after', '1'));
  // The count is read at each failure, so it applies from the next ask on.
  await tick(page);
  await expect(page.locator('[data-live]')).toHaveAttribute('data-stale', '');
});

test('a withdrawn right stops the asking and marks the region stale at once', async ({ page }) => {
  const { asked } = await serve(page, (route) => route.fulfill({ status: 403, body: '' }));
  await tick(page);
  await expect(page.locator('[data-live]')).toHaveAttribute('data-stale', '');
  const before = asked();
  await tick(page, 20);
  expect(asked()).toBe(before);
});

test('the pause button appears with the script, stops the asking and resumes it', async ({ page }) => {
  const { asked } = await serve(page, (route) => route.fulfill({ status: 204, body: '' }));
  const pause = page.locator('[data-live-pause]');
  await expect(pause).toBeVisible();
  await tick(page);
  await expect.poll(asked).toBe(1);

  await pause.click();
  await expect(pause).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('[data-live]')).toHaveAttribute('data-paused', '');
  await tick(page, 20);
  expect(asked()).toBe(1);

  await pause.click();
  await expect(pause).toHaveAttribute('aria-pressed', 'false');
  await expect(page.locator('[data-live]')).not.toHaveAttribute('data-paused', '');
  await expect.poll(asked).toBeGreaterThan(1);
});

test('a final state, with no address to ask, has no pause button', async ({ page }) => {
  await serve(page, ok(fragment('Done', false)));
  const pause = page.locator('[data-live-pause]');
  await expect(pause).toBeVisible();
  await tick(page);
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
  await serve(page, ok(fragment('Two')));
  await page.evaluate(() => {
    const link = document.createElement('a');
    link.href = '#x';
    link.id = 'inside';
    link.textContent = 'inside';
    document.querySelector('[data-live-fragment]')!.appendChild(link);
    link.focus();
  });
  await tick(page);
  await expect(page.locator('#heading')).toBeFocused();
});
