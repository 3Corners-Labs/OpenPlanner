/**
 * Lighthouse accessibility audit of every page variant in pages.json and, with the same bar, of the
 * public website's pages (site.ts, ADR 0087 step 2: served from site/dist by host/serve-site.mjs).
 * Fails (exit 1) when any variant scores below MIN_SCORE. Uses Playwright's Chromium, or the
 * browser at CHROME_PATH when set.
 */
import { chromium } from '@playwright/test';
import * as chromeLauncher from 'chrome-launcher';
import lighthouse from 'lighthouse';

import { pageVariants } from '../pages.ts';
import { SITE_NOTES_PAGES, SITE_PAGES, SITE_TRUST_PAGES, SITE_URL, siteBuilt } from '../site.ts';

const MIN_SCORE = 95;
const baseUrl = process.env.BASE_URL ?? 'http://127.0.0.1:8000';
// The website is on its own origin; its pages carry their language in the path, not in ?lang=.
// Without a build it is left out on a developer's machine and is a failure in CI (see siteBuilt).
if (!siteBuilt() && process.env.CI) {
  console.error('FAIL site/dist is missing: build the site first');
  process.exit(1);
}
const sitePages = siteBuilt() ? [...SITE_PAGES, ...SITE_NOTES_PAGES, ...SITE_TRUST_PAGES] : [];
if (sitePages.length === 0) console.log('No site build in site/dist; the website is left out.');
const variants = [
  ...pageVariants(),
  ...sitePages.map((page) => ({ title: page.title, path: new URL(page.path, SITE_URL).href, cookie: undefined })),
];

/** Wait until a server that CI started a moment ago in the background answers (it binds asynchronously). */
async function waitFor(url) {
  for (let attempt = 0; attempt < 60; attempt++) {
    if (await fetch(url).then((response) => response.ok, () => false)) return;
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`${url} did not answer in 30 s`);
}
if (sitePages.length > 0) await waitFor(new URL('/__up', SITE_URL).href);

const chrome = await chromeLauncher.launch({
  chromePath: process.env.CHROME_PATH ?? chromium.executablePath(),
  chromeFlags: ['--headless=new', '--no-sandbox'],
});
// A page that opens only for the browser holding a cookie (pages.json `cookie`, the request page
// of ADR 0121) gets it in the browser's own cookie store, and Lighthouse keeps that store for it:
// an extra Cookie header did not reach the page (draft #826 scored the refusal: 0).
const cdp = await chromium.connectOverCDP(`http://127.0.0.1:${chrome.port}`);
const store = cdp.contexts()[0];
let failed = false;
try {
  for (const variant of variants) {
    const cookie = variant.cookie;
    if (cookie) await store.addCookies([{ ...cookie, url: baseUrl }]);
    const result = await lighthouse(new URL(variant.path, baseUrl).href, {
      port: chrome.port,
      onlyCategories: ['accessibility'],
      output: 'json',
      logLevel: 'error',
      disableStorageReset: Boolean(cookie),
    });
    const error = result?.lhr.runtimeError;
    const score = Math.round((result?.lhr.categories.accessibility.score ?? 0) * 100);
    const ok = error === undefined && score >= MIN_SCORE;
    failed ||= !ok;
    const why = error === undefined ? '' : ` (${error.code}: ${error.message})`;
    console.log(`${ok ? 'PASS' : 'FAIL'} ${score} ${variant.title}${why}`);
    if (cookie) await store.clearCookies();
  }
} finally {
  await cdp.close().catch(() => undefined);
  await chrome.kill();
}
process.exit(failed ? 1 : 0);
