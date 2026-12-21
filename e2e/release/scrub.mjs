#!/usr/bin/env node
/**
 * Redaction of the release scenarios' evidence (ADR 0147 point 3), the one home of its patterns.
 *
 * `redact` is what each note goes through before it is attached (fixtures.ts). Run as a script
 * (`node release/scrub.mjs <dir>...`) it rewrites every text file under the folders it is given
 * — what the runner wrote itself on a failure, such as an error or a page snapshot — before any
 * report is built from them: booking-link tokens become `/b/<token>` and the made-up participant's
 * values become placeholders. Pictures are not rewritten: the scenarios take them themselves, with
 * the participant's values masked, and the runner takes none (screenshot, video and trace off).
 *
 * `node release/scrub.mjs --trackers` takes the analytics tag out of the generated Allure site
 * (release/allurerc.mjs names it): Allure's report pages load Google Tag Manager unasked, and a
 * report of ours asks no third party for anything (ADR 0147 point 4). It fails when one is left.
 */
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { blankTokens } from '../../.claude/skills/verify-openplanner/scripts/stack-client.mjs';

/** First name of every made-up participant: the planner's agenda shows only this. */
export const FIRST_NAME = 'Proefdeelnemer';

/** Every made-up participant value, whatever the run: e-mail address first, it holds the last name. */
export const PARTICIPANT_PATTERNS = [
  [/regressie\.[0-9a-z-]+@example\.org/g, '<email>'],
  [/Run-[0-9a-z-]+/g, '<last_name>'],
  [new RegExp(FIRST_NAME, 'g'), '<first_name>'],
];

/** `text` with booking-link tokens blanked and participant values replaced: safe for evidence. */
export function redact(text) {
  let out = blankTokens(text);
  for (const [pattern, label] of PARTICIPANT_PATTERNS) out = out.replace(pattern, label);
  return out;
}

const PICTURES = new Set(['.png', '.jpg', '.jpeg', '.webp', '.webm', '.zip', '.woff', '.woff2']);

/**
 * Rewrite every text file under `dir`; return how many changed. A folder that is missing or
 * cannot be read throws: evidence that was not scrubbed must never pass for scrubbed.
 */
export function scrubFolder(dir) {
  let changed = 0;
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      changed += scrubFolder(path);
      continue;
    }
    if (PICTURES.has(extname(name).toLowerCase())) continue;
    const body = readFileSync(path);
    if (body.includes(0)) continue;
    const text = body.toString('utf8');
    const clean = redact(text);
    if (clean !== text) {
      writeFileSync(path, clean);
      changed += 1;
    }
  }
  return changed;
}

/**
 * The analytics tag of Allure's page template: the loader, then the one inline script right after
 * it that configures it. Neither part may run past the end of its own script element (a tempered
 * `[^<]|<(?!/script>)` instead of `[\s\S]`), so the pattern never takes other markup with it;
 * a page where it does not match keeps its tag, and `stripTrackers` then fails.
 */
const INSIDE_SCRIPT = String.raw`(?:[^<]|<(?!\/script>))*?`;
export const TRACKER = new RegExp(
  String.raw`<script async src="https:\/\/www\.googletagmanager\.com\/[^"]*"><\/script>\s*<script>` +
    INSIDE_SCRIPT + String.raw`gtag\('config'` + INSIDE_SCRIPT + String.raw`<\/script>`,
  'g',
);

/** Take the analytics tag out of every HTML page under `dir`; throw when a third-party address is left. */
export function stripTrackers(dir) {
  let changed = 0;
  for (const name of readdirSync(dir, { recursive: true })) {
    const path = join(dir, String(name));
    if (extname(path) !== '.html' || statSync(path).isDirectory()) continue;
    const text = readFileSync(path, 'utf8');
    const clean = text.replace(TRACKER, '');
    if (/googletagmanager|gtag\(/.test(clean)) throw new Error(`${path}: an analytics tag is left in the report`);
    if (clean !== text) {
      writeFileSync(path, clean);
      changed += 1;
    }
  }
  return changed;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  if (process.argv[2] === '--trackers') {
    const { default: config } = await import('./allurerc.mjs');
    console.log(`trackers ${config.output}: ${stripTrackers(config.output)} page(s) rewritten`);
    process.exit(0);
  }
  const folders = process.argv.slice(2);
  if (!folders.length) {
    console.error('usage: node release/scrub.mjs <folder>...');
    process.exit(2);
  }
  for (const folder of folders) console.log(`scrub ${folder}: ${scrubFolder(folder)} file(s) rewritten`);
}
