/**
 * The release scenarios' own `test` (ADR 0147): each scenario's made-up participant, its
 * evidence and its Allure metadata.
 *
 * Evidence is safe to keep (CLAUDE.md, Privacy rules; the same rules as the verify-openplanner
 * skill): a screenshot masks the participant's form fields and every place their values show, a
 * text note has booking-link tokens blanked (`/b/<token>`) and the participant's values replaced
 * by placeholders, and an email is kept as a note of its subject, links (tokens blanked) and
 * attachment names, never its body. No trace, HAR or raw message is attached.
 */
import { test as base, type Page, type TestDetails } from '@playwright/test';

import { target } from './env';
import * as scrub from './scrub.mjs';
import { blankTokens, NL, type MailMessage, type MailRun } from './shared';

/** The made-up participant of one scenario in one run (a reserved domain, ADR 0147 point 1). */
export type Participant = { first: string; last: string; email: string };

/** First name of every made-up participant: the planner's agenda shows only this. */
export const FIRST_NAME = scrub.FIRST_NAME as string;

/** `text` with booking-link tokens blanked and participant values replaced (scrub.mjs). */
export const redact = scrub.redact as (text: string) => string;

/**
 * The participant of scenario `code` in this run. Each scenario has its own address, so the
 * service's limit per address (ADR 0066, one by default) never refuses a second scenario of the
 * same run, and each can run alone.
 */
export function participantFor(code: string): Participant {
  const run = `${process.env.RELEASE_RUN_ID}-${code.toLowerCase()}`;
  return { first: FIRST_NAME, last: `Run-${run}`, email: `regressie.${run}@example.org` };
}

/** The Mailpit client's view of a run for one participant. */
export function mailRun(who: Participant): MailRun {
  return { web: target.baseUrl(), mail: target.mailUrl(), participant: who, passwords: [] };
}

/** How a scenario is filed in the report: Allure epic, feature and story, and its tags. */
export type Filing = { epic: string; feature: string; story: string; tags: string[] };

/** The test details of a scenario: its tags and its Allure labels as annotations. */
export function filed({ epic, feature, story, tags }: Filing): TestDetails {
  return {
    tag: tags,
    annotation: [
      { type: 'allure.label.epic', description: epic },
      { type: 'allure.label.feature', description: feature },
      { type: 'allure.label.story', description: story },
    ],
  };
}

/** Writes a scenario's evidence into its test result, where the reporters pick it up. */
export class Evidence {
  private count = 0;

  constructor(
    private readonly info: ReturnType<typeof base.info>,
    private readonly who: Participant,
  ) {}

  private name(step: string): string {
    this.count += 1;
    return `${String(this.count).padStart(2, '0')}-${step}`;
  }

  /** A full-page screenshot with the participant's fields and values masked. */
  async shot(page: Page, step: string): Promise<void> {
    const body = await page.screenshot({
      fullPage: true,
      mask: [
        page.getByLabel(NL.firstName),
        page.getByLabel(NL.lastName),
        page.getByLabel(NL.email),
        page.getByLabel(NL.phone),
        page.getByText(this.who.first),
        page.getByText(this.who.last),
        page.getByText(this.who.email),
      ],
    });
    await this.info.attach(this.name(step), { body, contentType: 'image/png' });
  }

  /** A text note (JSON), redacted. */
  async note(step: string, value: unknown): Promise<void> {
    const body = redact(JSON.stringify(value, null, 2));
    await this.info.attach(this.name(step), { body, contentType: 'application/json' });
  }

  /** An email as a note: subject, recipients, links with tokens blanked, attachment names. */
  async email(step: string, message: MailMessage, links: string[]): Promise<void> {
    await this.note(step, {
      subject: message.Subject,
      to: (message.To ?? []).map((to) => to.Address),
      date: message.Date,
      links: links.map(blankTokens),
      attachments: (message.Attachments ?? []).map((a) => ({ name: a.FileName, type: a.ContentType, size: a.Size })),
    });
  }
}

/** What `page.evaluate` throws when the page it ran in navigates away: the navigation we asked for. */
const NAVIGATING = /Execution context was destroyed|because of a navigation/i;
/** A booking-link token in an address path. */
const TOKEN_IN_PATH = /\/b\/[A-Za-z0-9_-]{20,}/;

/**
 * Open a link from an email without its address reaching a step title or an error: the browser
 * is sent there from the page, and the wait reads the address itself. The application trades the
 * token for a cookie and redirects (ADR 0093). The wait starts before the link is followed and
 * ends only on a new document of the link's origin whose address holds no token, so a page that
 * was already open there never counts. Any error but the expected navigation fails the step.
 */
export async function openEmailedLink(page: Page, url: string): Promise<void> {
  const origin = new URL(url).origin;
  const main = page.mainFrame();
  const timeout = 45_000;
  // Registered before the link is followed: the first new document of the main frame.
  const arrived = page.waitForEvent('framenavigated', { predicate: (frame) => frame === main, timeout });
  try {
    await page.evaluate((to) => window.location.assign(to), url);
  } catch (error) {
    if (!NAVIGATING.test(String(error))) {
      arrived.catch(() => {});
      throw new Error(`the emailed link could not be opened: ${redact(String(error)).split('\n')[0]}`);
    }
  }
  try {
    await arrived;
    // A new document is there; from now on the address it settles on is the link's.
    await page.waitForURL((at) => at.origin === origin && !TOKEN_IN_PATH.test(at.pathname), { timeout, waitUntil: 'load' });
  } catch (error) {
    // The cause, with any token blanked: Playwright's call log names the addresses it saw.
    const cause = redact(String(error)).split('\n')[0];
    throw new Error(`the emailed link did not lead to a page without the token in its address: ${cause}`);
  }
}

/** Put a secret into a field without its value appearing in a step title, a log or a report. */
export async function typeSecret(page: Page, selector: string, value: string): Promise<void> {
  await page.locator(selector).evaluate((element, secret) => {
    const field = element as HTMLInputElement;
    field.value = secret;
    field.dispatchEvent(new Event('input', { bubbles: true }));
    field.dispatchEvent(new Event('change', { bubbles: true }));
  }, value);
}

type Fixtures = { who: Participant; evidence: Evidence };

/**
 * `test` with the scenario's participant (`who`, from the first tag that names a scenario code,
 * e.g. `@A1`) and its `evidence`.
 */
export const test = base.extend<Fixtures>({
  who: async ({}, use, info) => {
    const code = info.tags.map((tag) => /^@([A-Z]\d+)$/.exec(tag)?.[1]).find(Boolean);
    if (!code) throw new Error(`${info.title}: no scenario code tag such as @A1`);
    await use(participantFor(code));
  },
  evidence: async ({ who }, use, info) => {
    await use(new Evidence(info, who));
  },
});

export { expect } from '@playwright/test';
