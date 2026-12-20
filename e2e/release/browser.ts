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
 * Start recording CSP violations on `page`: the `securitypolicyviolation` events of every
 * document and the browser's console reports of a refused load. Returns a reader.
 */
export async function watchCsp(page: Page): Promise<() => Promise<Violation[]>> {
  const console: Violation[] = [];
  page.on('console', (message) => {
    if (/Content Security Policy/i.test(message.text())) {
      console.push({ directive: 'console', blocked: blankTokens(message.text()), source: blankTokens(message.location().url) });
    }
  });
  await page.addInitScript(() => {
    const w = window as unknown as { cspViolations: { directive: string; blocked: string; source: string }[] };
    w.cspViolations = [];
    document.addEventListener('securitypolicyviolation', (event) => {
      w.cspViolations.push({ directive: event.effectiveDirective, blocked: event.blockedURI, source: event.sourceFile });
    });
  });
  return async () => {
    const events = await page
      .evaluate(() => (window as unknown as { cspViolations?: Violation[] }).cspViolations ?? [])
      .catch(() => [] as Violation[]);
    const blanked = events.map((v) => ({ directive: v.directive, blocked: blankTokens(v.blocked), source: blankTokens(v.source) }));
    return [...blanked, ...console];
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
