/**
 * The staff side of the release scenarios: signing in at the installation's bundled identity
 * provider with an account of the Secret `release-scenarios`, and reading the service's agenda.
 * Passwords and one-time codes go into the fields through the page (`typeSecret`), so no step
 * title, log line or report holds them.
 */
import { type Locator, type Page } from '@playwright/test';

import { type StaffAccount } from './env';
import { FIRST_NAME, typeSecret } from './fixtures';
import { escapeRe, NL, T, until } from './shared';
import { base32Decode, oneTimeCode } from '../totp';

/** The portal's side navigation, there once a sign-in is complete. */
const adminMenu = (page: Page): Locator => page.getByRole('navigation', { name: NL.adminMenu });

/**
 * Open `path` and sign in as `account`: the e-mail-first page when the portal routes logins by
 * address (ADR 0083), the identity provider's password page, and its one-time code when the realm
 * asks for one (the account's authenticator secret).
 */
export async function signIn(page: Page, account: StaffAccount, path = '/admin/'): Promise<void> {
  await page.goto(path);
  if (new URL(page.url()).pathname === '/admin/login') {
    await page.locator('#identifier').fill(account.username);
    await page.locator('#identifier').press('Enter');
  }
  await page.locator('#username').waitFor({ timeout: 30_000 });
  await page.locator('#username').fill(account.username);
  await typeSecret(page, '#password', account.password);
  await page.locator('#password').press('Enter');
  const asked = await until(
    'the portal or the identity provider asking for a one-time code',
    async () => ((await adminMenu(page).count()) ? 'portal' : (await page.locator('#otp').count()) ? 'code' : null),
    30_000,
  );
  if (asked === 'code') {
    if (!account.totp) throw new Error('the realm asks for a one-time code: set the account\'s _TOTP key in the Secret');
    await typeSecret(page, '#otp', oneTimeCode(base32Decode(account.totp)));
    await page.locator('#otp').press('Enter');
    await adminMenu(page).waitFor({ timeout: 30_000 });
  }
}

/** The agenda day of `service` with the made-up participants' rows at `timeLabel` ("HH:MM"). */
export class AgendaDay {
  constructor(
    private readonly page: Page,
    private readonly service: string,
    private readonly day: string,
    private readonly timeLabel: string,
  ) {}

  /** Open (or reload) the day; the planner is signed in already. */
  async open(): Promise<void> {
    await this.page.goto(`/admin/groups/${this.service}/agenda?day=${this.day}`);
    await this.page.locator('#agenda-heading').waitFor();
  }

  /** Rows of made-up participants whose row header starts at the time (it reads "<start>–<end>"). */
  rows(): Locator {
    return this.page
      .getByRole('row')
      .filter({ hasText: FIRST_NAME })
      .filter({ has: this.page.locator('th', { hasText: new RegExp(`^${escapeRe(this.timeLabel)}–`) }) });
  }

  private chip(text: string | RegExp): Locator {
    return this.page.getByText(text, { exact: typeof text === 'string' });
  }

  /** How many of those rows are cancelled, pending confirmation, and neither. */
  async count(): Promise<{ cancelled: number; pending: number; held: number }> {
    const cancelled = this.rows().filter({ has: this.chip(NL.agendaCancelled) });
    const pending = this.rows().filter({ has: this.chip(new RegExp(escapeRe(T.agendaPending))) });
    const open = this.rows().filter({ hasNot: this.chip(NL.agendaCancelled) });
    const held = open.filter({ hasNot: this.chip(new RegExp(escapeRe(T.agendaPending))) });
    return { cancelled: await cancelled.count(), pending: await pending.count(), held: await held.count() };
  }
}
