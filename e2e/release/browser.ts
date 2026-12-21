/**
 * What the release scenarios watch in the browser besides the page itself: Content Security
 * Policy violations (each one fails V1, ADR 0147 point 6) and requests that leave the
 * installation. Both are recorded from before the page's own scripts run.
 */
import { type Page } from '@playwright/test';

import { blankTokens } from './shared';

/** One violation as the browser reports it, with any booking-link token blanked. */
export type Violation = { directive: string; blocked: string; source: string };

type CspWindow = {
  releaseCspViolation: (v: Violation) => Promise<void>;
  releaseCspPending: Set<Promise<void>>;
};

/**
 * Whether a console report of a refused load is the same violation as `event`: Chromium writes
 * both for one violation, the console line naming the blocked address, or "inline" or "eval".
 */
function sameViolation(line: string, event: Violation): boolean {
  if (/^https?:/.test(event.blocked)) return line.includes(event.blocked);
  if (event.blocked === 'inline' || event.blocked === 'eval') return line.toLowerCase().includes(event.blocked);
  return false;
}

/**
 * The violations once: every event, and each console report that no event already accounts for
 * (a violation the document's listener did not see, such as one before the listener was there).
 */
function distinct(events: Violation[], console: Violation[]): Violation[] {
  const paired = new Set<number>();
  const unexplained = console.filter((line) => {
    const match = events.findIndex((event, i) => !paired.has(i) && sameViolation(line.blocked, event));
    if (match < 0) return true;
    paired.add(match);
    return false;
  });
  return [...events, ...unexplained];
}

/**
 * Start recording CSP violations on `page`, for every document it loads from now on: each
 * document's `securitypolicyviolation` events are handed to the test process at once (an exposed
 * binding, which no page policy blocks and no navigation empties), and the browser's console
 * reports of a refused load are kept beside them. Returns a reader that first waits until the
 * current document's reports have all arrived, then returns everything recorded so far, each
 * violation once. A reader that cannot reach the page throws: a read never fails quietly.
 */
export async function watchCsp(page: Page): Promise<() => Promise<Violation[]>> {
  const events: Violation[] = [];
  const console: Violation[] = [];
  page.on('console', (message) => {
    if (/Content Security Policy/i.test(message.text())) {
      console.push({ directive: 'console', blocked: blankTokens(message.text()), source: blankTokens(message.location().url) });
    }
  });
  await page.exposeBinding('releaseCspViolation', (_source, v: Violation) => {
    events.push({ directive: String(v.directive), blocked: blankTokens(String(v.blocked)), source: blankTokens(String(v.source)) });
  });
  await page.addInitScript(() => {
    const w = window as unknown as CspWindow;
    w.releaseCspPending = new Set();
    document.addEventListener('securitypolicyviolation', (event) => {
      const sent = w.releaseCspViolation({ directive: event.effectiveDirective, blocked: event.blockedURI, source: event.sourceFile });
      w.releaseCspPending.add(sent);
      void sent.finally(() => w.releaseCspPending.delete(sent));
    });
  });
  return async () => {
    // A report resolves only once the test process has recorded it.
    await page.evaluate(() => Promise.all((window as unknown as CspWindow).releaseCspPending));
    return distinct(events, console);
  };
}

/** Start recording requests from `page` to any origin but the installation's; returns them (origins only). */
export function watchExternal(page: Page, own: string): () => string[] {
  const origins = new Set<string>();
  const ownOrigin = new URL(own).origin;
  page.on('request', (request) => {
    const url = request.url();
    if (url.startsWith('http') && new URL(url).origin !== ownOrigin) origins.add(new URL(url).origin);
  });
  return () => [...origins];
}
