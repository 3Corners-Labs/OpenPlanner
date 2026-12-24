/**
 * The public website's pages under test (ADR 0087 step 2): the build of `site/` served by
 * host/serve-site.mjs. Unlike pages.json these pages are on another origin than the app and
 * their language is the path (`/` Dutch, `/en/` English), not `?lang=` (ADR 0087 point 3), so
 * they have their own short lists. tests/site.spec.ts and scripts/lighthouse.mjs both read it.
 */
import { existsSync } from 'node:fs';

/** Where host/serve-site.mjs serves the build: its port (SITE_HOST_PORT, default 8002) unless SITE_URL says otherwise. */
// `||`, not `??`: a variable that is set but empty (a CI step that exports `SITE_URL=`) means unset.
export const SITE_URL = process.env.SITE_URL || `http://localhost:${process.env.SITE_HOST_PORT || 8002}`;

export interface SitePage {
  /** The page's language, which is also its `lang` attribute. */
  locale: 'nl' | 'en';
  /** Path under SITE_URL. */
  path: string;
  /** Name used in test titles and in the Lighthouse report. */
  title: string;
}

export const SITE_PAGES: readonly SitePage[] = [
  { locale: 'nl', path: '/', title: 'website (nl)' },
  { locale: 'en', path: '/en/', title: 'website (en)' },
];

/**
 * The release notes per version and per release candidate (ADR 0144): a page of its own in each
 * language, without the demo and the tour, so tests/site.spec.ts walks it with its own tests.
 * Lighthouse reads both lists.
 */
export const SITE_NOTES_PAGES: readonly SitePage[] = [
  { locale: 'nl', path: '/release-notes/', title: 'website release notes (nl)' },
  { locale: 'en', path: '/en/release-notes/', title: 'website release notes (en)' },
];

/**
 * The trust page (ADR 0087 point 12): per topic what is built, how it is tested and what is not done
 * yet. A page without a script of its own, walked by tests/site-trust.spec.ts; Lighthouse reads it too.
 */
export const SITE_TRUST_PAGES: readonly SitePage[] = [
  { locale: 'nl', path: '/vertrouwen/', title: 'website trust page (nl)' },
  { locale: 'en', path: '/en/trust/', title: 'website trust page (en)' },
];

/**
 * Whether `site/dist` holds a build. Without one the specs skip and Lighthouse leaves the site out on a
 * developer's machine; in CI (CI=true) a missing build is a failure, never a silent pass. Build it with
 * the fixed release list that the live list has to replace:
 *   python -m scripts.build_site --out site/dist --releases e2e/site-releases.json --commit local
 */
export function siteBuilt(): boolean {
  return existsSync(new URL('../site/dist/index.html', import.meta.url));
}
