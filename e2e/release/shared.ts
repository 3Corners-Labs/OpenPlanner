/**
 * What the release scenarios take from the verify-openplanner skill (ADR 0147 point 3), with the
 * types its plain JavaScript lacks: the interface texts by catalogue key, the Mailpit client, the
 * slot picker, the waits and the token blanking. `stack-client.mjs` stays the one home of these;
 * this file only names them for TypeScript and adds this suite's own texts (labels.json).
 */
import { readFileSync } from 'node:fs';

import type { Page } from '@playwright/test';

import * as client from '../../.claude/skills/verify-openplanner/scripts/stack-client.mjs';

/** A message as the Mailpit API returns it whole. */
export type MailMessage = {
  ID: string;
  Subject: string;
  Date?: string;
  Text?: string;
  To?: { Address: string }[];
  Attachments?: { FileName: string; ContentType: string; Size: number }[];
};

/** What stack-client.mjs needs of a run: the installation, the Mailpit API and the participant. */
export type MailRun = {
  web: string;
  mail: string;
  participant: { first: string; last: string; email: string };
  passwords: string[];
};

type Texts = Record<string, string>;

/** The Dutch participant and portal texts of the skill (labels.json `participant`). */
export const NL = client.NL as Texts;
/** The email subjects of the skill, as patterns (labels.json `subject`). */
export const SUBJECT = client.SUBJECT as Record<string, RegExp>;

const own = JSON.parse(readFileSync(new URL('./labels.json', import.meta.url), 'utf8')) as {
  release: Record<string, { text: string }>;
};
/** This suite's own Dutch texts (release/labels.json), checked like the skill's by tests/test_skill_labels.py. */
export const T: Texts = Object.fromEntries(Object.entries(own.release).map(([key, entry]) => [key, entry.text]));

export const blankTokens = client.blankTokens as (text: string) => string;
export const HAS_TOKEN = client.HAS_TOKEN as RegExp;
export const escapeRe = client.escapeRe as (text: string) => string;
export const until = client.until as <V>(what: string, check: () => Promise<V> | V, timeout?: number) => Promise<V>;
export const chooseDay = client.chooseDay as (page: Page, iso?: string | null) => Promise<string>;
export const h1 = client.h1 as (page: Page) => Promise<string>;
export const waitH1 = client.waitH1 as (page: Page, text: string, timeout?: number) => Promise<void>;
export const waitStatus = client.waitStatus as (page: Page, text: string, timeout?: number) => Promise<void>;
export const statusText = client.statusText as (page: Page) => Promise<string>;
export const referenceOf = client.referenceOf as (page: Page) => string;
export const mailFor = client.mailFor as (run: MailRun, email?: string) => Promise<MailMessage[]>;
export const waitForMail = client.waitForMail as (run: MailRun, seen: Set<string>, subject: RegExp) => Promise<MailMessage>;
export const linksIn = client.linksIn as (run: MailRun, message: MailMessage, required?: boolean) => { urls: string[]; shown: string[] };
export const manageLinkIn = client.manageLinkIn as (run: MailRun, message: MailMessage) => string;
export const confirmLinkIn = client.confirmLinkIn as (run: MailRun, message: MailMessage) => string;
