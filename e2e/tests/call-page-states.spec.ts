/**
 * The island gates on every state of the call page after the click (ADR 0123 step 8, ADR 0118 point
 * 10, docs/islands.md): `islands.spec.ts` runs them on the start state the server renders, and the
 * states the scripts reach are walked here against the test double of the video SDK (e2e/vendor/webex/,
 * placed by the end-to-end stack): connecting, the lobby, the call, the call with the chat, the
 * failure, left and ended.
 *
 * For each state: nothing scrolls sideways at 320 px and axe finds nothing (WCAG 1.4.10: 320 CSS
 * pixels is what 400 % zoom leaves of a 1280 px window, so one width covers both, as in
 * islands.spec.ts); with forced colours and reduced motion axe finds nothing; every visible control
 * of the state is reached with Tab alone and focus is never lost; and from the first load to the
 * state no script is refused by the call page's content security policy and the page throws nothing.
 * "Scripts off" does not apply here: these states exist only with the page's scripts.
 */
import { expect, test, type Page, type Route } from '@playwright/test';

import { control, CONNECTING, FAILED, granted, heading, IN_CALL, join, open, stubToken, WAITING, type Plan, leaveYes } from '../call-sdk';
import { expectNoAxeViolations } from '../helpers';

test.use({ locale: 'en-US' });

type Reach = {
  name: string;
  heading: string | RegExp;
  plan: Plan;
  chat?: boolean;
  after?: (page: Page) => Promise<void>;
};

const LEFT = 'You left the call';
const ENDED = 'The call has ended';

/** Every state after the click, and how the stand-in brings the page there. */
const STATES: Reach[] = [
  // Each attempt waits longer than the connect setting allows, so the page stays in connecting
  // and tries again by itself until its last attempt: long enough for the gates.
  { name: 'connecting', heading: CONNECTING, plan: { delay: 120_000 } },
  { name: 'lobby', heading: WAITING, plan: { lobby: true } },
  { name: 'call', heading: IN_CALL, plan: {} },
  { name: 'call with the chat', heading: IN_CALL, plan: {}, chat: true },
  { name: 'failed', heading: FAILED, plan: { always: true } },
  {
    name: 'left',
    heading: LEFT,
    plan: {},
    after: async (page) => {
      await expect(heading(page, IN_CALL)).toBeVisible();
      await page.getByRole('button', { name: 'Leave the call' }).click();
      await leaveYes(page).click();
    },
  },
  {
    name: 'ended',
    heading: ENDED,
    plan: {},
    after: async (page) => {
      await expect(heading(page, IN_CALL)).toBeVisible();
      await control(page, 'end');
    },
  },
];

/** Answer the chat's address with an empty thread, as the server does for a new conversation. */
async function quietChat(page: Page): Promise<void> {
  await page.route('**/call/chat**', (route: Route) =>
    route
      .fulfill({
        status: 200,
        contentType: 'application/json',
        headers: { 'cache-control': 'no-store' },
        body: JSON.stringify({ messages: [], states: {}, staff: '', closed: null, more: false }),
      })
      .catch(() => undefined),
  );
}

/** Collect what the content security policy refuses and what the page throws, from the first load. */
function watch(page: Page, browserName: string): string[] {
  const problems: string[] = [];
  page.on('console', (m) => {
    // As islands.spec.ts: WebKit reports a refused stylesheet on every page of the site.
    if (browserName === 'webkit' && /refused to apply a stylesheet/i.test(m.text())) return;
    if (/content security policy|refused to (load|execute|apply)/i.test(m.text())) problems.push(m.text());
  });
  page.on('pageerror', (e) => problems.push(e.message));
  return problems;
}

/** Open the page with the stand-in's plan and walk it to `reach`'s state. */
async function reachState(page: Page, reach: Reach): Promise<void> {
  await stubToken(page, granted());
  if (reach.chat) await quietChat(page);
  await open(page, reach.plan, reach.chat ? 'call_chat_page' : 'call_page');
  await join(page);
  if (reach.after) await reach.after(page);
  await expect(heading(page, reach.heading)).toBeVisible({ timeout: 40_000 });
}

/**
 * Mark the visible, enabled controls of the page as it stands, each by its own number
 * (`data-gate-stop`), and return their names by number. An element is told apart by itself, not by
 * its text: two links to the same address with the same words are two stops.
 */
async function markControls(page: Page): Promise<Record<string, string>> {
  return page.evaluate(() => {
    const names: Record<string, string> = {};
    Array.from(document.querySelectorAll('a[href], button, input, select, textarea, [tabindex]'))
      .filter((el) => {
        const h = el as HTMLElement;
        if ((h as HTMLButtonElement).disabled || h.tabIndex < 0) return false;
        const r = h.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && getComputedStyle(h).visibility !== 'hidden';
      })
      .forEach((el, i) => {
        (el as HTMLElement).dataset.gateStop = String(i);
        names[String(i)] = `${el.tagName} ${el.textContent?.trim() ?? ''}`.trim();
      });
    return names;
  });
}

/** The number of the focused element; one that was not marked gets a number of its own; '' is the document. */
async function focusedStop(page: Page): Promise<string> {
  return page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    if (!el || el === document.body) return '';
    if (!el.dataset.gateStop) el.dataset.gateStop = `unmarked ${el.tagName}`;
    return el.dataset.gateStop;
  });
}

for (const reach of STATES) {
  test.describe(`call page, ${reach.name}`, () => {
    test('320 px: no sideways scroll and no violations', async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 800 });
      await reachState(page, reach);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow).toBeLessThanOrEqual(0);
      await expectNoAxeViolations(page);
    });

    test('forced colours and reduced motion: no violations', async ({ browser, browserName }) => {
      test.skip(browserName !== 'chromium', 'forced colours are emulated in Chromium');
      const context = await browser.newContext({ locale: 'en-US', forcedColors: 'active', reducedMotion: 'reduce' });
      try {
        const page = await context.newPage();
        await reachState(page, reach);
        expect(await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches)).toBe(true);
        await expectNoAxeViolations(page);
      } finally {
        await context.close();
      }
    });

    test('keyboard: Tab reaches every visible control of the state and focus is never lost', async ({ page }) => {
      await reachState(page, reach);
      // The page moves focus to the new state's heading: it is never left on the document.
      const title = heading(page, reach.heading);
      await expect(title).toBeFocused();
      const names = await markControls(page);
      expect(Object.keys(names).length).toBeGreaterThan(0);
      // From the heading forwards to the end of the page and backwards to its top: Tab does not
      // wrap round reliably (Firefox leaves the page for a varying number of presses, helpers.ts).
      // Each walk stops where focus leaves the page or comes back to a stop it had, so focus that
      // falls to the document or is caught halfway leaves the controls after it unseen.
      const seen = new Set<string>();
      for (const key of ['Tab', 'Shift+Tab']) {
        await title.focus();
        const walk = new Set<string>();
        for (let i = 0; i < 60; i += 1) {
          await page.keyboard.press(key);
          const stop = await focusedStop(page);
          if (stop === '' || walk.has(stop)) break;
          walk.add(stop);
          seen.add(stop);
        }
      }
      const missed = Object.keys(names).filter((n) => !seen.has(n)).map((n) => names[n]);
      expect(missed).toEqual([]);
      // A stop that is no visible control is a place where keyboard focus vanishes from sight.
      expect([...seen].filter((stop) => stop.startsWith('unmarked'))).toEqual([]);
    });

    test('no script is refused by the content security policy and the page throws nothing', async ({ page, browserName }) => {
      const problems = watch(page, browserName);
      await reachState(page, reach);
      await page.waitForTimeout(500);
      expect(problems).toEqual([]);
    });
  });
}
