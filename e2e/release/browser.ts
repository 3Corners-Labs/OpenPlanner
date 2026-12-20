/**
 * What the release scenarios watch in the browser besides the page itself: Content Security
 * Policy violations (each one fails V1, ADR 0147 point 6) and requests that leave the
 * installation. Both are recorded from before the page's own scripts run.
 */
import { type Page } from '@playwright/test';

import { blankTokens } from './shared';

/** One violation as the browser reports it, with any booking-link token blanked. */
export type Violation = { directive: string; blocked: string; source: string };

/**
 * Start recording CSP violations on `page`, for every document it loads from now on: each
 * document's `securitypolicyviolation` events are handed to the test process at once (an exposed
 * binding, which no page policy blocks and no navigation empties), and the browser's console
 * reports of a refused load are kept beside them. Returns a reader of everything recorded so far;
 * it reads the test process's own list, so there is no read that can fail and look clean.
 */
export async function watchCsp(page: Page): Promise<() => Violation[]> {
  const seen: Violation[] = [];
  page.on('console', (message) => {
    if (/Content Security Policy/i.test(message.text())) {
      seen.push({ directive: 'console', blocked: blankTokens(message.text()), source: blankTokens(message.location().url) });
    }
  });
  await page.exposeBinding('releaseCspViolation', (_source, v: Violation) => {
    seen.push({ directive: String(v.directive), blocked: blankTokens(String(v.blocked)), source: blankTokens(String(v.source)) });
  });
  await page.addInitScript(() => {
    const report = (window as unknown as { releaseCspViolation: (v: Violation) => Promise<void> }).releaseCspViolation;
    document.addEventListener('securitypolicyviolation', (event) => {
      void report({ directive: event.effectiveDirective, blocked: event.blockedURI, source: event.sourceFile });
    });
  });
  return () => [...seen];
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
